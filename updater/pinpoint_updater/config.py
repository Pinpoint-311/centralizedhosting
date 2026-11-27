"""instances.yml: what the updater manages and whom it trusts.

Validated strictly (unknown keys are errors) because a typo in a trust policy
or a compose path should stop the updater at load time, not halfway through an
upgrade.
"""

from __future__ import annotations

import ipaddress
import os
import re
import stat
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pinpoint_updater.redact import register_secret

INSTANCE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
# Compose's own project-name grammar.
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SERVICE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
# Release tags land in registry URL paths; keep them to the registry's grammar.
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
# Instance paths end up in a systemd drop-in (ReadWritePaths=) and in ACLs set
# by root: no whitespace, newlines, '%' specifiers or other surprises.
SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9._/@+-]+$")
# A member's slug in the regional console.
MEMBER_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

DEFAULT_CONFIG_PATH = Path("/etc/pinpoint-updater/instances.yml")


class ConfigError(ValueError):
    """instances.yml is missing, unreadable or invalid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _read_secret_file(path: Optional[Path]) -> Optional[str]:
    if path is None:
        return None
    try:
        st = os.stat(path)
        value = Path(path).read_text().strip()
    except OSError as exc:
        raise ConfigError(f"cannot read credential file {path}: {exc.strerror}") from exc
    if st.st_mode & 0o007:
        # Group access is how root:pinpoint-updater 0640 works; "other" access
        # means every account on the host can read (or swap) the credential.
        raise ConfigError(f"credential file {path} is accessible to every user on the host "
                          f"(mode {stat.filemode(st.st_mode)}); chmod 600 (or 640 root:pinpoint-updater)")
    register_secret(value)
    return value or None


class ReleaseSourceConfig(_Strict):
    provider: Literal["github", "gitlab"]
    # https://api.github.com, https://gitlab.com/api/v4, https://gitlab.example.gov/api/v4
    api: str
    # owner/repo on GitHub; group/subgroup/project path (or numeric id) on GitLab
    project: str
    # registry host + namespace: ghcr.io/pinpoint-311, registry.gitlab.com/group/project
    registry: str
    backend_image: str = "pinpoint-311-backend"
    frontend_image: str = "pinpoint-311-frontend"
    # How a release tag maps to an image tag. "version" strips a leading "v"
    # (docker/metadata-action's semver pattern publishes v1.8.0 as 1.8.0);
    # "tag" uses the release tag verbatim.
    image_tag: Literal["version", "tag"] = "version"
    include_prereleases: bool = False
    # Optional read-only credentials, each in its own file (never inline).
    api_token_file: Optional[Path] = None
    registry_token_file: Optional[Path] = None
    # GitLab deploy tokens authenticate as their own username; GHCR ignores it.
    registry_username: str = "pinpoint-updater"
    timeout: float = 30.0

    @field_validator("api")
    @classmethod
    def _https_api(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and _is_loopback_host(parsed.hostname)):
            raise ValueError("release_source.api must be an https:// URL")
        return v.rstrip("/")

    @field_validator("registry")
    @classmethod
    def _registry_host(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if "://" in v:
            raise ValueError("release_source.registry is host/namespace, without a scheme")
        head, _, _rest = v.partition("/")
        if "." not in head and ":" not in head and head != "localhost":
            # Ported from orchestrator/upstream.py split_image: a reference with no
            # registry host means Docker Hub, which nobody configured.
            raise ValueError("release_source.registry must start with a registry host, e.g. ghcr.io/owner")
        return v

    @field_validator("backend_image", "frontend_image")
    @classmethod
    def _image_name(cls, v: str) -> str:
        if not re.match(r"^[a-z0-9]+(?:[._/-][a-z0-9]+)*$", v):
            raise ValueError(f"{v!r} is not a valid image repository name")
        return v

    def api_token(self) -> Optional[str]:
        return _read_secret_file(self.api_token_file)

    def registry_token(self) -> Optional[str]:
        return _read_secret_file(self.registry_token_file)

    def image_repo(self, which: Literal["backend", "frontend"]) -> str:
        name = self.backend_image if which == "backend" else self.frontend_image
        return f"{self.registry}/{name}"

    def image_tag_for(self, release_tag: str) -> str:
        if self.image_tag == "version" and release_tag[:1] in ("v", "V") and release_tag[1:2].isdigit():
            return release_tag[1:]
        return release_tag


class TrustConfig(_Strict):
    """Whom a signature has to come from.

    Keyless (Fulcio/Rekor): ``issuer`` + ``identity`` (a regexp over the signing
    certificate's SAN). Key-based: ``key`` (a path, KMS URI or anything cosign's
    ``--key`` accepts). Exactly one of the two.
    """

    issuer: Optional[str] = None
    identity: Optional[str] = None
    key: Optional[str] = None
    attestation_types: list[str] = Field(default_factory=lambda: ["spdxjson"])
    cosign_binary: str = "cosign"

    @model_validator(mode="after")
    def _one_policy(self) -> "TrustConfig":
        if self.key:
            if self.issuer or self.identity:
                raise ValueError("trust: set either key, or issuer + identity, not both")
            return self
        # Ported from orchestrator/supply_chain.py: keyless verification needs
        # both trust anchors. Either alone accepts signers nobody chose.
        if not (self.issuer and self.identity):
            raise ValueError(
                "trust: keyless verification needs both issuer and identity "
                "(or set key for key-based verification)"
            )
        if not self.identity.startswith("^"):
            # An unanchored regexp matches any identity that merely CONTAINS the
            # expected workflow URL, e.g. one from a repository named after it.
            raise ValueError("trust.identity must be an anchored regexp starting with '^'")
        try:
            re.compile(self.identity)
        except re.error as exc:
            raise ValueError(f"trust.identity is not a valid regexp: {exc}") from exc
        if not self.issuer.startswith("https://"):
            raise ValueError("trust.issuer must be an https:// URL")
        return self

    @field_validator("attestation_types")
    @classmethod
    def _types(cls, v: list[str]) -> list[str]:
        for t in v:
            if not re.match(r"^[a-z0-9]+$", t) and not t.startswith("https://"):
                raise ValueError(f"unknown attestation type {t!r}")
        return v

    @property
    def mode(self) -> str:
        return "key" if self.key else "keyless"


class BackupConfig(_Strict):
    # verify: create + restore into a scratch database + compare table counts
    # create: create and upload only
    # off:    no backup (recorded as a warning in every report)
    mode: Literal["verify", "create", "off"] = "verify"
    command: list[str] = Field(default_factory=lambda: ["python", "-m", "app.cli.backup"])
    timeout: int = 3600


def _safe_abs_path(v: Path, what: str) -> Path:
    if not v.is_absolute() or not SAFE_PATH_RE.match(str(v)) or ".." in v.parts:
        raise ValueError(f"{what} must be an absolute path of letters, digits and . _ / @ + -")
    return v


# Compose project prefix for hosted towns ("" allowed: the project is the slug).
PREFIX_RE = re.compile(r"^(?:[a-z0-9][a-z0-9_-]{0,23})?$")


class ProvisionConfig(_Strict):
    """Town lifecycle (docs/design/regional-operations.md, Part 2): where the
    host operator creates, routes, archives and retires the towns it hosts.
    Every path is absolute; the operator owns ``root``, ``caddy_dir``,
    ``instances_dir`` and ``archive_dir``."""

    # release/docker-compose.yml, docker-compose.override.yml.tmpl, env.tmpl,
    # site.caddy.tmpl (and optionally suspended.caddy.tmpl)
    template_dir: Path
    # town dir = {root}/{prefix}{slug}
    root: Path
    # also the compose project prefix
    prefix: str = "town-"
    # release.lock new towns start on (images by digest)
    release_lock: Path
    # loopback ports handed out, 4 consecutive per town: "56500-56899"
    ports: str
    # one generated site file per town
    caddy_dir: Path
    caddy_reload: list[str] = Field(min_length=1)
    # generated instance entries ({slug}.yml) and their tokens ({slug}.token), 0600
    instances_dir: Path
    archive_dir: Path
    # 32 random bytes (raw, or 64 hex characters); archives are AES-256-GCM
    archive_key_file: Path
    archive_days: int = Field(default=90, ge=1, le=3650)
    # handed to the town's regional_join
    frontdoor_url: str
    starter_services: bool = False
    # base_url reported to the console in /provisioned: the address the
    # console reaches the town at over the shared docker network. Same
    # placeholders as the templates (no secrets).
    base_url_template: str = "http://{project}-backend-1:8000"

    @field_validator("template_dir", "root", "release_lock", "caddy_dir", "instances_dir", "archive_dir",
                     "archive_key_file")
    @classmethod
    def _paths(cls, v: Path, info) -> Path:
        return _safe_abs_path(v, f"regional.provision.{info.field_name}")

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, v: str) -> str:
        if not PREFIX_RE.match(v):
            raise ValueError("regional.provision.prefix: lowercase letters, digits, '-', '_', starting with a letter "
                             "or digit (at most 24)")
        return v

    @field_validator("ports")
    @classmethod
    def _ports(cls, v: str) -> str:
        m = re.match(r"^\s*(\d{4,5})\s*-\s*(\d{4,5})\s*$", str(v))
        if not m:
            raise ValueError("regional.provision.ports is a range like 56500-56899")
        lo, hi = int(m.group(1)), int(m.group(2))
        if not (1024 < lo and hi <= 65535 and hi - lo + 1 >= 4):
            raise ValueError("regional.provision.ports must lie in 1025-65535 and hold at least 4 ports")
        return f"{lo}-{hi}"

    @field_validator("caddy_reload")
    @classmethod
    def _reload(cls, v: list[str]) -> list[str]:
        if any(not a or "\x00" in a or "\n" in a for a in v):
            raise ValueError("regional.provision.caddy_reload: empty, NUL or newline in an argument")
        return v

    @field_validator("frontdoor_url")
    @classmethod
    def _frontdoor(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password \
                or parsed.query or parsed.fragment or any(c.isspace() for c in v):
            raise ValueError("regional.provision.frontdoor_url must be an http(s) URL without credentials")
        return v.rstrip("/")

    @field_validator("base_url_template")
    @classmethod
    def _base_url_template(cls, v: str) -> str:
        if not re.match(r"^https?://", v) or any(c.isspace() for c in v) or "@" in v or len(v) > 300:
            raise ValueError("regional.provision.base_url_template must be an http(s) URL template, "
                             "e.g. http://{project}-backend-1:8000")
        if any(f"{{{s}}}" in v for s in ("db_password", "secret_key", "admin_password")):
            raise ValueError("regional.provision.base_url_template may not use a secret placeholder")
        return v.rstrip("/")

    @property
    def port_range(self) -> tuple[int, int]:
        lo, hi = self.ports.split("-")
        return int(lo), int(hi)

    def town_dir(self, slug: str) -> Path:
        return self.root / f"{self.prefix}{slug}"

    def project(self, slug: str) -> str:
        return f"{self.prefix}{slug}"

    def caddy_file(self, slug: str) -> Path:
        return self.caddy_dir / f"{self.prefix}{slug}.caddy"

    def instance_file(self, slug: str) -> Path:
        return self.instances_dir / f"{slug}.yml"

    def token_file(self, slug: str) -> Path:
        return self.instances_dir / f"{slug}.token"


class RegionalConfig(_Strict):
    """The host operator's channel to the regional console (REGIONAL_ROLE=host):
    operations the host's IT requested and a second person approved there.
    ``console`` is the console BACKEND's loopback port; ``token_file`` holds an
    updater token of that console (mode 0600, like the per-instance tokens)."""

    console: str
    token_file: Path
    # Town lifecycle: provision / suspend / resume / decommission.
    provision: Optional[ProvisionConfig] = None

    @field_validator("console")
    @classmethod
    def _loopback_console(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https") or not _is_loopback_host(parsed.hostname):
            raise ValueError("regional.console must be a loopback URL (http://127.0.0.1:<port>)")
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("regional.console is scheme://host:port only")
        return v.rstrip("/")

    @field_validator("token_file")
    @classmethod
    def _token_path(cls, v: Path) -> Path:
        if not v.is_absolute() or not SAFE_PATH_RE.match(str(v)) or ".." in v.parts:
            raise ValueError("regional.token_file must be an absolute path of letters, digits and . _ / @ + -")
        return v

    def token(self) -> Optional[str]:
        """The console token, registered for redaction as it is read."""
        return _read_secret_file(self.token_file)


class InstanceConfig(_Strict):
    project: str
    dir: Path
    compose: list[str] = Field(min_length=1)
    env_file: str
    lock_file: str = "release.lock"
    # Loopback URL of the instance's web entry (frontend, which proxies /api).
    app_url: str
    # The console request channel (Phase 3). With token_file set, `poll` claims
    # and runs requests admins filed in the console and publishes the release
    # list there. The token comes from Admin Console -> Version Control ->
    # Updater connection; the file holds only the token (mode 0600).
    token_file: Optional[str] = None
    # Loopback URL of the instance's BACKEND (its BACKEND_PORT), for
    # /api/internal/updater/*. Caddy answers 404 for that prefix, so this must
    # not go through Caddy. Defaults to app_url.
    api_url: Optional[str] = None
    # Host-side floor for the console's two-person rule. true: upgrades and
    # rollbacks always need an approver other than the requester, even if an
    # admin turns the setting off in the console. Unset: follow the console.
    require_two_person_approval: Optional[bool] = None
    # The member slug this instance is in the regional console (default: the
    # instance name). Only used with the top-level ``regional`` block.
    member: Optional[str] = None
    backup: BackupConfig = Field(default_factory=BackupConfig)
    require_attestations: bool = False

    backend_service: str = "backend"
    worker_service: str = "worker"
    frontend_service: str = "frontend"
    # Run inside the worker container; exit 0 means the worker answered.
    # [] disables the heartbeat check.
    # Run inside the new backend and worker after an upgrade, before release.lock
    # is committed (app/cli/selfcheck.py): required programs, a real gpg round
    # trip, the backup dir and model files. Empty list disables it. 1.9.0-rc1
    # shipped without gpg and an upgrade would have committed it.
    selfcheck: list[str] = Field(default_factory=lambda: ["python", "-m", "app.cli.selfcheck"])
    worker_ping: list[str] = Field(
        default_factory=lambda: ["celery", "-A", "app.core.celery_app", "inspect", "ping", "--timeout", "10"]
    )
    migrate_command: list[str] = Field(default_factory=lambda: ["python", "-m", "app.db.migrate"])
    health_timeout: int = 120
    health_interval: float = 5.0
    min_free_gb: float = 5.0
    migrate_timeout: int = 1800
    pull_timeout: int = 1800

    @field_validator("project")
    @classmethod
    def _project(cls, v: str) -> str:
        if not PROJECT_RE.match(v):
            raise ValueError("project must be a compose project name: lowercase letters, digits, '-', '_'")
        return v

    @field_validator("dir")
    @classmethod
    def _abs_dir(cls, v: Path) -> Path:
        if not v.is_absolute():
            raise ValueError("dir must be an absolute path")
        if not SAFE_PATH_RE.match(str(v)) or ".." in v.parts:
            raise ValueError("dir may contain only letters, digits and . _ / @ + - (no spaces or '..')")
        return v

    @field_validator("compose", "env_file", "lock_file", "token_file")
    @classmethod
    def _safe_paths(cls, v):
        for p in ([v] if isinstance(v, str) else v or []):
            if not SAFE_PATH_RE.match(p) or ".." in Path(p).parts:
                raise ValueError(f"{p!r}: paths may contain only letters, digits and . _ / @ + - (no spaces or '..')")
        return v

    @field_validator("app_url", "api_url")
    @classmethod
    def _loopback(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https") or not _is_loopback_host(parsed.hostname):
            raise ValueError("app_url and api_url must be loopback URLs (http://127.0.0.1:<port>)")
        return v.rstrip("/")

    @field_validator("member")
    @classmethod
    def _member(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not MEMBER_SLUG_RE.match(v):
            raise ValueError("member must be a slug: lowercase letters, digits, '-', '_'")
        return v

    @field_validator("backend_service", "worker_service", "frontend_service")
    @classmethod
    def _service(cls, v: str) -> str:
        if not SERVICE_RE.match(v):
            raise ValueError(f"{v!r} is not a compose service name")
        return v

    def path(self, p: str | Path) -> Path:
        p = Path(p)
        return p if p.is_absolute() else self.dir / p

    @property
    def compose_paths(self) -> list[Path]:
        return [self.path(c) for c in self.compose]

    @property
    def env_path(self) -> Path:
        return self.path(self.env_file)

    @property
    def lock_path(self) -> Path:
        return self.path(self.lock_file)

    @property
    def api_base(self) -> str:
        return self.api_url or self.app_url

    @property
    def token_path(self) -> Optional[Path]:
        return self.path(self.token_file) if self.token_file else None

    def updater_token(self) -> Optional[str]:
        """The console token, registered for redaction as it is read."""
        return _read_secret_file(self.token_path)

    @property
    def services(self) -> list[str]:
        return [self.backend_service, self.worker_service, self.frontend_service]


class UpdaterConfig(_Strict):
    release_source: ReleaseSourceConfig
    trust: TrustConfig
    instances: dict[str, InstanceConfig]
    log_dir: Path = Path("/var/log/pinpoint-updater")
    # Filesystem whose free space the preflight checks (Docker's data root).
    disk_path: Path = Path("/var/lib/docker")
    # How often `poll` rebuilds the release list it publishes to a console
    # (list, resolve, cosign verify). Between rebuilds it republishes the
    # cached list with the schema check redone locally, so a one-minute timer
    # costs one loopback health call, not registry and cosign traffic. A run
    # that changed the instance forces a rebuild.
    release_refresh_seconds: int = Field(default=3600, ge=60)
    # Host operator: operations from the regional console (see RegionalConfig).
    regional: Optional[RegionalConfig] = None

    @field_validator("instances")
    @classmethod
    def _names(cls, v: dict[str, InstanceConfig]) -> dict[str, InstanceConfig]:
        if not v:
            raise ValueError("instances: at least one instance is required")
        for name in v:
            if not INSTANCE_NAME_RE.match(name):
                raise ValueError(f"instance name {name!r}: lowercase letters, digits, '-', '_'")
        projects = [i.project for i in v.values()]
        if len(set(projects)) != len(projects):
            raise ValueError("two instances name the same compose project")
        locks = [str(i.lock_path) for i in v.values()]
        if len(set(locks)) != len(locks):
            # One release.lock for two instances: upgrading one would rewrite
            # the images the other starts with.
            raise ValueError("two instances share a release.lock; give each its own dir or lock_file")
        return v

    @model_validator(mode="after")
    def _members(self) -> "UpdaterConfig":
        slugs = [self.member_of(n) for n in self.instances]
        if len(set(slugs)) != len(slugs):
            raise ValueError("two instances are the same regional member; give each its own member slug")
        return self

    def member_of(self, name: str) -> str:
        """The regional member slug an instance answers to."""
        return self.instances[name].member or name

    def instance_for_member(self, slug: str) -> Optional[str]:
        for name in self.instances:
            if self.member_of(name) == slug:
                return name
        return None

    @property
    def provision(self) -> Optional[ProvisionConfig]:
        return self.regional.provision if self.regional else None

    def is_hosted(self, name: str) -> bool:
        """A town this host set up: its entry lives in ``instances_dir`` and it
        runs from ``{root}/{prefix}{member}``. Suspend, resume and decommission
        act only on these."""
        prov = self.provision
        if prov is None or name not in self.instances:
            return False
        slug = self.member_of(name)
        return (name == slug and prov.instance_file(slug).is_file()
                and self.instances[name].dir == prov.town_dir(slug))

    def instance(self, name: str) -> InstanceConfig:
        try:
            return self.instances[name]
        except KeyError:
            raise ConfigError(f"unknown instance {name!r}; configured: {', '.join(sorted(self.instances))}")


def parse_config(data: object) -> UpdaterConfig:
    try:
        return UpdaterConfig.model_validate(data)
    except ValidationError as exc:
        lines = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err["loc"])
            lines.append(f"  {loc}: {err['msg']}")
        raise ConfigError("invalid instances.yml:\n" + "\n".join(lines)) from None


def merge_instances_dir(raw: object) -> object:
    """Add the generated town entries (``regional.provision.instances_dir/*.yml``,
    one instance per file, named by the file's stem) to ``instances``. They are
    validated with everything else; a name already in instances.yml is a
    config error, never an override."""
    if not isinstance(raw, dict) or not isinstance(raw.get("regional"), dict):
        return raw
    prov = raw["regional"].get("provision")
    directory = prov.get("instances_dir") if isinstance(prov, dict) else None
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        return raw  # the model reports a bad or missing instances_dir
    directory = Path(directory)
    if not directory.is_dir():
        return raw  # no towns yet
    instances = raw.get("instances")
    instances = dict(instances) if isinstance(instances, dict) else {}
    for path in sorted(directory.glob("*.yml")):
        try:
            st = os.lstat(path)
        except OSError as exc:
            raise ConfigError(f"cannot read {path}: {exc.strerror}") from None
        if not stat.S_ISREG(st.st_mode):
            raise ConfigError(f"{path} is not a regular file")
        if st.st_mode & 0o022:
            raise ConfigError(f"{path} is writable by other users (mode {stat.filemode(st.st_mode)}); chmod 600")
        try:
            entry = yaml.safe_load(path.read_text())
        except OSError as exc:
            raise ConfigError(f"cannot read {path}: {exc.strerror}") from None
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path} is not valid YAML: {exc}") from None
        if not isinstance(entry, dict):
            raise ConfigError(f"{path}: expected one instance entry (a mapping)")
        name = path.stem
        if name in instances:
            raise ConfigError(f"{path}: instance {name!r} is already defined in instances.yml; "
                              "a generated town entry never overrides one")
        instances[name] = entry
    return {**raw, "instances": instances}


def load_config(path: Path | str = DEFAULT_CONFIG_PATH) -> UpdaterConfig:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"config file {path} does not exist") from None
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from None
    return parse_config(merge_instances_dir(raw))


def validate_tag(tag: str) -> str:
    if not TAG_RE.match(tag or ""):
        raise ConfigError(f"{tag!r} is not a valid release tag")
    return tag
