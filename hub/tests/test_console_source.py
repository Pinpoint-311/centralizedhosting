"""Settings from the regional console: fetch, cache, poll and swap, holding page."""
import asyncio
import copy
import json
import logging
import stat
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_console_app
from conftest import HUB, PNG, submit_body

URL = "http://console.internal:8000"
TOKEN = "hub-token-xyz"


def answer(revision="r1", enabled=True):
    """The example config as the console would send it: no local parts, keys alongside."""
    cfg = json.loads((HUB / "config.example.json").read_text())
    for k in ("geodata", "proxy_trusted_cidrs", "strings"):
        cfg.pop(k, None)
    # The console keys non-members by slug and names the municipality.
    cfg["non_members"] = {"nm-" + str(i): {**v, "municipality": name}
                          for i, (name, v) in enumerate(cfg.get("non_members", {}).items())}
    for m in cfg["members"].values():
        m.pop("seal_path", None)
        m["api_key_env"] = m["api_key_env"].replace("HUB_KEY_", "REGIONAL_KEY_")
    cfg["members"]["alder"]["seal_url"] = "/api/uploads/alder-seal.png"
    keys = {m["api_key_env"]: f"console-key-{mid}" for mid, m in cfg["members"].items()}
    return {"revision": revision, "enabled": enabled, "config": cfg, "api_keys": keys}


class FakeConsole:
    def __init__(self, body):
        self.body = body
        self.down = False
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.url.path, request.headers.get("authorization")))
        if self.down:
            raise httpx.ConnectError("down")
        if request.url.path == "/api/regional/hub-config":
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return httpx.Response(401)
            return httpx.Response(200, json=self.body)
        if request.url.path == "/api/uploads/alder-seal.png":
            return httpx.Response(200, content=PNG)
        return httpx.Response(404)


@pytest.fixture
def local_file(tmp_path):
    """The hub's own file: only geodata."""
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"geodata": {
        "municipalities_path": str(HUB / "example" / "municipalities.geojson"),
        "roads_path": str(HUB / "example" / "roads.geojson")}}))
    return p


@pytest.fixture
def console():
    return FakeConsole(answer())


@pytest.fixture
def make(tmp_path, local_file, console, fake, web_dir):
    def make_app(poll_seconds=0):
        return create_console_app(
            url=URL, token=TOKEN, local_path=str(local_file), cache_path=str(tmp_path / "cache.json"),
            poll_seconds=poll_seconds, console_transport=httpx.MockTransport(console.handler),
            db_path=str(tmp_path / "hub.sqlite3"), transport=httpx.MockTransport(fake.handler),
            geocode_transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
            web_dir=web_dir)
    return make_app


def test_config_and_keys_from_console(make, console, fake, tmp_path):
    app = make()
    hub = app.state.hub
    assert console.calls[0] == ("/api/regional/hub-config", f"Bearer {TOKEN}")
    assert hub.cfg.county.name == answer()["config"]["county"]["name"]
    # Keys from the answer, by each member's api_key_env.
    assert hub.pinpoint.keys["alder"] == "console-key-alder"
    # Non-members re-keyed by municipality; geodata from the local file.
    assert set(hub.cfg.non_members) == set(json.loads((HUB / "config.example.json").read_text())["non_members"])
    assert hub.cfg.geodata.roads_path.endswith("roads.geojson")
    with TestClient(app) as c:
        r = c.post("/api/submit", json=submit_body())
        assert r.status_code == 201
        sent = [q for q in fake.requests if q.url.path == "/api/open311/v2/requests.json"][-1]
        assert b"console-key-alder" in sent.content or "console-key-alder" in str(sent.url)
        # The seal is fetched from the console once and served by the hub.
        r = c.get("/brand/seal/alder")
        assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
        assert c.get("/brand/seal/birchfield").status_code == 404


def test_cache_written_owner_only(make, tmp_path):
    make()
    cache = tmp_path / "cache.json"
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert json.loads(cache.read_text())["revision"] == "r1"


