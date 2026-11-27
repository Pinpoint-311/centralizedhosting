"""Town lifecycle on the host operator: provision, suspend, resume,
decommission and prune-archives (docs/design/regional-operations.md, Part 2).

The regional console is FakeRegional (test_regional.py); every new town's own
channel is a FakeConsole on that town's backend port. Docker is FakeRunner:
``compose cp`` writes what the real one would. The AEAD is a stand-in with
AES-GCM's interface unless ``cryptography`` is importable.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import os
import stat
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import yaml

from conftest import OLD, FakeProbe, healthy, is_compose
from test_http_source import FakeConsole, ListingSource
from test_regional import FakeRegional, REGIONAL_TOKEN, _cfg
from pinpoint_updater import archive, cli, exitcodes, lifecycle, onboarding
from pinpoint_updater.config import ConfigError, load_config, parse_config
from pinpoint_updater.lockfile import LockState, read_lock, write_lock
from pinpoint_updater.request_source import HttpRequestSource
from pinpoint_updater.regional import RegionalOperationSource

JOIN = {"updater_token": "ppu_" + "t0wnt0k" * 6, "api_key": "p311_" + "fr0ntd00r" * 4}
NOW = datetime(2026, 11, 27, 12, 0, 0, tzinfo=timezone.utc)
RELOAD = ["caddy-reload", "--config", "/etc/caddy/Caddyfile"]
PAYLOAD = {"display_name": "Lakemoor", "slug": "lakemoor", "municipality": "Lakemoor Township",
           "admin_email": "clerk@lakemoor.example.org", "hostname": "lakemoor.example.org"}


class FakeAead:
    """AES-GCM's interface (encrypt/decrypt(nonce, data, aad), 16-byte tag),
    built from SHA-256: good enough to exercise the format, tamper and
    wrong-key paths when ``cryptography`` is not installed."""

    def __init__(self, key: bytes):
        assert len(key) == 32
        self.key = key

    def _stream(self, nonce, n):
        out = bytearray()
        for i in itertools.count():
            if len(out) >= n:
                return bytes(out[:n])
            out += hashlib.sha256(self.key + nonce + i.to_bytes(8, "big")).digest()

    def encrypt(self, nonce, data, aad):
        ct = bytes(a ^ b for a, b in zip(data, self._stream(nonce, len(data))))
        return ct + hmac.new(self.key, nonce + aad + ct, hashlib.sha256).digest()[:16]

    def decrypt(self, nonce, data, aad):
        ct, tag = data[:-16], data[-16:]
        if not hmac.compare_digest(tag, hmac.new(self.key, nonce + aad + ct, hashlib.sha256).digest()[:16]):
            raise ValueError("InvalidTag")
        return bytes(a ^ b for a, b in zip(ct, self._stream(nonce, len(ct))))


class Console(FakeRegional):
    """The regional console plus each new town's own channel (by port)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.towns: dict[str, FakeConsole] = {}

    def handler(self, request):
        where = f"{request.url.host}:{request.url.port}"
        if where not in ("127.0.0.1:58004", "127.0.0.1:58018"):
            self.calls.append((where, request.method, request.url.path, dict(request.headers)))
            return self.towns.setdefault(where, FakeConsole(token=JOIN["updater_token"])).handler(request)
        return super().handler(request)


# ---------------------------------------------------------------------------
# a host with templates
# ---------------------------------------------------------------------------

OVERRIDE_TMPL = """\
name: {project}
services:
  db:
    ports: ["127.0.0.1:{db_port}:5432"]
  backend:
    ports: ["127.0.0.1:{backend_port}:8000"]
    labels: {{town: "{slug}"}}
"""
ENV_TMPL = """\
DB_PASSWORD={db_password}
SECRET_KEY={secret_key}
INITIAL_ADMIN_PASSWORD={admin_password}
DB_PORT={db_port}
REDIS_PORT={redis_port}
BACKEND_PORT={backend_port}
FRONTEND_PORT={frontend_port}
PUBLIC_URL=https://{hostname}
UNKNOWN={not_a_placeholder}
"""
SITE_TMPL = "{hostname} {\n\treverse_proxy 127.0.0.1:{frontend_port}\n}\n"


def host(tmp_path: Path, **provision) -> dict:
    """The existing instance "town" (test_regional) plus a provision block."""
    raw = _cfg(tmp_path)
    (tmp_path / "pinpoint-town" / ".env.town").write_text("DB_PASSWORD=x\nDB_PORT=56501\n")
    t = tmp_path / "town-template"
    (t / "release").mkdir(parents=True, exist_ok=True)
    (t / "release" / "docker-compose.yml").write_text("services:\n  backend: {image: \"${BACKEND_IMAGE}\"}\n")
    (t / "docker-compose.override.yml.tmpl").write_text(OVERRIDE_TMPL)
    (t / "env.tmpl").write_text(ENV_TMPL)
    (t / "site.caddy.tmpl").write_text(SITE_TMPL)
    for d in ("srv", "caddy", "instances.d", "archive"):
        (tmp_path / d).mkdir(exist_ok=True)
    write_lock(tmp_path / "town-release.lock", LockState(current=OLD))
    key = tmp_path / "archive.key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    raw["regional"]["provision"] = {
        "template_dir": str(t), "root": str(tmp_path / "srv"), "prefix": "town-",
        "release_lock": str(tmp_path / "town-release.lock"), "ports": "56500-56515",
        "caddy_dir": str(tmp_path / "caddy"), "caddy_reload": RELOAD,
        "instances_dir": str(tmp_path / "instances.d"), "archive_dir": str(tmp_path / "archive"),
        "archive_key_file": str(key), "archive_days": 90, "frontdoor_url": "http://hub:8080",
        "starter_services": True, **provision,
    }
    return raw


