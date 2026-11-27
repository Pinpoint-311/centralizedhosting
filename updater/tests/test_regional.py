"""The host operator: operations from a regional console (RegionalOperationSource
and the regional share of `poll`).

One MockTransport plays both sides: the regional console's operator channel
(/api/internal/regional/*, its own token) on the console's port, and the
member's own updater channel (/api/internal/updater/*, the instance's token)
on the instance's backend port, where /grants answers what the member allows.
"""

from __future__ import annotations

import json
import time

import httpx
import pytest
import yaml

from conftest import (FakeProbe, base_config, good_runner, healthy, is_compose, make_instance_dir,
                      write_secret)
from test_http_source import TOKEN, FakeConsole, ListingSource
from pinpoint_updater import cli, exitcodes, onboarding
from pinpoint_updater.config import ConfigError, parse_config
from pinpoint_updater.lockfile import read_lock
from pinpoint_updater.locking import InstanceLock
from pinpoint_updater.request_source import HttpRequestSource, TwoPersonApproval
from pinpoint_updater.regional import RegionalOperationSource

REGIONAL_TOKEN = "ppu_" + "h0st0p" * 7
CONSOLE_URL = "http://127.0.0.1:58018"


class FakeRegional:
    """The console's operator channel, after docs/design/regional-operations.md."""

    def __init__(self, operations=None, grants=None, token=REGIONAL_TOKEN):
        self.token = token
        self.ops = {str(o["id"]): {"status": "approved", "requested_by": "alice", "approved_by": "bob", **o}
                    for o in (operations or [])}
        self.grants = {"host_operations": True, "recovery_contact_set": True} if grants is None else grants
        self.member = FakeConsole()          # the member's own channel (releases, requests)
        self.steps: dict[str, list] = {}
        self.outcomes: dict[str, dict] = {}
        self.provisioned: dict[str, dict] = {}
        self.calls: list[tuple[str, str, str, dict]] = []   # (host:port, method, path, headers)
        self.heartbeats: dict[str, int] = {}
        self.lease: float | None = None
        self.last: dict[str, float] = {}
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        where = f"{request.url.host}:{request.url.port}"
        path = request.url.path
        self.calls.append((where, request.method, path, dict(request.headers)))
        if where == "127.0.0.1:58004":
            if path == "/api/internal/updater/grants":
                if request.headers.get("authorization") != f"Bearer {TOKEN}":
                    return httpx.Response(401)
                return httpx.Response(200, json=self.grants)
            return self.member.handler(request)
        assert where == "127.0.0.1:58018", where
        if self.down:
            raise httpx.ConnectError("connection refused")
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"detail": "Invalid or revoked updater token"})
        assert path.startswith("/api/internal/regional/")
        rest = path[len("/api/internal/regional"):]
        body = json.loads(request.content) if request.content else None
        if rest == "/operations" and request.method == "GET":
            return httpx.Response(200, json=[{k: v for k, v in o.items() if k != "status"}
                                             for o in self.ops.values() if o["status"] == "approved"])
        _, oid, kind = rest.strip("/").split("/")
        op = self.ops.get(oid)
        if op is None:
            return httpx.Response(404)
        if kind == "claim":
            if op["status"] != "approved":
                return httpx.Response(409)
            op["status"] = "running"
            self.last[oid] = time.monotonic()
            return httpx.Response(200, json={"claimed": True})
        if op["status"] == "running" and self.lease is not None and time.monotonic() - self.last[oid] > self.lease:
            op["status"] = "failed"
        if op["status"] != "running":
            return httpx.Response(409)
        self.last[oid] = time.monotonic()
        if kind == "heartbeat":
            self.heartbeats[oid] = self.heartbeats.get(oid, 0) + 1
        elif kind == "steps":
            assert set(body) == {"step", "status", "detail"} and body["status"] in ("ok", "failed", "info")
            self.steps.setdefault(oid, []).append(body)
        elif kind == "provisioned":
            assert op["kind"] == "provision" and set(body) == {"base_url", "public_url", "api_key"}
            self.provisioned[oid] = body
        elif kind == "outcome":
            assert set(body) in ({"status", "outcome", "message"}, {"status", "outcome", "message", "archive"})
            assert body["status"] in ("succeeded", "failed", "refused")
            op["status"] = body["status"]
            self.outcomes[oid] = body
        return httpx.Response(200, json={"ok": True})

    def console_calls(self):
        return [(m, p) for w, m, p, _ in self.calls if w == "127.0.0.1:58018"]

    def grants_calls(self):
        return [c for c in self.calls if c[2] == "/api/internal/updater/grants"]


