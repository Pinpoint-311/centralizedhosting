"""Town lifecycle on the host: provision, suspend, resume, decommission
(docs/design/regional-operations.md, Part 2, "Host operator").

The regional console records the request and a second admin approves it; the
host operator does the work here and reports each step (``{step, status,
detail}``) and the outcome. Nothing asks the member's grants: these are
hosting-contract actions on towns this host set up.

Secrets (the generated ``.env`` values, the town's updater token and front
door key) are registered with ``redact`` the moment they exist and are never
put in a step detail, a summary, an exception or the JSON summary. The front
door key goes to the console once, in ``POST /operations/{id}/provisioned``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import tarfile
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import httpx
import yaml

from pinpoint_updater import __version__, archive
from pinpoint_updater.compose import Compose
from pinpoint_updater.config import (MEMBER_SLUG_RE, ConfigError, InstanceConfig, ProvisionConfig, UpdaterConfig)
from pinpoint_updater.health import ProbeError
from pinpoint_updater.lockfile import ImageSet, LockFileError, LockState, read_lock, write_lock
from pinpoint_updater.locking import InstanceLock, InstanceLocked
from pinpoint_updater.models import FAILED, OK, SUCCEEDED, RunContext, RunOutcome, StepResult, Timer
from pinpoint_updater.redact import redact, register_secret
from pinpoint_updater.reporting import Reporter
from pinpoint_updater.runner import Runner

LIFECYCLE_KINDS = ("provision", "suspend", "resume", "decommission")

# Template files (under template_dir).
T_RELEASE = "release"
T_OVERRIDE = "docker-compose.override.yml.tmpl"
T_ENV = "env.tmpl"
T_SITE = "site.caddy.tmpl"
T_SUSPENDED = "suspended.caddy.tmpl"  # optional
REQUIRED_TEMPLATES = (f"{T_RELEASE}/docker-compose.yml", T_OVERRIDE, T_ENV, T_SITE)

# Files in a town dir.
COMPOSE_FILES = ["docker-compose.yml", "docker-compose.override.yml"]
ENV_FILE = ".env"
LOCK_FILE = "release.lock"
SITE_FILE = "site.caddy"
TOWN_FILE = "town.json"
SUSPENDED_MARKER = ".pinpoint-suspended"

PLACEHOLDERS = ("slug", "project", "hostname", "dir", "db_port", "redis_port", "backend_port", "frontend_port")
SECRET_PLACEHOLDERS = ("db_password", "secret_key", "admin_password")
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")

UNAVAILABLE = "This service is temporarily unavailable."
SUSPENDED_BLOCK = '{hostname} {{\n\trespond "%s" 503\n}}\n' % UNAVAILABLE

JOIN_COMMAND = ["python", "-m", "app.cli.regional_join"]
DB_SERVICE = "db"
DUMP_IN_CONTAINER = "/tmp/pinpoint-archive.dump"
# Constant: no value from a payload or a config reaches this shell.
DUMP_COMMAND = ["sh", "-c", f'exec pg_dump -Fc -f {DUMP_IN_CONTAINER} -U "$POSTGRES_USER" "$POSTGRES_DB"']
UPLOADS_IN_CONTAINER = "/data/uploads"

START_TIMEOUT = 600      # backend healthy after `up -d` (the entrypoint migrates)
VERIFY_TIMEOUT = 180     # public https://{hostname}/api/health/quick
POLL_INTERVAL = 5.0

HOSTNAME_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
PAYLOAD_FIELDS = {"display_name", "slug", "municipality", "color", "phone", "admin_email", "from_member_id",
                  "hostname"}

# Outcome words of this module (regional.REFUSALS lists the refusals).
SLUG_IN_USE = "slug_in_use"
NOT_READY = "not_ready"
NOT_SUSPENDED = "not_suspended"
ARCHIVE_FAILED = "archive_failed"
LOCKED = "locked"


def validate_payload(payload: Any, member: str) -> tuple[Optional[dict], Optional[str]]:
    """A provision payload from the console: (clean payload, None) or (None, why)."""
    if not isinstance(payload, dict):
        return None, "the provision operation carries no payload"
    slug, hostname = payload.get("slug"), payload.get("hostname")
    if not isinstance(slug, str) or not MEMBER_SLUG_RE.fullmatch(slug):
        return None, "payload slug is not a valid slug"
    if slug != member:
        return None, "payload slug does not match the operation's member"
    if not isinstance(hostname, str) or not HOSTNAME_RE.fullmatch(hostname):
        return None, "payload hostname is not a valid host name"
    email = payload.get("admin_email")
    if email not in (None, "") and (not isinstance(email, str) or not EMAIL_RE.fullmatch(email)):
        return None, "payload admin_email is not a valid address"
    clean = {k: payload[k] for k in PAYLOAD_FIELDS if k in payload}
    clean["admin_email"] = email or None
    return clean, None


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _https_status(url: str) -> int:
    try:
        with httpx.Client(timeout=10.0, follow_redirects=False,
                          headers={"User-Agent": f"pinpoint-updater/{__version__}"}) as client:
            return client.get(url).status_code
    except httpx.HTTPError:
        return 0


_PORT_LINE = re.compile(r"^\s*(?:export\s+)?[A-Z0-9_]*PORT\s*=\s*['\"]?(\d{2,5})['\"]?\s*$")


def _env_ports(path: Path) -> set[int]:
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError):
        return set()
    return {int(m.group(1)) for m in map(_PORT_LINE.match, text.splitlines()) if m}


def render(text: str, values: dict[str, str]) -> str:
    """Replace ``{name}`` for the known names only, in one pass: braces that
    belong to Caddy or compose syntax, and anything a value contains, stay as
    they are."""
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def _write_private(path: Path, text: str, mode: int = 0o600) -> None:
    """Atomic write; the file never exists with wider permissions."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