def _is_join(args):
    return is_compose("exec")(args) and "app.cli.regional_join" in args


def _cp(args, env):
    src, dest = args[-2], Path(args[-1])
    if src.startswith("db:"):
        dest.write_bytes(b"PGDMP fake custom-format dump of lakemoor\n" * 100)
    else:
        dest.mkdir()
        (dest / "photo-1.jpg").write_bytes(b"\xff\xd8 a pothole \xff\xd9")
    return 0, "", ""


def runner_for(join_rc=0, join_out=None):
    from conftest import FakeRunner
    r = FakeRunner()
    r.on(_is_join, join_rc, json.dumps(JOIN) + "\n" if join_out is None else join_out,
         "creating key for clerk@lakemoor.example.org")
    r.rules.insert(0, (is_compose("cp"), _cp))
    return r


class Gen:
    """secrets.token_urlsafe stand-in that remembers what it handed out."""

    def __init__(self):
        self.made = []

    def __call__(self, n):
        value = f"GENSECRET{len(self.made)}x" + "q" * n
        self.made.append(value)
        return value


def poll(tmp_path, fake, raw, *, runner=None, status=200, gen=None, aead=FakeAead):
    path = tmp_path / "instances.yml"
    path.write_text(yaml.safe_dump(raw))
    h = cli.Hooks()
    h.source_factory = lambda c: ListingSource()
    runner = runner or runner_for()
    h.runner_factory = lambda: runner
    h.probe_factory = lambda url: FakeProbe([healthy("1.7.0", "aaa")])
    h.deps_overrides = {"sleep": lambda s: None}
    clock = itertools.count(0, 1000)
    urls = []

    def http_status(url):
        urls.append(url)
        return status

    h.lifecycle_overrides = {"http_status": http_status, "port_free": lambda p: True, "sleep": lambda s: None,
                             "monotonic": lambda: next(clock), "now": lambda: NOW, "aead_factory": aead,
                             "token": gen or Gen()}
    transport = httpx.MockTransport(fake.handler)
    h.http_source_factory = lambda c: HttpRequestSource(c, transport=transport, sleep=lambda s: None,
                                                        heartbeat_interval=60.0)
    h.regional_source_factory = lambda c, m: RegionalOperationSource(c, m, transport=transport, sleep=lambda s: None,
                                                                     heartbeat_interval=60.0)
    code = cli.main(["-c", str(path), "--json", "poll"], h)
    return code, runner, urls


def op(oid, kind, member="lakemoor", **kw):
    return {"id": oid, "member": member, "kind": kind, **kw}


def provision_ok(tmp_path, raw, capsys, gen=None):
    fake = Console([op(31, "provision", payload=PAYLOAD)])
    code, runner, urls = poll(tmp_path, fake, raw, gen=gen)
    captured = capsys.readouterr()
    return fake, code, runner, urls, captured


def mode(p: Path) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

def test_the_provision_block_validates(tmp_path):
    cfg = parse_config(host(tmp_path))
    prov = cfg.provision
    assert prov.port_range == (56500, 56515) and prov.archive_days == 90 and prov.starter_services
    assert prov.town_dir("lakemoor") == tmp_path / "srv" / "town-lakemoor"
    assert prov.caddy_file("lakemoor") == tmp_path / "caddy" / "town-lakemoor.caddy"
    assert prov.project("lakemoor") == "town-lakemoor"
    raw = host(tmp_path)
    for k in ("prefix", "archive_days", "starter_services"):
        del raw["regional"]["provision"][k]
    prov = parse_config(raw).provision
    assert (prov.prefix, prov.archive_days, prov.starter_services) == ("town-", 90, False)
    assert prov.base_url_template == "http://{project}-backend-1:8000"


def test_base_url_template_is_rendered(tmp_path, capsys):
    raw = host(tmp_path, base_url_template="http://127.0.0.1:{backend_port}")
    fake, code, *_ = provision_ok(tmp_path, raw, capsys)
    assert fake.provisioned["31"]["base_url"] == "http://127.0.0.1:56506"
    assert fake.provisioned["31"]["public_url"] == "https://lakemoor.example.org"