def _cfg(tmp_path, *, member=None, regional=True, token_file="updater.token"):
    make_instance_dir(tmp_path)
    write_secret(tmp_path / "pinpoint-town" / "updater.token", TOKEN + "\n")
    write_secret(tmp_path / "regional.token", REGIONAL_TOKEN + "\n")
    inst = {"token_file": token_file, "api_url": "http://127.0.0.1:58004"}
    if member:
        inst["member"] = member
    cfg = base_config(tmp_path, **inst)
    if regional:
        cfg["regional"] = {"console": CONSOLE_URL, "token_file": str(tmp_path / "regional.token")}
    return cfg


def _poll(tmp_path, fake, *, cfg=None, runner=None, probe=None, heartbeat=60.0):
    path = tmp_path / "instances.yml"
    path.write_text(yaml.safe_dump(cfg or _cfg(tmp_path)))
    h = cli.Hooks()
    h.source_factory = lambda c: ListingSource()
    runner = runner or good_runner()
    h.runner_factory = lambda: runner
    probe = probe or FakeProbe([healthy("1.7.0", "aaa")])
    h.probe_factory = lambda url: probe
    h.deps_overrides = {"sleep": lambda s: None}
    transport = httpx.MockTransport(fake.handler)
    h.http_source_factory = lambda c: HttpRequestSource(c, transport=transport, sleep=lambda s: None,
                                                        heartbeat_interval=heartbeat)
    h.regional_source_factory = lambda c, m: RegionalOperationSource(c, m, transport=transport, sleep=lambda s: None,
                                                                     heartbeat_interval=heartbeat)
    code = cli.main(["-c", str(path), "--json", "poll"], h)
    return code, runner


def _out(capsys):
    captured = capsys.readouterr()
    return json.loads(captured.out), captured


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

def test_the_regional_block_and_member_slugs_validate(tmp_path):
    cfg = parse_config(_cfg(tmp_path, member="springfield"))
    assert cfg.regional.console == CONSOLE_URL and cfg.regional.token() == REGIONAL_TOKEN
    assert cfg.member_of("town") == "springfield" and cfg.instance_for_member("springfield") == "town"
    assert cfg.instance_for_member("town") is None
    plain = parse_config(_cfg(tmp_path))
    assert plain.member_of("town") == "town" and plain.instance_for_member("town") == "town"
    assert parse_config(_cfg(tmp_path, regional=False)).regional is None


@pytest.mark.parametrize("change", [
    {"console": "https://console.example.gov"},          # not loopback
    {"console": "ftp://127.0.0.1:58018"},
    {"console": "http://127.0.0.1:58018/api"},           # scheme://host:port only
    {"token_file": "regional.token"},                    # relative
    {"token_file": "/etc/pinpoint updater/regional.token"},
    {"extra": True},                                     # unknown key
])
def test_a_bad_regional_block_is_refused(tmp_path, change):
    raw = _cfg(tmp_path)
    raw["regional"].update(change)
    with pytest.raises(ConfigError):
        parse_config(raw)