class StepFailed(Exception):
    """A step failed; ``outcome`` is the run's outcome word."""

    def __init__(self, detail: str, outcome: str = "failed"):
        super().__init__(detail)
        self.detail = detail
        self.outcome = outcome


@dataclass
class Town:
    """Everything about one town that is not a secret."""

    slug: str
    hostname: str
    project: str
    dir: Path
    ports: dict[str, int]

    def values(self) -> dict[str, str]:
        return {"slug": self.slug, "project": self.project, "hostname": self.hostname, "dir": str(self.dir),
                **{k: str(v) for k, v in self.ports.items()}}

    def instance_entry(self, prov: ProvisionConfig) -> dict:
        return {
            "project": self.project, "dir": str(self.dir), "compose": list(COMPOSE_FILES), "env_file": ENV_FILE,
            "lock_file": LOCK_FILE, "app_url": f"http://127.0.0.1:{self.ports['frontend_port']}",
            "api_url": f"http://127.0.0.1:{self.ports['backend_port']}",
            "token_file": str(prov.token_file(self.slug)), "member": self.slug,
        }

    def instance(self, prov: ProvisionConfig) -> InstanceConfig:
        return InstanceConfig.model_validate(self.instance_entry(prov))

    def as_dict(self) -> dict:
        return {"slug": self.slug, "hostname": self.hostname, "project": self.project, "dir": str(self.dir),
                "ports": self.ports}


