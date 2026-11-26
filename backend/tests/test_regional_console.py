"""The regional console's API (REGIONAL_ROLE=host): /api/regional/*.

Covers the role gate, members, keys, agreements and their PDFs, settings, the
front door's tokens and config, and the member check. The front door's config
is validated with the front door's own schema (hub/app/config.py), so the two
cannot drift apart unnoticed. All names are fictional.
"""
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy.orm")
pytest.importorskip("aiosqlite")
pytest.importorskip("fastapi.routing")
httpx = pytest.importorskip("httpx")
models = pytest.importorskip("app.models")
regional_api = pytest.importorskip("app.api.regional")
R = pytest.importorskip("app.services.regional")

from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.core.auth import get_current_admin  # noqa: E402
from app.db.session import get_db  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TABLES = ("RegionalMember", "RegionalAgreement", "RegionalSettings", "RegionalHubToken", "AuditLog", "User")
ADMIN = types.SimpleNamespace(id=1, username="alice", email="alice@region.example", role="admin")
PDF = b"%PDF-1.7\n" + b"0" * 200


class Harness:
    def __init__(self, factory, role):
        self.factory = factory
        self.role = role
        app = FastAPI()
        app.include_router(regional_api.router, prefix="/api/regional")

        async def _db():
            async with factory() as s:
                yield s

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_current_admin] = lambda: ADMIN
        self.app = app

    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://console:8000")

    async def rows(self, model):
        async with self.factory() as s:
            return (await s.execute(select(model))).scalars().all()


@pytest.fixture
def role(monkeypatch):
    state = {"role": "host"}
    from app.core import config

    real = config.get_settings

    def fake():
        s = real()
        try:
            return s.model_copy(update={"regional_role": state["role"]})
        except AttributeError:
            s.regional_role = state["role"]
            return s

    monkeypatch.setattr(config, "get_settings", fake)
    return state