@pytest.mark.parametrize("change", [
    {"root": "srv"},                                    # relative
    {"archive_dir": "/var/lib/pinpoint updater"},        # space
    {"ports": "56500"}, {"ports": "56500-56501"}, {"ports": "80-90"}, {"ports": "56500-70000"},
    {"prefix": "Town-"}, {"prefix": "-town"},
    {"frontdoor_url": "http://user:pw@hub:8080"}, {"frontdoor_url": "hub:8080"},
    {"caddy_reload": []}, {"archive_days": 0},
    {"base_url_template": "town-backend:8000"}, {"base_url_template": "http://{db_password}@x"},
    {"surprise": 1},
])
def test_a_bad_provision_block_is_refused(tmp_path, change):
    raw = host(tmp_path)
    raw["regional"]["provision"].update(change)
    with pytest.raises(ConfigError):
        parse_config(raw)


def _entry(tmp_path, slug="birchfield", **kw):
    return {"project": f"town-{slug}", "dir": str(tmp_path / "srv" / f"town-{slug}"),
            "compose": ["docker-compose.yml"], "env_file": ".env", "app_url": "http://127.0.0.1:56511",
            "member": slug, **kw}


def test_instances_dir_entries_are_merged_at_load(tmp_path):
    raw = host(tmp_path)
    (tmp_path / "instances.yml").write_text(yaml.safe_dump(raw))
    gen = tmp_path / "instances.d" / "birchfield.yml"
    gen.write_text(yaml.safe_dump(_entry(tmp_path)))
    gen.chmod(0o600)
    cfg = load_config(tmp_path / "instances.yml")
    assert set(cfg.instances) == {"town", "birchfield"}
    assert cfg.instance_for_member("birchfield") == "birchfield"
    assert cfg.is_hosted("birchfield") and not cfg.is_hosted("town")
    # parse_config alone (add-instance, tests) never reads the directory
    assert set(parse_config(raw).instances) == {"town"}


def test_a_generated_entry_never_overrides_instances_yml(tmp_path):
    raw = host(tmp_path)
    (tmp_path / "instances.yml").write_text(yaml.safe_dump(raw))
    gen = tmp_path / "instances.d" / "town.yml"
    gen.write_text(yaml.safe_dump(_entry(tmp_path, "town")))
    gen.chmod(0o600)
    with pytest.raises(ConfigError, match="already defined in instances.yml"):
        load_config(tmp_path / "instances.yml")


@pytest.mark.parametrize("bad", ["writable", "invalid", "project_clash"])
def test_a_bad_generated_entry_is_a_config_error(tmp_path, bad):
    raw = host(tmp_path)
    (tmp_path / "instances.yml").write_text(yaml.safe_dump(raw))
    gen = tmp_path / "instances.d" / "birchfield.yml"
    entry = _entry(tmp_path)
    if bad == "invalid":
        entry["app_url"] = "https://birchfield.example.org"
    if bad == "project_clash":
        entry["project"] = "pinpoint-town"
    gen.write_text(yaml.safe_dump(entry))
    gen.chmod(0o666 if bad == "writable" else 0o600)
    with pytest.raises(ConfigError):
        load_config(tmp_path / "instances.yml")


def test_the_systemd_dropin_covers_the_provision_dirs(tmp_path):
    text = onboarding.dropin_text(parse_config(host(tmp_path)))
    for d in ("srv", "caddy", "instances.d", "archive"):
        assert f"ReadWritePaths={tmp_path / d}\n" in text


# ---------------------------------------------------------------------------
# provision
# ---------------------------------------------------------------------------

STEPS = ["validate", "render", "start", "join", "register", "route", "verify", "report"]