@dataclass
class Lifecycle:
    config: UpdaterConfig
    runner: Runner
    reporter: Reporter
    # (op_id, body) -> None: POST /operations/{id}/provisioned
    provisioned: Callable[[str, dict], None]
    # (app_url, api_url) -> AppProbe-like with quick()
    probe_factory: Callable[[str, str], Any]
    http_status: Callable[[str], int] = _https_status
    port_free: Callable[[int], bool] = _port_free
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    aead_factory: archive.AeadFactory = archive.default_aead
    token: Callable[[int], str] = secrets.token_urlsafe
    out: list[StepResult] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.config.provision is None:
            raise ConfigError("regional.provision is not configured on this host")
        self.prov: ProvisionConfig = self.config.provision

    # -- reporting ---------------------------------------------------------------

    def _emit(self, run: RunContext, name: str, status: str, detail: str, t: Optional[Timer] = None,
              data: Optional[dict] = None) -> StepResult:
        result = StepResult(name, status, redact(detail), redact(data or {}), t.elapsed() if t else 0.0)
        self.out.append(result)
        self.reporter.step(run, result)
        return result

    def _finish(self, run: RunContext, outcome: str, summary: str, **data) -> RunOutcome:
        result = RunOutcome(outcome, redact(summary), self.out, redact(data))
        self.reporter.finished(run, result)
        return result

    # -- shared pieces -------------------------------------------------------------

    def _compose(self, inst: InstanceConfig) -> Compose:
        return Compose(inst, self.runner)

    def _images(self, inst: InstanceConfig) -> ImageSet:
        return read_lock(inst.lock_path).current

    def _reload_caddy(self) -> None:
        result = self.runner.run(list(self.prov.caddy_reload), timeout=120)
        if not result.ok:
            raise StepFailed(f"caddy reload failed (exit {result.returncode}): {result.tail(300)}")

    def _wait_backend(self, inst: InstanceConfig) -> str:
        probe = self.probe_factory(inst.app_url, inst.api_base)
        deadline = self.monotonic() + START_TIMEOUT
        while True:
            try:
                quick = probe.quick()
                return f"version {quick.get('version')!r}, db_revision {quick.get('db_revision')!r}"
            except ProbeError as exc:
                if self.monotonic() >= deadline:
                    raise StepFailed(f"backend not healthy after {START_TIMEOUT}s: {exc}")
            self.sleep(POLL_INTERVAL)

    def _verify_public(self, hostname: str) -> str:
        url = f"https://{hostname}/api/health/quick"
        deadline = self.monotonic() + VERIFY_TIMEOUT
        while True:
            code = self.http_status(url)
            if code == 200:
                return f"{url} answered 200"
            if self.monotonic() >= deadline:
                raise StepFailed(f"{url} answered {code or 'nothing'} for {VERIFY_TIMEOUT}s")
            self.sleep(POLL_INTERVAL * 2)

    def _site_text(self, town_dir: Path) -> str:
        return (town_dir / SITE_FILE).read_text()

    def _suspended_text(self, town: dict) -> str:
        tmpl = self.prov.template_dir / T_SUSPENDED
        values = {k: str(v) for k, v in town.items() if k in PLACEHOLDERS}
        if tmpl.is_file():
            return render(tmpl.read_text(), values)
        return SUSPENDED_BLOCK.format(hostname=town["hostname"])

    def _load_town(self, inst: InstanceConfig) -> dict:
        try:
            data = json.loads((inst.dir / TOWN_FILE).read_text())
        except (OSError, ValueError) as exc:
            raise StepFailed(f"cannot read {inst.dir / TOWN_FILE}: {exc.__class__.__name__}", NOT_READY)
        hostname = data.get("hostname")
        if not isinstance(hostname, str) or not HOSTNAME_RE.fullmatch(hostname):
            raise StepFailed(f"{inst.dir / TOWN_FILE} names no valid hostname", NOT_READY)
        return {"slug": data.get("slug"), "hostname": hostname, "project": inst.project, "dir": str(inst.dir),
                **{k: v for k, v in (data.get("ports") or {}).items() if k in PLACEHOLDERS}}

    def _write_caddy(self, slug: str, text: str) -> None:
        _write_private(self.prov.caddy_file(slug), text, 0o644)

    # -- ports -----------------------------------------------------------------------

    def _used_ports(self) -> set[int]:
        used: set[int] = set()
        for inst in self.config.instances.values():
            for url in (inst.app_url, inst.api_url):
                if url:
                    port = urlparse(url).port
                    if port:
                        used.add(port)
            used |= _env_ports(inst.env_path)
        if self.prov.root.is_dir():
            for d in self.prov.root.glob(f"{self.prov.prefix}*"):
                used |= _env_ports(d / ENV_FILE)
        return used

    def allocate_ports(self) -> dict[str, int]:
        lo, hi = self.prov.port_range
        used = self._used_ports()
        for base in range(lo, hi - 2, 4):
            block = list(range(base, base + 4))
            if any(p in used for p in block):
                continue
            if all(self.port_free(p) for p in block):
                return dict(zip(("db_port", "redis_port", "backend_port", "frontend_port"), block))
        raise StepFailed(f"no 4 free consecutive ports left in {self.prov.ports}", NOT_READY)

    # ==============================================================================
    # provision
    # ==============================================================================

    def provision(self, run: RunContext, op_id: str, payload: dict) -> RunOutcome:
        prov = self.prov
        if not prov.root.is_dir():
            self._emit(run, "validate", FAILED, f"root {prov.root} does not exist")
            return self._finish(run, NOT_READY, f"root {prov.root} does not exist; nothing created")
        lock = InstanceLock(prov.root, "provision")
        try:
            lock.acquire()
        except InstanceLocked as exc:
            self._emit(run, "validate", FAILED, str(exc))
            return self._finish(run, LOCKED, "another provision is running on this host; nothing created")
        try:
            return self._provision(run, op_id, payload)
        finally:
            lock.release()

    def _validate(self, payload: dict) -> tuple[Town, LockState]:
        prov, cfg = self.prov, self.config
        slug, hostname = payload["slug"], payload["hostname"]
        missing = [t for t in REQUIRED_TEMPLATES if not (prov.template_dir / t).is_file()]
        if missing:
            raise StepFailed(f"template missing in {prov.template_dir}: {', '.join(missing)}", NOT_READY)
        for name in (T_OVERRIDE, T_SITE, T_SUSPENDED):
            path = prov.template_dir / name
            if path.is_file() and any(f"{{{s}}}" in path.read_text() for s in SECRET_PLACEHOLDERS):
                raise StepFailed(f"{name} uses a secret placeholder; secrets belong in {T_ENV} only", NOT_READY)
        try:
            lock = read_lock(prov.release_lock)
        except LockFileError as exc:
            raise StepFailed(f"release_lock: {exc}", NOT_READY)
        taken = []
        town_dir = prov.town_dir(slug)
        project = prov.project(slug)
        if town_dir.exists() or town_dir.is_symlink():
            taken.append(f"dir {town_dir}")
        if any(i.project == project for i in cfg.instances.values()):
            taken.append(f"compose project {project}")
        if prov.caddy_file(slug).exists():
            taken.append(f"caddy file {prov.caddy_file(slug)}")
        for p in (prov.instance_file(slug), prov.token_file(slug)):
            if p.exists():
                taken.append(f"instance entry {p}")
        if slug in cfg.instances or cfg.instance_for_member(slug) is not None:
            taken.append("instance name/member")
        if taken:
            raise StepFailed(f"{slug!r} is in use on this host: {', '.join(taken)}", SLUG_IN_USE)
        ports = self.allocate_ports()
        town = Town(slug, hostname, project, town_dir, ports)
        try:
            town.instance(prov)
        except Exception as exc:  # pydantic ValidationError
            raise StepFailed(f"the generated instance entry is invalid: {exc.__class__.__name__}", NOT_READY)
        return town, lock

    def _render(self, town: Town, lock: LockState, created: list[str]) -> str:
        prov = self.prov
        d = town.dir
        os.mkdir(d, 0o700)
        created.append("dir")
        os.chmod(d, 0o700)
        release_dir = prov.template_dir / T_RELEASE
        copied = []
        for src in sorted(release_dir.iterdir()):
            if src.is_file() and not src.is_symlink():
                _write_private(d / src.name, src.read_text())
                copied.append(src.name)
        values = town.values()
        _write_private(d / COMPOSE_FILES[1], render((prov.template_dir / T_OVERRIDE).read_text(), values))
        secret_values = {"db_password": self.token(24), "secret_key": self.token(48), "admin_password": self.token(18)}
        for v in secret_values.values():
            register_secret(v)
        _write_private(d / ENV_FILE, render((prov.template_dir / T_ENV).read_text(), {**values, **secret_values}))
        write_lock(d / LOCK_FILE, LockState(current=lock.current), header=f"initial release of {town.slug}")
        os.chmod(d / LOCK_FILE, 0o600)
        _write_private(d / SITE_FILE, render((prov.template_dir / T_SITE).read_text(), values))
        _write_private(d / TOWN_FILE, json.dumps(town.as_dict(), indent=1, sort_keys=True) + "\n")
        return (f"{d.name}: {', '.join(copied)}, {COMPOSE_FILES[1]}, {ENV_FILE} (0600), {LOCK_FILE} "
                f"({lock.current.version}), {SITE_FILE}; ports {town.ports['db_port']}-{town.ports['frontend_port']}")

    def base_url(self, town: Town) -> str:
        """``base_url_template`` rendered: the internal address the console
        reaches the town at (default http://{project}-backend-1:8000)."""
        url = render(self.prov.base_url_template, town.values())
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or "{" in url:
            raise StepFailed(f"base_url_template rendered an unusable URL: {url[:200]}")
        return url

    def _join(self, inst: InstanceConfig, payload: dict) -> dict:
        cmd = [*JOIN_COMMAND, f"--frontdoor-url={self.prov.frontdoor_url}"]
        if payload.get("admin_email"):
            cmd.append(f"--key-contact={payload['admin_email']}")
        if self.prov.starter_services:
            cmd.append("--starter-services")
        result = self._compose(inst).exec(inst.backend_service, cmd, self._images(inst), timeout=300)
        # Nothing the command printed is ever reported: stdout holds the
        # credentials and stderr may too.
        if result.returncode == 3:
            raise StepFailed("regional_join exited 3: the town is already joined; stopping without retrying")
        if not result.ok:
            raise StepFailed(f"regional_join exited {result.returncode}")
        lines = [ln.strip() for ln in (result.stdout or "").splitlines() if ln.strip()]
        try:
            data = json.loads(lines[-1]) if len(lines) == 1 else None
        except ValueError:
            data = None
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and len(data[k]) >= 16
                                                 for k in ("updater_token", "api_key")):
            raise StepFailed("regional_join did not print the expected one JSON line")
        register_secret(data["updater_token"])
        register_secret(data["api_key"])
        return {"updater_token": data["updater_token"], "api_key": data["api_key"]}

    def _provision(self, run: RunContext, op_id: str, payload: dict) -> RunOutcome:
        prov = self.prov
        t = Timer()
        try:
            town, lock = self._validate(payload)
        except StepFailed as exc:
            self._emit(run, "validate", FAILED, exc.detail, t)
            return self._finish(run, exc.outcome, f"{exc.detail}; nothing created")
        self._emit(run, "validate", OK, f"{town.slug} → {town.hostname}, project {town.project}, "
                                        f"ports {town.ports['db_port']}-{town.ports['frontend_port']}", t)
        inst = town.instance(prov)
        created: list[str] = []
        joined: dict = {}
        step = "render"
        try:
            t = Timer()
            detail = self._render(town, lock, created)
            self._emit(run, "render", OK, detail, t)

            step, t = "start", Timer()
            created.append("compose")
            # Only the app: a release compose file may also define an edge proxy
            # that must not start next to the host's own.
            result = self._compose(inst).run(["up", "-d", "--no-build", "db", "redis", *inst.services],
                                             images=lock.current, timeout=1800)
            if not result.ok:
                raise StepFailed(f"compose up failed: {result.tail(500)}")
            self._emit(run, "start", OK, f"project {town.project} up; {self._wait_backend(inst)}", t)

            step, t = "join", Timer()
            joined = self._join(inst, payload)
            self._emit(run, "join", OK, "joined: updater token and front door key received", t)

            step, t = "register", Timer()
            created.append("register")
            _write_private(prov.token_file(town.slug), joined["updater_token"] + "\n")
            _write_private(prov.instance_file(town.slug),
                           f"# Generated by pinpoint-updater (provision of {town.slug}). Do not edit.\n"
                           + yaml.safe_dump(town.instance_entry(prov), sort_keys=False))
            self._emit(run, "register", OK, f"{prov.instance_file(town.slug).name} (+ token, 0600)", t)

            step, t = "route", Timer()
            created.append("route")
            self._write_caddy(town.slug, self._site_text(town.dir))
            self._reload_caddy()
            self._emit(run, "route", OK, f"{prov.caddy_file(town.slug).name}; caddy reloaded", t)

            step, t = "verify", Timer()
            self._emit(run, "verify", OK, self._verify_public(town.hostname), t)

            step, t = "report", Timer()
            public = f"https://{town.hostname}"
            base = self.base_url(town)
            try:
                self.provisioned(op_id, {"base_url": base, "public_url": public, "api_key": joined["api_key"]})
            except Exception as exc:
                raise StepFailed(f"the console did not take the town's details: {exc.__class__.__name__}: "
                                 f"{redact(str(exc))[:300]}")
            self._emit(run, "report", OK, f"console has {public} (internal {base}) and the front door key", t)
        except Exception as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else f"{exc.__class__.__name__}: {redact(str(exc))[:300]}"
            self._emit(run, step, FAILED, detail, t)
            self._undo(run, town, inst, lock.current, created)
            return self._finish(run, "failed", f"provision of {town.slug} failed at {step}: {detail}; undone")
        finally:
            joined.clear()
        return self._finish(run, SUCCEEDED, f"{town.slug} is up at https://{town.hostname}",
                            hostname=town.hostname)

    def _undo(self, run: RunContext, town: Town, inst: InstanceConfig, images: ImageSet, created: list[str]) -> None:
        """Reverse order: caddy file + reload, instance entry + token,
        compose down --volumes, the dir. Each piece is tried even if an
        earlier one failed."""
        prov = self.prov
        t = Timer()
        done, failed = [], []
        if "route" in created:
            try:
                prov.caddy_file(town.slug).unlink(missing_ok=True)
                self._reload_caddy()
                done.append("caddy file")
            except Exception as exc:
                failed.append(f"caddy: {redact(str(exc))[:200]}")
        if "register" in created:
            for p in (prov.instance_file(town.slug), prov.token_file(town.slug)):
                p.unlink(missing_ok=True)
            done.append("instance entry")
        if "compose" in created:
            r = self._compose(inst).run(["down", "--volumes", "--remove-orphans"], images=images, timeout=600)
            (done if r.ok else failed).append("compose down --volumes" if r.ok else f"compose down: {r.tail(200)}")
        if "dir" in created:
            try:
                self._remove_dir(town.dir)
                done.append("dir")
            except Exception as exc:
                failed.append(f"dir: {redact(str(exc))[:200]}")
        self._emit(run, "undo", FAILED if failed else OK,
                   ("removed " + ", ".join(done) if done else "nothing to remove")
                   + (f"; NOT removed: {'; '.join(failed)}" if failed else ""), t)

    def _remove_dir(self, d: Path) -> None:
        """Only ever ``{root}/{prefix}{slug}``, never through a symlink."""
        d = Path(d)
        if d.parent != self.prov.root or not d.name.startswith(self.prov.prefix) or d.is_symlink():
            raise RuntimeError(f"refusing to remove {d}: not a town dir under {self.prov.root}")
        if d.exists():
            shutil.rmtree(d)

    # ==============================================================================
    # suspend / resume
    # ==============================================================================

    def _locked(self, run: RunContext, name: str, fn) -> RunOutcome:
        inst = self.config.instance(name)
        lock = InstanceLock(inst.dir, name)
        try:
            lock.acquire()
        except (InstanceLocked, OSError) as exc:
            self._emit(run, "preflight", FAILED, str(exc))
            return self._finish(run, LOCKED, f"{exc}; nothing changed")
        try:
            return fn(inst)
        finally:
            lock.release()

    def suspend(self, run: RunContext, name: str) -> RunOutcome:
        return self._locked(run, name, lambda inst: self._suspend(run, name, inst))

    def _suspend(self, run: RunContext, name: str, inst: InstanceConfig) -> RunOutcome:
        t = Timer()
        try:
            town = self._load_town(inst)
            images = self._images(inst)
        except (StepFailed, LockFileError) as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else str(exc)
            self._emit(run, "stop", FAILED, detail, t)
            return self._finish(run, NOT_READY, f"{detail}; nothing changed")
        compose = self._compose(inst)
        r = compose.run(["stop"], images=images, timeout=600)
        if not r.ok:
            self._emit(run, "stop", FAILED, f"compose stop failed: {r.tail(300)}", t)
            compose.run(["start"], images=images, timeout=600)
            return self._finish(run, "failed", f"could not stop {name}; started again")
        self._emit(run, "stop", OK, f"project {inst.project} stopped; data kept", t)
        t = Timer()
        try:
            self._write_caddy(town["slug"] or name, self._suspended_text(town))
            _write_private(inst.dir / SUSPENDED_MARKER, self.now().isoformat(timespec="seconds") + "\n")
            self._reload_caddy()
        except Exception as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else f"{exc.__class__.__name__}: {redact(str(exc))[:300]}"
            self._emit(run, "route", FAILED, detail, t)
            # Back to what the console still shows: active.
            try:
                self._write_caddy(town["slug"] or name, self._site_text(inst.dir))
                (inst.dir / SUSPENDED_MARKER).unlink(missing_ok=True)
                self._reload_caddy()
            except Exception:
                pass
            compose.run(["start"], images=images, timeout=600)
            return self._finish(run, "failed", f"could not route {name} to the unavailable page: {detail}; "
                                               "started again")
        self._emit(run, "route", OK, f"{town['hostname']} answers 503 \"{UNAVAILABLE}\"", t)
        return self._finish(run, SUCCEEDED, f"{name} suspended; data kept")

    def resume(self, run: RunContext, name: str) -> RunOutcome:
        return self._locked(run, name, lambda inst: self._resume(run, name, inst))

    def _resume(self, run: RunContext, name: str, inst: InstanceConfig) -> RunOutcome:
        t = Timer()
        try:
            town = self._load_town(inst)
            images = self._images(inst)
            site = self._site_text(inst.dir)
        except (StepFailed, LockFileError, OSError) as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else str(exc)
            self._emit(run, "route", FAILED, detail, t)
            return self._finish(run, NOT_READY, f"{detail}; nothing changed")
        slug = town["slug"] or name
        compose = self._compose(inst)
        step = "route"
        try:
            self._write_caddy(slug, site)
            self._reload_caddy()
            self._emit(run, "route", OK, f"{self.prov.caddy_file(slug)} restored; caddy reloaded", t)
            step, t = "start", Timer()
            r = compose.run(["start"], images=images, timeout=600)
            if not r.ok:
                raise StepFailed(f"compose start failed: {r.tail(300)}")
            self._emit(run, "start", OK, f"project {inst.project} started; {self._wait_backend(inst)}", t)
            step, t = "verify", Timer()
            self._emit(run, "verify", OK, self._verify_public(town["hostname"]), t)
        except Exception as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else f"{exc.__class__.__name__}: {redact(str(exc))[:300]}"
            self._emit(run, step, FAILED, detail, t)
            # Back to what the console still shows: suspended.
            try:
                self._write_caddy(slug, self._suspended_text(town))
                self._reload_caddy()
            except Exception:
                pass
            compose.run(["stop"], images=images, timeout=600)
            return self._finish(run, "failed", f"resume of {name} failed at {step}: {detail}; still suspended")
        (inst.dir / SUSPENDED_MARKER).unlink(missing_ok=True)
        return self._finish(run, SUCCEEDED, f"{name} is back at https://{town['hostname']}")

    # ==============================================================================
    # decommission
    # ==============================================================================

    def decommission(self, run: RunContext, name: str) -> RunOutcome:
        return self._locked(run, name, lambda inst: self._decommission(run, name, inst))

    def _archive(self, name: str, inst: InstanceConfig, staging: Path) -> tuple[Path, dict]:
        prov = self.prov
        compose = self._compose(inst)
        images = self._images(inst)
        key = archive.read_key(prov.archive_key_file)
        aead = self.aead_factory(key)
        r = compose.run(["start", DB_SERVICE], images=images, timeout=300)
        if not r.ok:
            raise StepFailed(f"could not start {DB_SERVICE}: {r.tail(300)}", ARCHIVE_FAILED)
        try:
            deadline = self.monotonic() + 120
            while not compose.exec(DB_SERVICE, ["pg_isready", "-q"], images, timeout=30).ok:
                if self.monotonic() >= deadline:
                    raise StepFailed(f"{DB_SERVICE} did not become ready", ARCHIVE_FAILED)
                self.sleep(POLL_INTERVAL)
            r = compose.exec(DB_SERVICE, DUMP_COMMAND, images, timeout=3600)
            if not r.ok:
                raise StepFailed(f"pg_dump failed (exit {r.returncode}): {r.tail(300)}", ARCHIVE_FAILED)
            r = compose.run(["cp", f"{DB_SERVICE}:{DUMP_IN_CONTAINER}", str(staging / "db.dump")],
                            images=images, timeout=3600)
            if not r.ok or not (staging / "db.dump").is_file() or (staging / "db.dump").stat().st_size == 0:
                raise StepFailed(f"could not copy the database dump out: {r.tail(300)}", ARCHIVE_FAILED)
            compose.exec(DB_SERVICE, ["rm", "-f", DUMP_IN_CONTAINER], images, timeout=60)
        finally:
            compose.run(["stop", DB_SERVICE], images=images, timeout=300)
        r = compose.run(["cp", f"{inst.backend_service}:{UPLOADS_IN_CONTAINER}", str(staging / "uploads")],
                        images=images, timeout=3600)
        if not r.ok or not (staging / "uploads").is_dir():
            raise StepFailed(f"could not copy the uploads out: {r.tail(300)}", ARCHIVE_FAILED)
        with tarfile.open(staging / "uploads.tar", "w", format=tarfile.PAX_FORMAT) as tar:
            tar.add(staging / "uploads", arcname="uploads")
        members = [("db.dump", staging / "db.dump"), ("env", inst.env_path), ("release.lock", inst.lock_path),
                   ("uploads.tar", staging / "uploads.tar")]
        now = self.now()
        stamp = archive.utc_stamp(now)
        ref = archive.archive_name(self.config.member_of(name), stamp)
        final = prov.archive_dir / ref
        if final.exists():
            raise StepFailed(f"{final} already exists", ARCHIVE_FAILED)
        tmp = prov.archive_dir / f".{ref}.partial"
        tmp.unlink(missing_ok=True)
        until = (now.date() + timedelta(days=prov.archive_days)).isoformat()
        info = {"slug": self.config.member_of(name), "project": inst.project, "created": now.isoformat(timespec="seconds"),
                "kept_until": until}
        try:
            manifest = archive.write_archive(tmp, members, aead, info=info)
            verified = archive.verify_archive(tmp, aead)
            if verified["files"] != manifest["files"]:
                raise StepFailed("the archive read back differs from what was written", ARCHIVE_FAILED)
            os.replace(tmp, final)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        digest, size = archive._sha256(final)
        archive.write_meta(final, {"ref": ref, **info, "sha256": digest, "bytes": size})
        return final, {"ref": ref, "kept_until": until, "files": manifest["files"]}

    def _decommission(self, run: RunContext, name: str, inst: InstanceConfig) -> RunOutcome:
        prov = self.prov
        slug = self.config.member_of(name)
        t = Timer()
        if not (inst.dir / SUSPENDED_MARKER).is_file():
            self._emit(run, "archive", FAILED, f"{name} is not suspended on this host; suspend it first")
            return self._finish(run, NOT_SUSPENDED, f"{name} is not suspended; nothing removed")
        try:
            prov.archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=f".staging-{slug}-", dir=prov.archive_dir))
        except OSError as exc:
            self._emit(run, "archive", FAILED, f"cannot write to {prov.archive_dir}: {exc.strerror}", t)
            return self._finish(run, ARCHIVE_FAILED, "no archive written; nothing removed")
        try:
            path, kept = self._archive(name, inst, staging)
        except Exception as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else f"{exc.__class__.__name__}: {redact(str(exc))[:300]}"
            self._emit(run, "archive", FAILED, detail, t)
            return self._finish(run, ARCHIVE_FAILED, f"no verified archive: {detail}; nothing removed")
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        files = ", ".join(f"{k} {v['size']} B" for k, v in kept["files"].items())
        self._emit(run, "archive", OK, f"{path.name} written and verified ({files}); kept until {kept['kept_until']}", t)
        ref = {"ref": kept["ref"], "kept_until": kept["kept_until"]}

        t = Timer()
        done: list[str] = []
        try:
            r = self._compose(inst).run(["down", "--volumes", "--remove-orphans"], images=self._images(inst),
                                        timeout=600)
            if not r.ok:
                raise StepFailed(f"compose down --volumes failed: {r.tail(300)}")
            done.append("containers and volumes")
            self._remove_dir(inst.dir)
            done.append("dir")
            prov.caddy_file(slug).unlink(missing_ok=True)
            self._reload_caddy()
            done.append("caddy file")
            prov.instance_file(slug).unlink(missing_ok=True)
            prov.token_file(slug).unlink(missing_ok=True)
            done.append("instance entry and token")
        except Exception as exc:
            detail = exc.detail if isinstance(exc, StepFailed) else f"{exc.__class__.__name__}: {redact(str(exc))[:300]}"
            self._emit(run, "remove", FAILED, f"{detail} (removed so far: {', '.join(done) or 'nothing'})", t)
            return self._finish(run, "failed", f"decommission of {name} stopped at remove: {detail}; "
                                               f"archive {kept['ref']} kept", archive=ref)
        self._emit(run, "remove", OK, ", ".join(done), t)
        return self._finish(run, SUCCEEDED, f"{name} decommissioned; archive {kept['ref']} kept until "
                                            f"{kept['kept_until']}", archive=ref)