def test_member_slugs_are_checked_and_unique(tmp_path):
    with pytest.raises(ConfigError):
        parse_config(_cfg(tmp_path, member="Spring Field"))
    raw = _cfg(tmp_path, member="other")
    other = tmp_path / "o"
    other.mkdir()
    raw["instances"]["other"] = {**raw["instances"]["town"], "project": "pinpoint-other",
                                 "dir": str(make_instance_dir(other)), "member": None}
    with pytest.raises(ConfigError, match="same regional member"):
        parse_config(raw)


def test_a_world_readable_console_token_is_refused_and_the_pass_goes_on(tmp_path, capsys):
    raw = _cfg(tmp_path)
    (tmp_path / "regional.token").chmod(0o644)
    fake = FakeRegional([{"id": 1, "member": "town", "kind": "restart"}])
    code, _ = _poll(tmp_path, fake, cfg=raw)
    out, _ = _out(capsys)
    assert code == exitcodes.ERROR and "accessible to every user" in out["_regional"]["request_error"]
    assert "pending" in out["town"] and fake.console_calls() == []


# ---------------------------------------------------------------------------
# the channel: pending, claim, grants, steps, outcome
# ---------------------------------------------------------------------------

def test_a_restart_goes_pending_claim_grants_run_and_reports_in_the_console_s_shapes(tmp_path, capsys):
    fake = FakeRegional([{"id": 21, "member": "town", "kind": "restart", "reason": "stuck worker"}])
    code, runner = _poll(tmp_path, fake)
    out, captured = _out(capsys)
    assert code == exitcodes.OK, out
    assert out["_regional"]["ran"] == [{"operation": "21", "member": "town", "kind": "restart", "outcome": "succeeded"}]
    calls = fake.console_calls()
    assert calls[:2] == [("GET", "/api/internal/regional/operations"), ("POST", "/api/internal/regional/operations/21/claim")]
    assert calls[-1] == ("POST", "/api/internal/regional/operations/21/outcome")
    assert [s["step"] for s in fake.steps["21"]] == ["restart", "health"]
    assert fake.outcomes["21"]["status"] == "succeeded" and fake.outcomes["21"]["outcome"] == "succeeded"
    # Each channel got its own token; the member's grants were asked after the claim.
    for where, _, path, headers in fake.calls:
        want = REGIONAL_TOKEN if where.endswith(":58018") else TOKEN
        assert headers["authorization"] == f"Bearer {want}" and headers["user-agent"].startswith("pinpoint-updater/")
    assert len(fake.grants_calls()) == 1
    order = [p for _, _, p, _ in fake.calls]
    assert order.index("/api/internal/updater/grants") > order.index("/api/internal/regional/operations/21/claim")
    # Only this instance's project restarted.
    (restart,) = [c for c in runner.calls if is_compose("restart")(c)]
    assert restart[restart.index("-p") + 1] == "pinpoint-town"
    # Tokens never reach output or the local log.
    log = (tmp_path / "log" / "town.jsonl").read_text()
    for text in (captured.out, captured.err, log, json.dumps(fake.steps), json.dumps(fake.outcomes)):
        assert REGIONAL_TOKEN not in text and TOKEN not in text


def test_both_approvers_are_recorded_and_the_engine_gets_the_right_instance(tmp_path, capsys, monkeypatch):
    seen = []
    real = cli._run_request

    def spy(args, engine, requests, req, approval):
        seen.append((engine.name, req, approval, requests))
        return real(args, engine, requests, req, approval)

    monkeypatch.setattr(cli, "_run_request", spy)
    fake = FakeRegional([{"id": 9, "member": "springfield", "kind": "upgrade", "tag": "v1.8.0",
                          "requested_by": "alice", "approved_by": "bob"}])
    probe = FakeProbe([healthy("1.7.0", "aaa"), healthy("1.7.0", "aaa"), healthy("1.8.0", "bbb")])
    code, runner = _poll(tmp_path, fake, cfg=_cfg(tmp_path, member="springfield"), probe=probe)
    out, _ = _out(capsys)
    assert code == exitcodes.OK, out
    ((name, req, approval, requests),) = seen
    assert name == "town" and isinstance(requests, RegionalOperationSource) and isinstance(approval, TwoPersonApproval)
    assert (req.instance, req.action, req.tag, req.id, req.source) == ("town", "upgrade", "v1.8.0", "9", "regional")
    assert req.approvals == ["alice", "bob"] and not req.allow_downgrade and not req.allow_destructive
    assert read_lock(tmp_path / "pinpoint-town" / "release.lock").current.version == "v1.8.0"
    names = [s["step"] for s in fake.steps["9"]]
    assert names[0] == "resolve" and "backup" in names and names[-1] == "commit"
    assert fake.outcomes["9"] == {"status": "succeeded", "outcome": "succeeded",
                                  "message": "town upgraded v1.7.0 → v1.8.0"}
    # The member's own console hears what runs now.
    assert fake.member.releases["current"]["version"] == "v1.8.0"