def test_provision_happy_path(tmp_path, capsys):
    raw = host(tmp_path)
    gen = Gen()
    fake, code, runner, urls, captured = provision_ok(tmp_path, raw, capsys, gen=gen)
    assert code == exitcodes.OK, captured.out
    assert [s["step"] for s in fake.steps["31"]] == STEPS
    assert all(s["status"] == "ok" for s in fake.steps["31"])
    assert fake.outcomes["31"] == {"status": "succeeded", "outcome": "succeeded",
                                   "message": "lakemoor is up at https://lakemoor.example.org"}
    assert fake.provisioned["31"] == {"base_url": "http://town-lakemoor-backend-1:8000",
                                      "public_url": "https://lakemoor.example.org", "api_key": JOIN["api_key"]}
    # No grants asked for a lifecycle operation.
    assert fake.grants_calls() == []
    order = [p for w, _, p, _ in fake.calls if w.endswith(":58018")]
    assert order.index("/api/internal/regional/operations/31/provisioned") < \
        order.index("/api/internal/regional/operations/31/outcome")

    d = tmp_path / "srv" / "town-lakemoor"
    assert mode(d) == 0o700
    for f in ("docker-compose.yml", "docker-compose.override.yml", ".env", "release.lock", "site.caddy", "town.json"):
        assert mode(d / f) == 0o600, f
    # Ports: 56500-56503 skipped (the existing instance's env file names 56501).
    override = (d / "docker-compose.override.yml").read_text()
    assert "name: town-lakemoor" in override and "127.0.0.1:56504:5432" in override
    assert "127.0.0.1:56506:8000" in override and 'labels: {{town: "lakemoor"}}' in override
    env = (d / ".env").read_text()
    db_pw, secret_key, admin_pw = gen.made
    assert f"DB_PASSWORD={db_pw}\nSECRET_KEY={secret_key}\nINITIAL_ADMIN_PASSWORD={admin_pw}\n" in env
    assert "FRONTEND_PORT=56507" in env and "UNKNOWN={not_a_placeholder}" in env
    assert read_lock(d / "release.lock").current == OLD
    assert (d / "site.caddy").read_text() == "lakemoor.example.org {\n\treverse_proxy 127.0.0.1:56507\n}\n"

    caddy = tmp_path / "caddy" / "town-lakemoor.caddy"
    assert caddy.read_text() == (d / "site.caddy").read_text() and mode(caddy) == 0o644
    token = tmp_path / "instances.d" / "lakemoor.token"
    entry_file = tmp_path / "instances.d" / "lakemoor.yml"
    assert token.read_text().strip() == JOIN["updater_token"] and mode(token) == 0o600 and mode(entry_file) == 0o600
    entry = yaml.safe_load(entry_file.read_text())
    assert entry == {"project": "town-lakemoor", "dir": str(d),
                     "compose": ["docker-compose.yml", "docker-compose.override.yml"], "env_file": ".env",
                     "lock_file": "release.lock", "app_url": "http://127.0.0.1:56507",
                     "api_url": "http://127.0.0.1:56506", "token_file": str(token), "member": "lakemoor"}
    cfg = load_config(tmp_path / "instances.yml")
    assert cfg.is_hosted("lakemoor") and cfg.instances["lakemoor"].updater_token() == JOIN["updater_token"]

    # Docker: up, join (exec in the backend), caddy reload; all scoped to the new project.
    compose = [c for c in runner.calls if c[:2] == ["docker", "compose"] and "town-lakemoor" in c]
    (up,) = [c for c in compose if is_compose("up")(c)]
    assert up[up.index("-p") + 1] == "town-lakemoor" and up[-8:] == ["up", "-d", "--no-build", "db", "redis", "backend", "worker", "frontend"]
    assert up[up.index("-f") + 1] == str(d / "docker-compose.yml")
    (join,) = [c for c in runner.calls if _is_join(c)]
    assert join[join.index("exec"):] == ["exec", "-T", "backend", "python", "-m", "app.cli.regional_join",
                                         "--frontdoor-url=http://hub:8080",
                                         "--key-contact=clerk@lakemoor.example.org", "--starter-services"]
    assert RELOAD in runner.calls
    assert urls == ["https://lakemoor.example.org/api/health/quick"]

    # No secret anywhere it could be read back.
    log = (tmp_path / "log" / "lakemoor.jsonl").read_text()
    seen = [captured.out, captured.err, log, json.dumps(fake.steps), json.dumps(fake.outcomes)]
    for secret in [*gen.made, *JOIN.values(), REGIONAL_TOKEN]:
        for text in seen:
            assert secret not in text
    assert json.loads(captured.out)["_regional"]["ran"] == [
        {"operation": "31", "member": "lakemoor", "kind": "provision", "outcome": "succeeded"}]


@pytest.mark.parametrize("join_rc,join_out", [(3, ""), (1, ""), (0, "not json\n"),
                                              (0, json.dumps({"updater_token": "short"}) + "\n")])
def test_a_failed_join_is_undone_in_reverse(tmp_path, capsys, join_rc, join_out):
    raw = host(tmp_path)
    fake = Console([op(32, "provision", payload=PAYLOAD)])
    runner = runner_for(join_rc, join_out)
    code, runner, _ = poll(tmp_path, fake, raw, runner=runner)
    captured = capsys.readouterr()
    steps = fake.steps["32"]
    assert [s["step"] for s in steps] == ["validate", "render", "start", "join", "undo"]
    assert steps[3]["status"] == "failed" and steps[4]["status"] == "ok"
    assert steps[4]["detail"] == "removed compose down --volumes, dir"
    if join_rc == 3:
        assert "already joined" in steps[3]["detail"]
        assert len([c for c in runner.calls if _is_join(c)]) == 1        # never retried
    assert fake.outcomes["32"]["status"] == "failed" and fake.outcomes["32"]["outcome"] == "failed"
    assert "32" not in fake.provisioned
    assert not (tmp_path / "srv" / "town-lakemoor").exists()
    assert list((tmp_path / "instances.d").iterdir()) == [] and list((tmp_path / "caddy").iterdir()) == []
    (down,) = [c for c in runner.calls if is_compose("down")(c)]
    assert down[down.index("-p") + 1] == "town-lakemoor" and "--volumes" in down
    assert RELOAD not in runner.calls
    assert code == exitcodes.ERROR
    for text in (captured.out, captured.err, json.dumps(fake.steps), json.dumps(fake.outcomes)):
        assert JOIN["api_key"] not in text and "clerk@lakemoor" not in text