@pytest.fixture
async def h(tmp_path, role):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    async with engine.begin() as conn:
        for name in TABLES:
            await conn.run_sync(getattr(models, name).__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        s.add(models.User(id=1, username="alice", email="alice@region.example", role="admin", is_active=True))
        await s.commit()
    yield Harness(factory, role)
    await engine.dispose()


async def add(c, **fields):
    r = await c.post("/api/regional/members", json=fields)
    assert r.status_code == 201, r.text
    return r.json()


AREA = {"name": "Lakemoor Region", "short_name": "Lakemoor", "bbox": [-75.0, 40.0, -74.0, 41.0],
        "center": [40.5, -74.5], "zoom": 11, "languages": ["en", "es"]}


async def test_every_route_is_404_unless_host(h, role):
    role["role"] = "standalone"
    async with h.client() as c:
        for method, path in (("get", "/members"), ("get", "/settings"), ("get", "/hub-config"),
                             ("post", "/hub-tokens")):
            r = await getattr(c, method)("/api/regional" + path)
            assert r.status_code == 404, path
    role["role"] = "member"
    async with h.client() as c:
        assert (await c.get("/api/regional/members")).status_code == 404


async def test_members_crud_and_rules(h):
    async with h.client() as c:
        alder = await add(c, slug="alder", kind="member", display_name="Alder Township", municipality="Alder",
                          base_url="http://alder-api:8000/", public_url="https://alder.example", color="#22c55e")
        assert alder["base_url"] == "http://alder-api:8000" and alder["has_api_key"] is False
        assert (await c.post("/api/regional/members", json={"slug": "alder", "display_name": "x"})).status_code == 409
        assert (await c.post("/api/regional/members", json={"slug": "Bad Slug", "display_name": "x"})).status_code == 422
        assert (await c.post("/api/regional/members", json={"slug": "x", "display_name": "x",
                                                             "color": "green"})).status_code == 422
        host = await add(c, slug="region", display_name="Lakemoor Region", is_host_agency=True,
                         base_url="http://region-api:8000", public_url="https://region.example")
        r = await c.put(f"/api/regional/members/{alder['id']}", json={"is_host_agency": True})
        assert r.status_code == 409  # one host agency
        # A non-member keeps contacts only.
        birch = await add(c, slug="birch", kind="non_member", display_name="Birchfield Borough",
                          municipality="Birchfield", base_url="http://ignored:8000", phone="555-0100")
        assert birch["base_url"] is None and birch["phone"] == "555-0100"
        r = await c.put(f"/api/regional/members/{alder['id']}", json={"phone": "555-0101"})
        assert r.json()["phone"] == "555-0101" and r.json()["display_name"] == "Alder Township"
        assert len((await c.get("/api/regional/members")).json()) == 3
        assert (await c.delete(f"/api/regional/members/{host['id']}")).status_code == 204
        assert len((await c.get("/api/regional/members")).json()) == 2
    events = [a.event_type for a in await h.rows(models.AuditLog)]
    assert events.count("regional_member_created") == 3 and "regional_member_deleted" in events


async def test_null_clears_optional_fields_and_omitted_ones_stay(h):
    async with h.client() as c:
        birch = await add(c, slug="birch", kind="non_member", display_name="Birchfield Borough",
                          phone="555-0100", note="Call first", website="https://birch.example")
        cedar = await add(c, slug="cedar", kind="agency", display_name="Cedar Water", note="Mains only")
        r = await c.put(f"/api/regional/members/{birch['id']}", json={"note": None, "website": None})
        assert r.status_code == 200
        assert r.json()["note"] is None and r.json()["website"] is None and r.json()["phone"] == "555-0100"
        r = await c.put(f"/api/regional/members/{cedar['id']}", json={"note": None})
        assert r.json()["note"] is None and r.json()["display_name"] == "Cedar Water"
        # Required fields are never cleared by null.
        r = await c.put(f"/api/regional/members/{cedar['id']}", json={"display_name": None})
        assert r.json()["display_name"] == "Cedar Water"


async def test_member_key_is_write_only_and_encrypted(h):
    secret = "k" * 43
    async with h.client() as c:
        alder = await add(c, slug="alder", display_name="Alder", base_url="http://alder-api:8000",
                          public_url="https://alder.example")
        r = await c.put(f"/api/regional/members/{alder['id']}/api-key", json={"api_key": secret})
        assert r.status_code == 200 and r.json()["has_api_key"] is True
        assert secret not in r.text
        listed = await c.get("/api/regional/members")
        assert secret not in listed.text
        stored = (await h.rows(models.RegionalMember))[0].api_key_encrypted
        assert stored and secret not in stored
        r = await c.delete(f"/api/regional/members/{alder['id']}/api-key")
        assert r.json()["has_api_key"] is False
        non = await add(c, slug="birch", kind="non_member", display_name="Birch")
        assert (await c.put(f"/api/regional/members/{non['id']}/api-key",
                            json={"api_key": secret})).status_code == 422
    audit = json.dumps([a.details for a in await h.rows(models.AuditLog)], default=str)
    assert secret not in audit


async def test_agreements_and_private_pdf(h):
    async with h.client() as c:
        alder = await add(c, slug="alder", display_name="Alder")
        r = await c.post("/api/regional/agreements", json={"member_id": alder["id"], "title": "Data sharing",
                                                            "status": "active", "renews_on": "2027-06-30T00:00:00Z"})
        assert r.status_code == 201
        ag = r.json()
        assert ag["member_name"] == "Alder" and ag["has_document"] is False
        assert (await c.post("/api/regional/agreements", json={"member_id": 999, "title": "x"})).status_code == 404
        bad = await c.post(f"/api/regional/agreements/{ag['id']}/document",
                           files={"file": ("a.pdf", b"not a pdf", "application/pdf")})
        assert bad.status_code == 415
        big = await c.post(f"/api/regional/agreements/{ag['id']}/document",
                           files={"file": ("a.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024), "application/pdf")})
        assert big.status_code == 413
        up = await c.post(f"/api/regional/agreements/{ag['id']}/document",
                          files={"file": ("../signed.pdf", PDF, "application/pdf")})
        assert up.status_code == 200 and up.json()["has_document"] is True
        assert "/" not in up.json()["document_name"]
        dl = await c.get(f"/api/regional/agreements/{ag['id']}/document")
        assert dl.status_code == 200 and dl.content == PDF
        assert dl.headers["content-type"] == "application/pdf" and "attachment" in dl.headers["content-disposition"]
        r = await c.put(f"/api/regional/agreements/{ag['id']}", json={"status": "expired"})
        assert r.json()["status"] == "expired" and r.json()["has_document"] is True
        r = await c.delete(f"/api/regional/agreements/{ag['id']}/document")
        assert r.json()["has_document"] is False
        # Deleting the member removes its agreements' rows with it (FK cascade
        # in Postgres); the API never lists an agreement without a member.
        assert len((await c.get("/api/regional/agreements", params={"member_id": alder["id"]})).json()) == 1


async def test_settings_validate(h):
    async with h.client() as c:
        r = await c.get("/api/regional/settings")
        assert r.status_code == 200 and r.json()["frontdoor"]["enabled"] is False
        body = {"area": AREA, "frontdoor": {"enabled": True, "map_provider": "esri"}}
        r = await c.put("/api/regional/settings", json=body)
        assert r.status_code == 200 and r.json()["area"]["name"] == "Lakemoor Region"
        assert (await c.get("/api/regional/settings")).json()["frontdoor"]["enabled"] is True
        bad = dict(body, area={**AREA, "center": [10.0, 10.0]})
        assert (await c.put("/api/regional/settings", json=bad)).status_code == 422
        bad = dict(body, road_owners={"STATE": {"member": "a", "agency": "b"}})
        assert (await c.put("/api/regional/settings", json=bad)).status_code == 422
        assert (await c.put("/api/regional/settings", json={"surprise": 1})).status_code == 422
    audit = [a for a in await h.rows(models.AuditLog) if a.event_type == "regional_settings_updated"]
    assert audit and audit[0].details.get("frontdoor_enabled") is True


async def _token(c):
    r = await c.post("/api/regional/hub-tokens", json={"label": "front door"})
    assert r.status_code == 201
    return r.json()


async def test_hub_token_fence(h):
    async with h.client() as c:
        t = await _token(c)
        assert (await c.get("/api/regional/hub-config")).status_code == 401
        assert (await c.get("/api/regional/hub-config",
                            headers={"Authorization": "Bearer " + "x" * 43})).status_code == 401
        ok = {"Authorization": f"Bearer {t['token']}"}
        assert (await c.get("/api/regional/hub-config", headers=ok)).status_code == 200
        # Through a reverse proxy it does not exist.
        r = await c.get("/api/regional/hub-config", headers={**ok, "X-Forwarded-For": "203.0.113.9"})
        assert r.status_code == 404
        listed = (await c.get("/api/regional/hub-tokens")).json()
        assert listed[0]["last_used_at"] and "token" not in listed[0]
        await c.post(f"/api/regional/hub-tokens/{t['id']}/revoke")
        assert (await c.get("/api/regional/hub-config", headers=ok)).status_code == 401


def _hub_config_module():
    path = ROOT / "hub" / "app" / "config.py"
    if not path.exists():
        pytest.skip("hub/ not in this checkout")
    spec = importlib.util.spec_from_file_location("hub_config_for_test", path)
    mod = importlib.util.module_from_spec(spec)
    # Registered first: its postponed annotations resolve through sys.modules.
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)
    return mod


async def test_hub_config_matches_the_front_doors_schema(h):
    secret = "s" * 43
    async with h.client() as c:
        region = await add(c, slug="region", display_name="Lakemoor Region", is_host_agency=True,
                           base_url="http://region-api:8000", public_url="https://region.example",
                           road_categories=["POTHOLE"])
        alder = await add(c, slug="alder", display_name="Alder Township", municipality="Alder",
                          base_url="http://alder-api:8000", public_url="https://alder.example", color="#22c55e",
                          aliases=["Alder Twp"])
        await add(c, slug="cedar", display_name="Cedar City", municipality="Cedar",
                  base_url="http://cedar-api:8000", public_url="https://cedar.example")  # no key yet
        await add(c, slug="birch", kind="non_member", display_name="Birchfield Borough", municipality="Birchfield",
                  phone="555-0100", website="https://birchfield.example")
        await add(c, slug="state-dot", kind="agency", display_name="State Roads", phone="555-0199")
        for m in (region, alder):
            await c.put(f"/api/regional/members/{m['id']}/api-key", json={"api_key": secret})
        await c.put("/api/regional/settings", json={
            "area": AREA, "frontdoor": {"enabled": True, "portal_member": "region", "map_provider": "esri"},
            "road_owners": {"COUNTY": {"member": "region"}, "STATE": {"agency": "state-dot"},
                            "GONE": {"member": "cedar"}},
            "category_aliases": {"ROAD": "POTHOLE"}})
        t = await _token(c)
        r = await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {t['token']}"})
    body = r.json()
    assert body["enabled"] is True and body["skipped"] == ["cedar"]
    cfg = body["config"]
    assert set(cfg["members"]) == {"region", "alder"}
    assert cfg["members"]["region"]["is_county"] is True
    assert set(body["api_keys"]) == {cfg["members"][m]["api_key_env"] for m in cfg["members"]}
    assert set(body["api_keys"].values()) == {secret}
    assert "GONE" not in cfg["road_owners"]  # owner without a usable member is dropped
    assert cfg["non_members"]["Birchfield"]["phone"] == "555-0100"
    # The front door's own schema accepts it once its local parts are added.
    hub = _hub_config_module()
    local = {"geodata": {"municipalities_path": "munis.geojson"}}
    members = {k: {kk: vv for kk, vv in v.items() if kk != "seal_url" or "seal_url" in hub.Member.model_fields}
               for k, v in cfg["members"].items()}
    hub.HubConfig.model_validate({**cfg, "members": members, **local})
    # Same content, same revision; a change, a new one.
    async with h.client() as c:
        again = (await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {t['token']}"})).json()
        assert again["revision"] == body["revision"]
        await c.put(f"/api/regional/members/{alder['id']}", json={"phone": "555-0102"})
        changed = (await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {t['token']}"})).json()
        assert changed["revision"] != body["revision"]


async def test_check_member():
    def handler(request):
        if request.url.path == "/api/health/quick":
            return httpx.Response(200, json={"status": "ok", "version": "1.9.0"})
        key = request.headers.get("x-api-key")
        if key == "good-shared":
            return httpx.Response(200, json={"sharing": True, "requests": []})
        if key == "good-private":
            return httpx.Response(403, json={"detail": {"error": "not_shared"}})
        return httpx.Response(401, json={"detail": {"error": "invalid_key"}})

    t = httpx.MockTransport(handler)
    r = await R.check_member("http://alder-api:8000", "good-shared", transport=t)
    assert r["reachable"] and r["version"] == "1.9.0" and r["key"] == "ok" and r["sharing"] is True
    r = await R.check_member("http://alder-api:8000", "good-private", transport=t)
    assert r["key"] == "ok" and r["sharing"] is False
    r = await R.check_member("http://alder-api:8000", "wrong", transport=t)
    assert r["key"] == "invalid" and r["sharing"] is None
    r = await R.check_member("http://alder-api:8000", None, transport=t)
    assert r["key"] == "missing" and r["reachable"]

    def down(request):
        raise httpx.ConnectError("refused")

    r = await R.check_member("http://alder-api:8000", "good-shared", transport=httpx.MockTransport(down))
    assert r["reachable"] is False and r["key"] is None