def test_an_operation_its_requester_approved_is_refused(tmp_path, capsys):
    fake = FakeRegional([{"id": 3, "member": "town", "kind": "restart", "requested_by": "alice",
                          "approved_by": "alice"}])
    code, runner = _poll(tmp_path, fake)
    assert fake.outcomes["3"]["status"] == "refused" and fake.outcomes["3"]["outcome"] == "not_confirmed"
    assert not runner.subcommand_calls("restart")


# ---------------------------------------------------------------------------
# the member decides
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind,tag", [("upgrade", "v1.8.0"), ("rollback", None), ("restart", None)])
def test_host_operations_off_refuses_not_allowed(tmp_path, capsys, kind, tag):
    fake = FakeRegional([{"id": 5, "member": "town", "kind": kind, "tag": tag}],
                        grants={"host_operations": False, "recovery_contact_set": True})
    code, runner = _poll(tmp_path, fake)
    assert fake.outcomes["5"] == {"status": "refused", "outcome": "not_allowed",
                                  "message": "the member has not allowed the host to operate this instance"}
    assert code == exitcodes.REFUSED
    assert not any(runner.subcommand_calls(s) for s in ("restart", "up", "pull", "run", "exec"))


@pytest.mark.parametrize("grants", [{"host_operations": "yes", "recovery_contact_set": 1}, {}, ["host_operations"]])
def test_only_a_literal_true_grants_anything(tmp_path, capsys, grants):
    fake = FakeRegional([{"id": 5, "member": "town", "kind": "restart"},
                         {"id": 6, "member": "town", "kind": "recovery_link"}], grants=grants)
    _poll(tmp_path, fake)
    assert fake.outcomes["5"]["outcome"] in ("not_allowed", "grants_unavailable")
    assert fake.outcomes["6"]["outcome"] in ("no_recovery_contact", "grants_unavailable")


def test_recovery_link_without_a_recovery_contact_is_refused(tmp_path, capsys):
    fake = FakeRegional([{"id": 7, "member": "town", "kind": "recovery_link"}],
                        grants={"host_operations": True, "recovery_contact_set": False})
    code, runner = _poll(tmp_path, fake)
    assert fake.outcomes["7"]["status"] == "refused" and fake.outcomes["7"]["outcome"] == "no_recovery_contact"
    assert not runner.subcommand_calls("exec")


def test_an_unknown_member_is_refused_without_asking_anyone(tmp_path, capsys):
    fake = FakeRegional([{"id": 8, "member": "elsewhere", "kind": "restart"}])
    code, runner = _poll(tmp_path, fake)
    out, _ = _out(capsys)
    assert fake.outcomes["8"]["status"] == "refused" and fake.outcomes["8"]["outcome"] == "unknown_member"
    assert ("POST", "/api/internal/regional/operations/8/claim") in fake.console_calls()
    assert fake.grants_calls() == [] and not runner.subcommand_calls("restart")
    assert out["_regional"]["ran"][0]["outcome"] == "unknown_member"
    assert (tmp_path / "log" / "_regional.jsonl").is_file()