def test_a_failed_verify_is_undone_in_reverse(tmp_path, capsys):
    raw = host(tmp_path)
    fake = Console([op(33, "provision", payload=PAYLOAD)])
    code, runner, urls = poll(tmp_path, fake, raw, status=502)
    steps = fake.steps["33"]
    assert [s["step"] for s in steps] == ["validate", "render", "start", "join", "register", "route", "verify", "undo"]
    assert steps[6]["status"] == "failed" and "answered 502" in steps[6]["detail"]
    assert steps[7]["detail"] == "removed caddy file, instance entry, compose down --volumes, dir"
    assert "33" not in fake.provisioned and fake.outcomes["33"]["outcome"] == "failed"
    assert "failed at verify" in fake.outcomes["33"]["message"]
    # caddy file removed and reloaded before compose down; everything gone
    reloads = [i for i, c in enumerate(runner.calls) if c == RELOAD]
    (down,) = [i for i, c in enumerate(runner.calls) if is_compose("down")(c)]
    assert len(reloads) == 2 and reloads[-1] < down
    assert not (tmp_path / "srv" / "town-lakemoor").exists()
    assert list((tmp_path / "instances.d").iterdir()) == [] and list((tmp_path / "caddy").iterdir()) == []
    out = json.loads(capsys.readouterr().out)
    assert JOIN["updater_token"] not in json.dumps(out)


@pytest.mark.parametrize("payload", [
    {**PAYLOAD, "slug": "Lake Moor"},
    {**PAYLOAD, "slug": "birchfield"},                       # not the operation's member
    {**PAYLOAD, "hostname": "https://lakemoor.example.org"},
    {**PAYLOAD, "hostname": "lakemoor..example.org"},
    {**PAYLOAD, "hostname": "lakemoor.example.org\nevil.example.org"},
    {**PAYLOAD, "hostname": "localhost"},
    {**PAYLOAD, "hostname": "lakemoor.example.org\n"},
    {**PAYLOAD, "hostname": "Lakemoor.example.org"},
    {**PAYLOAD, "admin_email": "--frontdoor-url=http://evil"},
    None,
])
def test_a_bad_payload_is_refused_and_nothing_is_created(tmp_path, capsys, payload):
    raw = host(tmp_path)
    fake = Console([op(34, "provision", payload=payload)])
    code, runner, _ = poll(tmp_path, fake, raw)
    assert fake.outcomes["34"]["status"] == "refused" and fake.outcomes["34"]["outcome"] == "invalid_request"
    assert code == exitcodes.REFUSED
    assert list((tmp_path / "srv").iterdir()) == [] and list((tmp_path / "caddy").iterdir()) == []
    assert not any("town-lakemoor" in c or "app.cli.regional_join" in c for c in runner.calls)


@pytest.mark.parametrize("slug", ["Lake Moor", "lakemoor\n", "../lakemoor", "_lakemoor"])
def test_a_bad_member_slug_is_refused(tmp_path, capsys, slug):
    fake = Console([op(35, "provision", member=slug, payload={**PAYLOAD, "slug": slug})])
    poll(tmp_path, fake, host(tmp_path))
    assert fake.outcomes["35"]["outcome"] == "invalid_request"
    assert list((tmp_path / "srv").iterdir()) == []


def test_a_slug_in_use_is_refused(tmp_path, capsys):
    fake = Console([op(36, "provision", member="town", payload={**PAYLOAD, "slug": "town"})])
    code, runner, _ = poll(tmp_path, fake, host(tmp_path))
    assert fake.outcomes["36"]["status"] == "refused" and fake.outcomes["36"]["outcome"] == "slug_in_use"
    assert [s["step"] for s in fake.steps["36"]] == ["validate"]
    assert [p.name for p in (tmp_path / "srv").iterdir()] == [".pinpoint-updater.lock"]


def test_a_secret_placeholder_outside_env_tmpl_is_refused(tmp_path, capsys):
    raw = host(tmp_path)
    (tmp_path / "town-template" / "site.caddy.tmpl").write_text("{hostname} {\n\tbasicauth {admin_password}\n}\n")
    fake = Console([op(37, "provision", payload=PAYLOAD)])
    poll(tmp_path, fake, raw)
    assert fake.outcomes["37"]["outcome"] == "not_ready" and "env.tmpl" in fake.outcomes["37"]["message"]


def test_without_a_provision_block_lifecycle_operations_are_refused(tmp_path, capsys):
    fake = Console([op(38, "provision", payload=PAYLOAD), op(39, "suspend", member="town")])
    poll(tmp_path, fake, _cfg(tmp_path))
    assert fake.outcomes["38"]["outcome"] == "not_configured" and fake.outcomes["39"]["outcome"] == "not_configured"


def test_lifecycle_operations_need_two_people(tmp_path, capsys):
    fake = Console([op(40, "provision", payload=PAYLOAD, requested_by="alice", approved_by="alice")])
    poll(tmp_path, fake, host(tmp_path))
    assert fake.outcomes["40"]["outcome"] == "not_confirmed"
    assert list((tmp_path / "srv").iterdir()) == []