def test_keys_never_logged(make, console, caplog):
    caplog.set_level(logging.DEBUG)
    app = make()
    console.body = answer("r2")
    console.body["config"]["members"]["alder"]["color"] = "red"  # invalid
    asyncio.run(app.refresh())
    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "console-key-" not in text and TOKEN not in text


def test_revision_change_swaps_state(make, console):
    app = make()
    app.retire_after = 0
    first = app.current
    with TestClient(app) as c:
        assert c.portal.call(app.refresh) is False  # same revision: nothing to do
        assert app.current is first
        console.body = answer("r2")
        console.body["config"]["county"]["name"] = "Renamed Area"
        assert c.portal.call(app.refresh) is True
        assert app.current is not first
        assert app.state.hub.cfg.county.name == "Renamed Area"
        assert app.state.hub.limiter is first.hub.limiter
        assert c.get("/api/config").json()["county"]["name"] == "Renamed Area"


def test_invalid_answer_keeps_old_state(make, console, tmp_path):
    app = make()
    first = app.current
    console.body = answer("r2")
    del console.body["config"]["members"]
    assert asyncio.run(app.refresh()) is False
    console.body = {"revision": "r3"}
    assert asyncio.run(app.refresh()) is False
    console.down = True
    assert asyncio.run(app.refresh()) is False
    assert app.current is first
    assert json.loads((tmp_path / "cache.json").read_text())["revision"] == "r1"


def test_console_down_at_start_uses_cache(make, console, tmp_path):
    make()  # writes the cache
    console.down = True
    app = make()
    assert app.current.snapshot.revision == "r1" and app.current.snapshot.from_cache
    assert app.state.hub.pinpoint.keys["alder"] == "console-key-alder"
    # Back up at the same revision: applied once, to pick up what the cache lacked.
    console.down = False
    assert asyncio.run(app.refresh()) is True
    assert app.state.hub.seal_images.get("alder")


def test_no_cache_and_console_down_fails(make, console, caplog):
    console.down = True
    with pytest.raises(SystemExit):
        make()
    assert any("no config" in r.getMessage() for r in caplog.records)


def test_invalid_cache_and_console_down_fails(make, console, tmp_path):
    (tmp_path / "cache.json").write_text(json.dumps({"revision": "x", "enabled": True, "config": {}}))
    console.down = True
    with pytest.raises(SystemExit):
        make()


def test_disabled_holds_pages_and_api(make, console):
    console.body = answer(enabled=False)
    app = make()
    with TestClient(app) as c:
        r = c.get("/")
        assert r.status_code == 503
        assert "Online reporting is not available yet." in r.text
        assert answer()["config"]["county"]["name"] in r.text
        assert r.headers["content-security-policy"].startswith("default-src 'self'")
        r = c.get("/privacy")
        assert r.status_code == 503 and "<h1>" in r.text
        r = c.get("/api/config")
        assert r.status_code == 503 and r.json()["error"] == "unavailable"
        assert c.post("/api/submit", json=submit_body()).status_code == 503
        assert c.get("/health").status_code == 200
        # Enabled at the next revision: back to normal.
        console.body = answer("r2", enabled=True)
        assert c.portal.call(app.refresh) is True
        assert c.get("/").status_code == 200
        assert c.get("/api/config").status_code == 200


def test_console_never_sets_local_files(make, console, tmp_path):
    body = copy.deepcopy(answer())
    body["config"]["members"]["alder"]["seal_path"] = "/etc/passwd"
    body["config"]["frontdoor"] = {**body["config"].get("frontdoor", {}), "logo_path": "/etc/passwd"}
    console.body = body
    hub = make().state.hub
    assert hub.cfg.members["alder"].seal_path is None
    assert hub.cfg.frontdoor.logo_path is None


def test_background_poll_applies_new_revision(make, console):
    app = make(poll_seconds=0.02)
    first = app.current
    with TestClient(app):
        console.body = answer("r2")
        for _ in range(200):
            if app.current is not first:
                break
            time.sleep(0.01)
        assert app.current.snapshot.revision == "r2"