def test_unreadable_grants_refuse(tmp_path, capsys):
    fake = FakeRegional([{"id": 4, "member": "town", "kind": "restart"}])
    code, runner = _poll(tmp_path, fake, cfg=_cfg(tmp_path, token_file=None))
    assert fake.outcomes["4"]["outcome"] == "grants_unavailable" and "token_file" in fake.outcomes["4"]["message"]
    assert not runner.subcommand_calls("restart")


def test_an_unknown_kind_or_bad_tag_is_answered_not_run(tmp_path, capsys):
    fake = FakeRegional([{"id": 1, "member": "town", "kind": "retire"},
                         {"id": 2, "member": "town", "kind": "upgrade", "tag": "../../etc"},
                         {"id": "x", "member": "town", "kind": "restart"}])
    code, runner = _poll(tmp_path, fake)
    assert fake.outcomes["1"]["outcome"] == "unsupported" and fake.outcomes["2"]["outcome"] == "invalid_request"
    assert fake.grants_calls() == [] and runner.subcommand_calls("up") == []


# ---------------------------------------------------------------------------
# recovery_link
# ---------------------------------------------------------------------------

def _is_recovery(args):
    return is_compose("exec")(args) and "app.cli.recovery_link" in args


def test_recovery_link_execs_in_the_running_backend_and_reports_only_the_masked_line(tmp_path, capsys):
    runner = good_runner().on(_is_recovery, 0,
                              "loading settings for r.person@example.org\nsent to r***@example.org\n",
                              "debug: https://town.example/auth/link?token=abcdef123456")
    fake = FakeRegional([{"id": 11, "member": "town", "kind": "recovery_link"}])
    code, _ = _poll(tmp_path, fake, runner=runner)
    out, captured = _out(capsys)
    assert code == exitcodes.OK
    (call,) = [c for c in runner.calls if is_compose("exec")(c)]
    assert call[call.index("-p") + 1] == "pinpoint-town"
    i = call.index("exec")
    assert call[i:] == ["exec", "-T", "backend", "python", "-m", "app.cli.recovery_link"]
    assert fake.steps["11"] == [{"step": "recovery_link", "status": "ok", "detail": "sent to r***@example.org"}]
    assert fake.outcomes["11"] == {"status": "succeeded", "outcome": "succeeded", "message": "sent to r***@example.org"}
    log = (tmp_path / "log" / "town.jsonl").read_text()
    for text in (log, captured.out, captured.err, json.dumps(fake.steps)):
        assert "r.person@" not in text and "abcdef123456" not in text and "auth/link" not in text


def test_an_unmasked_result_line_is_withheld(tmp_path, capsys):
    runner = good_runner().on(_is_recovery, 0, "sent to r.person@example.org\n")
    fake = FakeRegional([{"id": 12, "member": "town", "kind": "recovery_link"}])
    _poll(tmp_path, fake, runner=runner)
    assert "r.person" not in json.dumps(fake.steps) + json.dumps(fake.outcomes)
    assert "withheld" in fake.outcomes["12"]["message"]


@pytest.mark.parametrize("rc,status,outcome", [(3, "refused", "no_recovery_contact"), (1, "failed", "error")])
def test_recovery_link_failures_are_short(tmp_path, capsys, rc, status, outcome):
    runner = good_runner().on(_is_recovery, rc, "sent to r.person@example.org\n",
                              "Traceback ... r.person@example.org")
    fake = FakeRegional([{"id": 13, "member": "town", "kind": "recovery_link"}])
    _poll(tmp_path, fake, runner=runner)
    assert fake.outcomes["13"]["status"] == status and fake.outcomes["13"]["outcome"] == outcome
    assert "r.person" not in json.dumps(fake.steps) + json.dumps(fake.outcomes)
    if rc == 1:
        assert fake.outcomes["13"]["message"] == "recovery_link exited 1; check the backend"