def test_ports_skip_listening_ports_and_run_out(tmp_path):
    cfg = parse_config(host(tmp_path))
    life = lifecycle.Lifecycle(cfg, None, None, None, None, port_free=lambda p: p not in (56506,))
    # 56500-03 used by the town's env file, 56504-07 has a listening port
    assert life.allocate_ports() == {"db_port": 56508, "redis_port": 56509, "backend_port": 56510,
                                     "frontend_port": 56511}
    life.port_free = lambda p: False
    with pytest.raises(lifecycle.StepFailed, match="no 4 free"):
        life.allocate_ports()


# ---------------------------------------------------------------------------
# suspend / resume
# ---------------------------------------------------------------------------

def test_suspend_and_resume_swap_the_site_block(tmp_path, capsys):
    raw = host(tmp_path)
    provision_ok(tmp_path, raw, capsys)
    d = tmp_path / "srv" / "town-lakemoor"
    caddy = tmp_path / "caddy" / "town-lakemoor.caddy"
    site = caddy.read_text()

    fake = Console([op(41, "suspend")])
    code, runner, _ = poll(tmp_path, fake, raw)
    capsys.readouterr()
    assert fake.outcomes["41"] == {"status": "succeeded", "outcome": "succeeded",
                                   "message": "lakemoor suspended; data kept"}
    assert [s["step"] for s in fake.steps["41"]] == ["stop", "route"]
    assert caddy.read_text() == ('lakemoor.example.org {\n\trespond "This service is temporarily unavailable." 503\n}\n')
    (stop,) = [c for c in runner.calls if is_compose("stop")(c)]
    assert stop[stop.index("-p") + 1] == "town-lakemoor" and stop[-1] == "stop"
    assert runner.calls.index(RELOAD) > runner.calls.index(stop)
    assert (d / ".pinpoint-suspended").is_file() and (d / ".env").is_file()   # data kept
    assert fake.grants_calls() == []

    fake = Console([op(42, "resume")])
    code, runner, urls = poll(tmp_path, fake, raw)
    assert fake.outcomes["42"]["outcome"] == "succeeded", fake.steps
    assert [s["step"] for s in fake.steps["42"]] == ["route", "start", "verify"]
    assert caddy.read_text() == site and not (d / ".pinpoint-suspended").exists()
    assert any(is_compose("start")(c) for c in runner.calls)
    assert urls == ["https://lakemoor.example.org/api/health/quick"]


def test_a_resume_that_does_not_verify_stays_suspended(tmp_path, capsys):
    raw = host(tmp_path)
    provision_ok(tmp_path, raw, capsys)
    poll(tmp_path, Console([op(43, "suspend")]), raw)
    fake = Console([op(44, "resume")])
    poll(tmp_path, fake, raw, status=503)
    assert fake.outcomes["44"]["outcome"] == "failed" and "still suspended" in fake.outcomes["44"]["message"]
    assert "503" in (tmp_path / "caddy" / "town-lakemoor.caddy").read_text()
    assert (tmp_path / "srv" / "town-lakemoor" / ".pinpoint-suspended").is_file()


def test_lifecycle_operations_on_an_instance_this_host_did_not_set_up_are_refused(tmp_path, capsys):
    fake = Console([op(45, "suspend", member="town"), op(46, "decommission", member="town"),
                    op(47, "resume", member="nowhere")])
    code, runner, _ = poll(tmp_path, fake, host(tmp_path))
    assert fake.outcomes["45"]["outcome"] == "not_hosted" and fake.outcomes["46"]["outcome"] == "not_hosted"
    assert fake.outcomes["47"]["outcome"] == "unknown_member"
    assert not any(is_compose(s)(c) for c in runner.calls for s in ("stop", "down"))


# ---------------------------------------------------------------------------
# decommission
# ---------------------------------------------------------------------------

def _suspended_town(tmp_path, capsys):
    raw = host(tmp_path)
    provision_ok(tmp_path, raw, capsys)
    poll(tmp_path, Console([op(50, "suspend")]), raw)
    capsys.readouterr()
    return raw


def test_decommission_refuses_an_active_town(tmp_path, capsys):
    raw = host(tmp_path)
    provision_ok(tmp_path, raw, capsys)
    fake = Console([op(51, "decommission")])
    code, runner, _ = poll(tmp_path, fake, raw)
    assert fake.outcomes["51"]["status"] == "refused" and fake.outcomes["51"]["outcome"] == "not_suspended"
    assert "archive" not in fake.outcomes["51"]
    assert (tmp_path / "srv" / "town-lakemoor").is_dir() and not any(is_compose("down")(c) for c in runner.calls)
    assert list((tmp_path / "archive").iterdir()) == []


@pytest.mark.parametrize("breakage", ["pg_dump", "uploads", "key_mode", "no_cipher"])
def test_decommission_removes_nothing_without_a_verified_archive(tmp_path, capsys, breakage):
    raw = _suspended_town(tmp_path, capsys)
    runner = runner_for()
    cipher = FakeAead
    if breakage == "pg_dump":
        runner.on(lambda a: is_compose("exec")(a) and "pg_dump" in a[-1], 1, "", "pg_dump: error")
    elif breakage == "uploads":
        runner.rules.insert(0, (lambda a: is_compose("cp")(a) and a[-2].startswith("backend:"), (1, "", "no such")))
    elif breakage == "key_mode":
        (tmp_path / "archive.key").chmod(0o644)
    else:
        def cipher(key):
            raise archive.ArchiveError("AES-GCM needs the 'cryptography' package")
    fake = Console([op(52, "decommission")])
    code, runner, _ = poll(tmp_path, fake, raw, runner=runner, aead=cipher)
    assert fake.outcomes["52"]["status"] == "refused" and fake.outcomes["52"]["outcome"] == "archive_failed"
    assert [s["step"] for s in fake.steps["52"]] == ["archive"]
    assert (tmp_path / "srv" / "town-lakemoor" / ".env").is_file()
    assert (tmp_path / "instances.d" / "lakemoor.yml").is_file() and (tmp_path / "caddy" / "town-lakemoor.caddy").is_file()
    assert not any(is_compose("down")(c) for c in runner.calls)
    assert list((tmp_path / "archive").iterdir()) == []                # no partial file, no staging left