# ---------------------------------------------------------------------------
# one thing at a time; heartbeats; an unreachable console
# ---------------------------------------------------------------------------

def test_an_instance_busy_with_its_own_run_leaves_the_operation_unclaimed(tmp_path, capsys):
    raw = _cfg(tmp_path)
    fake = FakeRegional([{"id": 14, "member": "town", "kind": "restart"}])
    lock = InstanceLock(tmp_path / "pinpoint-town", "town").acquire()
    try:
        code, runner = _poll(tmp_path, fake, cfg=raw)
    finally:
        lock.release()
    out, _ = _out(capsys)
    assert out["_regional"]["ran"] == [{"operation": "14", "member": "town", "outcome": "instance_busy"}]
    assert fake.ops["14"]["status"] == "approved" and not any(p.endswith("/claim") for _, p in fake.console_calls())
    assert not runner.subcommand_calls("restart")
    # Next pass, the instance is free.
    _poll(tmp_path, fake, cfg=raw)
    assert fake.outcomes["14"]["outcome"] == "succeeded"


def test_heartbeats_keep_a_long_operation_alive(tmp_path, capsys):
    def slow(args, env):
        time.sleep(0.6)
        return 0, "", ""

    runner = good_runner()
    runner.rules.insert(0, (is_compose("restart"), slow))
    fake = FakeRegional([{"id": 15, "member": "town", "kind": "restart"}])
    fake.lease = 0.25
    code, _ = _poll(tmp_path, fake, runner=runner, heartbeat=0.05)
    assert code == exitcodes.OK
    assert fake.heartbeats["15"] >= 4 and fake.outcomes["15"]["outcome"] == "succeeded"


def test_an_unreachable_console_does_not_stop_the_instances_own_requests(tmp_path, capsys):
    fake = FakeRegional()
    fake.down = True
    fake.member.requests = {"2": {"id": 2, "action": "restart", "requested_by": "a", "approvals": ["a"],
                                  "policy": "single", "status": "approved"}}
    code, runner = _poll(tmp_path, fake)
    out, _ = _out(capsys)
    assert fake.member.outcomes["2"]["outcome"] == "succeeded"           # the per-instance channel ran first
    assert "ConnectError" in out["_regional"]["request_error"] and code == exitcodes.ERROR
    assert REGIONAL_TOKEN not in json.dumps(out)


def test_without_a_regional_block_nothing_regional_happens(tmp_path, capsys):
    fake = FakeRegional([{"id": 1, "member": "town", "kind": "restart"}])
    _poll(tmp_path, fake, cfg=_cfg(tmp_path, regional=False))
    out, _ = _out(capsys)
    assert "_regional" not in out and fake.console_calls() == []


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------

def test_doctor_checks_the_regional_console_and_token(tmp_path, monkeypatch):
    raw = _cfg(tmp_path)
    p = tmp_path / "instances.yml"
    p.write_text(yaml.safe_dump(raw))
    monkeypatch.setattr(onboarding, "DROPIN_PATH", tmp_path / "absent.conf")
    monkeypatch.setattr(onboarding, "SERVICE_USER", onboarding._owner_mode(tmp_path / "regional.token")[0])
    probed = []

    def probe(url):
        probed.append(url)
        return 200

    by = {c.name: c for c in onboarding.doctor(p, probe=probe, which=lambda b: None, systemctl=lambda a: "active\n")}
    assert by["regional: console"].ok and by["regional: console token"].ok
    assert f"{CONSOLE_URL}/api/health/quick" in probed

    (tmp_path / "regional.token").chmod(0o640 | 0o004)
    by = {c.name: c for c in onboarding.doctor(p, probe=lambda u: (_ for _ in ()).throw(httpx.ConnectError("x")),
                                               which=lambda b: None, systemctl=lambda a: "active\n")}
    assert not by["regional: console token"].ok and not by["regional: console"].ok
    assert "unreachable" in by["regional: console"].detail