@pytest.mark.parametrize("real_aes", [False, True])
def test_decommission_archives_verifies_then_removes(tmp_path, capsys, real_aes):
    if real_aes:
        pytest.importorskip("cryptography")
    cipher = archive.default_aead if real_aes else FakeAead
    raw = _suspended_town(tmp_path, capsys)
    d = tmp_path / "srv" / "town-lakemoor"
    env_before = (d / ".env").read_text()
    fake = Console([op(53, "decommission")])
    code, runner, _ = poll(tmp_path, fake, raw, aead=cipher)
    captured = capsys.readouterr()
    assert code == exitcodes.OK, fake.steps
    ref = "lakemoor-20261127T120000Z.ppa"
    until = (NOW.date() + timedelta(days=90)).isoformat()
    assert fake.outcomes["53"]["archive"] == {"ref": ref, "kept_until": until} == {"ref": ref, "kept_until": "2027-02-25"}
    assert fake.outcomes["53"]["status"] == "succeeded"
    assert [s["step"] for s in fake.steps["53"]] == ["archive", "remove"]
    assert fake.steps["53"][1]["detail"] == "containers and volumes, dir, caddy file, instance entry and token"

    # Removal order: down --volumes, then the dir, caddy file + reload, entry + token.
    calls = runner.calls
    dump = next(i for i, c in enumerate(calls) if is_compose("exec")(c) and "pg_dump" in c[-1])
    (down,) = [i for i, c in enumerate(calls) if is_compose("down")(c)]
    assert calls[down][calls[down].index("-p") + 1] == "town-lakemoor" and "--volumes" in calls[down]
    assert dump < down and calls.index(RELOAD) > down
    assert not d.exists() and not (tmp_path / "caddy" / "town-lakemoor.caddy").exists()
    assert not (tmp_path / "instances.d" / "lakemoor.yml").exists()
    assert not (tmp_path / "instances.d" / "lakemoor.token").exists()
    assert "lakemoor" not in load_config(tmp_path / "instances.yml").instances

    # The archive: 0600, sidecar, decrypts to what the town had.
    files = sorted(p.name for p in (tmp_path / "archive").iterdir())
    assert files == [ref, ref + ".json"]
    path = tmp_path / "archive" / ref
    assert mode(path) == 0o600 and mode(Path(str(path) + ".json")) == 0o600
    meta = json.loads(Path(str(path) + ".json").read_text())
    assert meta["kept_until"] == until and meta["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    key = (tmp_path / "archive.key").read_bytes()
    out = tmp_path / "restored"
    out.mkdir(mode=0o700)
    manifest = archive.extract_archive(path, cipher(key), out)
    assert set(manifest["files"]) == {"db.dump", "env", "release.lock", "uploads.tar"}
    assert (out / "env").read_text() == env_before
    assert (out / "db.dump").read_bytes().startswith(b"PGDMP")
    assert read_lock(out / "release.lock").current == OLD
    with tarfile.open(out / "uploads.tar") as tar:
        assert tar.extractfile("uploads/photo-1.jpg").read() == b"\xff\xd8 a pothole \xff\xd9"
    # The .env's secrets are in the archive (encrypted), never in a report.
    for text in (captured.out, captured.err, json.dumps(fake.steps), json.dumps(fake.outcomes)):
        assert "GENSECRET" not in text


# ---------------------------------------------------------------------------
# the archive format
# ---------------------------------------------------------------------------

def _archive(tmp_path, aead, size=3 * archive.CHUNK + 5):
    src = tmp_path / "db.dump"
    src.write_bytes(os.urandom(size))
    path = tmp_path / "birchfield-20261127T120000Z.ppa"
    archive.write_archive(path, [("db.dump", src)], aead, info={"slug": "birchfield"})
    return src, path


def test_the_archive_rejects_a_wrong_key_tampering_and_truncation(tmp_path):
    key = os.urandom(32)
    src, path = _archive(tmp_path, FakeAead(key))
    assert archive.verify_archive(path, FakeAead(key))["files"]["db.dump"]["size"] == src.stat().st_size
    with pytest.raises(archive.ArchiveError, match="does not decrypt"):
        archive.verify_archive(path, FakeAead(os.urandom(32)))
    blob = bytearray(path.read_bytes())
    for mutate in (lambda b: b.__setitem__(len(b) // 2, b[len(b) // 2] ^ 1),       # flipped bit
                   lambda b: b.__delitem__(slice(len(b) - 40, None)),              # truncated
                   lambda b: b.extend(b"more")):                                   # extended
        bad = bytearray(blob)
        mutate(bad)
        p = tmp_path / "bad.ppa"
        p.write_bytes(bad)
        with pytest.raises(archive.ArchiveError):
            archive.verify_archive(p, FakeAead(key))
    # Dropping a whole middle record is caught too (the counter is in the nonce).
    rec = 4 + archive.CHUNK + 16
    p.write_bytes(blob[:12] + blob[12 + rec:])
    with pytest.raises(archive.ArchiveError):
        archive.verify_archive(p, FakeAead(key))
    with pytest.raises(archive.ArchiveError, match="cannot create"):
        archive.write_archive(path, [("db.dump", src)], FakeAead(key), info={})  # never overwrites


def test_the_archive_round_trips_with_real_aes_gcm(tmp_path):
    pytest.importorskip("cryptography")
    key = os.urandom(32)
    src, path = _archive(tmp_path, archive.default_aead(key))
    out = tmp_path / "out"
    out.mkdir()
    archive.extract_archive(path, archive.default_aead(key), out)
    assert (out / "db.dump").read_bytes() == src.read_bytes()
    with pytest.raises(archive.ArchiveError):
        archive.verify_archive(path, archive.default_aead(os.urandom(32)))


def test_the_archive_key_file_is_checked(tmp_path):
    k = tmp_path / "k"
    k.write_text(os.urandom(32).hex() + "\n")
    k.chmod(0o600)
    assert len(archive.read_key(k)) == 32
    k.write_bytes(b"short")
    with pytest.raises(archive.ArchiveError, match="32 random bytes"):
        archive.read_key(k)
    k.write_bytes(os.urandom(32))
    k.chmod(0o604)
    with pytest.raises(archive.ArchiveError, match="every user"):
        archive.read_key(k)


# ---------------------------------------------------------------------------
# prune-archives
# ---------------------------------------------------------------------------

def test_prune_archives_deletes_only_what_is_past_kept_until(tmp_path, capsys):
    raw = host(tmp_path)
    (tmp_path / "instances.yml").write_text(yaml.safe_dump(raw))
    adir = tmp_path / "archive"
    today = datetime.now(timezone.utc).date()

    def make(name, kept_until=None):
        (adir / name).write_bytes(b"PPA1")
        if kept_until is not None:
            (adir / (name + ".json")).write_text(json.dumps({"kept_until": kept_until.isoformat()}))

    make("lakemoor-20200101T000000Z.ppa", today - timedelta(days=1))      # expired (sidecar)
    make("birchfield-20200101T000000Z.ppa", today + timedelta(days=1))    # kept (sidecar wins over the name)
    old = (today - timedelta(days=200)).strftime("%Y%m%dT000000Z")
    make(f"oldtown-{old}.ppa")                                            # no sidecar: name + archive_days
    make(f"newtown-{today.strftime('%Y%m%dT000000Z')}.ppa")
    make("notes.ppa")                                                    # not an archive name: never touched
    (adir / "readme.txt").write_text("x")

    h = cli.Hooks()
    h.source_factory = lambda c: ListingSource()
    assert cli.main(["-c", str(tmp_path / "instances.yml"), "--json", "prune-archives", "--dry-run"], h) == 0
    out = json.loads(capsys.readouterr().out)
    assert sorted(r["ref"] for r in out["removed"]) == ["lakemoor-20200101T000000Z.ppa", f"oldtown-{old}.ppa"]
    assert out["dry_run"] and (adir / "lakemoor-20200101T000000Z.ppa").exists()

    assert cli.main(["-c", str(tmp_path / "instances.yml"), "--json", "prune-archives"], h) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["skipped"] == ["notes.ppa"]
    assert sorted(p.name for p in adir.iterdir()) == sorted([
        "birchfield-20200101T000000Z.ppa", "birchfield-20200101T000000Z.ppa.json",
        f"newtown-{today.strftime('%Y%m%dT000000Z')}.ppa", "notes.ppa", "readme.txt"])


def test_prune_archives_without_a_provision_block_is_a_usage_error(tmp_path, capsys):
    (tmp_path / "instances.yml").write_text(yaml.safe_dump(_cfg(tmp_path)))
    h = cli.Hooks()
    h.source_factory = lambda c: ListingSource()
    assert cli.main(["-c", str(tmp_path / "instances.yml"), "prune-archives"], h) == exitcodes.USAGE
