"""Members on another system (docs/design/regional-console.md, "Members on
other systems"): regional_members.system.

Covers validation of the system block, the members API storing and returning
it (no address, key or link token for such a member), the front door's config,
every Pinpoint-only action refusing it, and the console on the schema before
the column exists. All names are fictional.
"""
import json
import types

import pytest

pytest.importorskip("sqlalchemy.orm")
pytest.importorskip("aiosqlite")
pytest.importorskip("fastapi.routing")
httpx = pytest.importorskip("httpx")
models = pytest.importorskip("app.models")
regional_api = pytest.importorskip("app.api.regional")
R = pytest.importorskip("app.services.regional")

from fastapi import FastAPI  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import MetaData, Table, select, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.core.auth import get_current_admin  # noqa: E402
from app.db.session import get_db  # noqa: E402

TABLES = ("RegionalMember", "RegionalAgreement", "RegionalSettings", "RegionalHubToken", "AuditLog", "User",
          "RegionalOperation", "RegionalOperationStep")
ADMIN = types.SimpleNamespace(id=1, username="alice", email="alice@region.example", role="admin")
PORTAL = "https://seeclickfix.com/web_portal/AbC123xyz"
SYSTEM = {"provider": "seeclickfix", "portal_url": PORTAL + "/", "organizations": [" Lakemoor Township "]}
KEY = "k" * 43


class Harness:
    def __init__(self, factory):
        self.factory = factory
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

    async def audit(self):
        return [(a.event_type, a.details) for a in await self.rows(models.AuditLog)]


@pytest.fixture
def role(monkeypatch):
    from app.core import config

    real = config.get_settings

    def fake():
        s = real()
        try:
            return s.model_copy(update={"regional_role": "host"})
        except AttributeError:
            s.regional_role = "host"
            return s

    monkeypatch.setattr(config, "get_settings", fake)


async def _engine(path, *, without=()):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with engine.begin() as conn:
        if without:
            meta = MetaData()
            Table("regional_members", meta,
                  *[c._copy() for c in models.RegionalMember.__table__.columns if c.name not in without])
            await conn.run_sync(meta.create_all)
        for name in TABLES:
            if not (without and name == "RegionalMember"):
                await conn.run_sync(getattr(models, name).__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        s.add(models.User(id=1, username="alice", email="alice@region.example", role="admin", is_active=True))
        await s.commit()
    return engine, factory


@pytest.fixture
async def h(tmp_path, role):
    engine, factory = await _engine(tmp_path / "db.sqlite")
    yield Harness(factory)
    await engine.dispose()


async def add(c, **fields):
    r = await c.post("/api/regional/members", json=fields)
    assert r.status_code == 201, r.text
    return r.json()


async def hub_config(c):
    t = (await c.post("/api/regional/hub-tokens", json={"label": "fd"})).json()
    r = await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {t['token']}"})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def test_system_validation():
    ok = R.validate_system(SYSTEM)
    assert ok == {"provider": "seeclickfix", "portal_url": PORTAL, "organizations": ["Lakemoor Township"]}
    assert R.validate_system(None) is None
    assert R.default_public_url(ok) == PORTAL + "/issues/map"
    bad = [
        "seeclickfix",
        {"provider": "other", "portal_url": PORTAL, "organizations": ["A"]},
        {"portal_url": PORTAL, "organizations": ["A"]},
        {**SYSTEM, "portal_url": "http://seeclickfix.com/web_portal/AbC123xyz"},
        {**SYSTEM, "portal_url": "https://seeclickfix.com.evil.example/web_portal/AbC123xyz"},
        {**SYSTEM, "portal_url": "https://seeclickfix.com/web_portal/abc"},
        {**SYSTEM, "portal_url": "https://seeclickfix.com/web_portal/" + "a" * 65},
        {**SYSTEM, "portal_url": PORTAL + "/issues/map"},
        {**SYSTEM, "portal_url": "https://seeclickfix.com/web_portal/AbC1 23xyz"},
        {**SYSTEM, "organizations": []},
        {**SYSTEM, "organizations": "Lakemoor"},
        {**SYSTEM, "organizations": ["  "]},
        {**SYSTEM, "organizations": ["x" * 201]},
        {**SYSTEM, "organizations": [f"Org {i}" for i in range(11)]},
        {**SYSTEM, "organizations": [7]},
        {**SYSTEM, "surprise": 1},
    ]
    for raw in bad:
        with pytest.raises((ValueError, ValidationError)):
            R.MemberIn.model_validate({"system": raw})
    assert R.MemberIn.model_validate({"system": {**SYSTEM, "organizations": [f"O{i}" for i in range(10)]}})


# ---------------------------------------------------------------------------
# Members API
# ---------------------------------------------------------------------------

async def test_create_stores_system_and_drops_pinpoint_fields(h):
    async with h.client() as c:
        m = await add(c, slug="lakemoor", display_name="Lakemoor Township", municipality="Lakemoor",
                      base_url="http://ignored:8000", is_host_agency=True, system=SYSTEM)
        assert m["system"] == R.validate_system(SYSTEM)
        assert m["base_url"] is None and m["is_host_agency"] is False and m["has_api_key"] is False
        assert m["public_url"] == PORTAL + "/issues/map"
        # Its own public page wins over the default.
        n = await add(c, slug="norwood", display_name="Norwood", public_url="https://norwood.example/requests",
                      system=SYSTEM)
        assert n["public_url"] == "https://norwood.example/requests"
        p = await add(c, slug="alder", display_name="Alder", base_url="http://alder-api:8000")
        assert p["system"] is None
        listed = {x["slug"]: x for x in (await c.get("/api/regional/members")).json()}
        assert listed["lakemoor"]["system"]["provider"] == "seeclickfix" and listed["alder"]["system"] is None
        assert (await c.post("/api/regional/members", json={
            "slug": "bad", "display_name": "Bad", "system": {**SYSTEM, "provider": "other"}})).status_code == 422
        # A non-member never keeps one.
        nm = await add(c, slug="birch", kind="non_member", display_name="Birch", system=SYSTEM)
        assert nm["system"] is None
    created = [d for e, d in await h.audit() if e == "regional_member_created"]
    assert created[0]["system"] == "seeclickfix" and "system" not in created[2]


async def test_switching_clears_key_and_link_token_and_back(h):
    async with h.client() as c:
        m = await add(c, slug="alder", display_name="Alder", base_url="http://alder-api:8000",
                      public_url="https://alder.example")
        await c.put(f"/api/regional/members/{m['id']}/api-key", json={"api_key": KEY})
        assert (await c.post(f"/api/regional/members/{m['id']}/link-token")).status_code == 201
        r = await c.put(f"/api/regional/members/{m['id']}", json={"system": SYSTEM})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["system"]["provider"] == "seeclickfix"
        assert out["has_api_key"] is False and out["has_link_token"] is False and out["base_url"] is None
        assert out["public_url"] == PORTAL + "/issues/map"
        # Left out on update keeps it.
        out = (await c.put(f"/api/regional/members/{m['id']}", json={"phone": "555-0101"})).json()
        assert out["system"]["provider"] == "seeclickfix" and out["phone"] == "555-0101"
        # Base URL sent for it is ignored.
        out = (await c.put(f"/api/regional/members/{m['id']}", json={"base_url": "http://x:8000"})).json()
        assert out["base_url"] is None
        # Null switches back to Pinpoint; the other system's page goes with it.
        out = (await c.put(f"/api/regional/members/{m['id']}", json={"system": None,
                                                                     "base_url": "http://alder-api:8000"})).json()
        assert out["system"] is None and out["public_url"] is None and out["base_url"] == "http://alder-api:8000"
    row = (await h.rows(models.RegionalMember))[0]
    assert row.api_key_encrypted is None
    updates = [d for e, d in await h.audit() if e == "regional_member_updated"]
    assert "system" in updates[0]["changed"] and updates[0]["system"] == "seeclickfix"
    assert updates[0]["key_cleared"] is True and updates[0]["link_cleared"] is True
    assert updates[-1]["system"] is None
    assert KEY not in json.dumps([d for _, d in await h.audit()], default=str)


async def test_pinpoint_only_actions_refuse_an_external_member(h):
    async with h.client() as c:
        m = await add(c, slug="lakemoor", display_name="Lakemoor", system=SYSTEM)
        r = await c.post(f"/api/regional/members/{m['id']}/link-token")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "external_system"
        r = await c.put(f"/api/regional/members/{m['id']}/api-key", json={"api_key": KEY})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "external_system"
        r = await c.post(f"/api/regional/members/{m['id']}/check")
        assert r.status_code == 200 and r.json()["state"] == "external"
        assert r.json()["provider"] == "seeclickfix" and r.json()["reachable"] is None
        r = await c.post("/api/regional/operations", json={"member_id": m["id"], "kind": "restart"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "external_system"
        for frontdoor in ({"portal_member": "lakemoor"}, {}):
            body = {"frontdoor": frontdoor}
            if not frontdoor:
                body["road_owners"] = {"LOCAL": {"member": "lakemoor"}}
            r = await c.put("/api/regional/settings", json=body)
            assert r.status_code == 422 and r.json()["detail"]["members"] == ["lakemoor"]
    assert not await h.rows(models.RegionalOperation)
    assert not any(e.startswith("regional_member_link_token") for e, _ in await h.audit())


async def test_no_switch_with_an_open_operation_and_no_approval_after(h):
    async with h.client() as c:
        m = await add(c, slug="alder", display_name="Alder", base_url="http://alder-api:8000")
        async with h.factory() as s:
            s.add(models.RegionalOperation(member_id=m["id"], kind="restart", status="pending_approval",
                                           requested_by="bob"))
            await s.commit()
        r = await c.put(f"/api/regional/members/{m['id']}", json={"system": SYSTEM})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "operation_open"
        assert (await c.get("/api/regional/members")).json()[0]["system"] is None
        # Moved by other means: the pending operation is not approved.
        async with h.factory() as s:
            t = models.RegionalMember.__table__
            await s.execute(update(t).where(t.c.id == m["id"]).values(system=R.validate_system(SYSTEM)))
            await s.commit()
        op = (await h.rows(models.RegionalOperation))[0]
        r = await c.post(f"/api/regional/operations/{op.id}/approve")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "external_system"


# ---------------------------------------------------------------------------
# Front door config
# ---------------------------------------------------------------------------

async def test_hub_config_for_an_external_member(h):
    async with h.client() as c:
        region = await add(c, slug="region", display_name="Lakemoor Region", is_host_agency=True,
                           base_url="http://region-api:8000", public_url="https://region.example")
        await c.put(f"/api/regional/members/{region['id']}/api-key", json={"api_key": KEY})
        await add(c, slug="lakemoor", display_name="Lakemoor Township", municipality="Lakemoor",
                  color="#22c55e", phone="555-0100", aliases=["Lakemoor Twp"], road_categories=["POTHOLE"],
                  system=SYSTEM)
        await c.put("/api/regional/settings", json={"frontdoor": {"enabled": True, "portal_member": "region"},
                                                    "road_owners": {"COUNTY": {"member": "region"}}})
        body = await hub_config(c)
    assert body["skipped"] == []
    members = body["config"]["members"]
    assert members["lakemoor"] == {
        "display_name": "Lakemoor Township", "municipality": "Lakemoor", "public_url": PORTAL + "/issues/map",
        "color": "#22c55e", "phone": "555-0100", "road_categories": ["POTHOLE"], "is_county": False,
        "aliases": ["Lakemoor Twp"], "seal_url": None, "provider": "seeclickfix",
        "seeclickfix": {"portal_url": PORTAL, "organizations": ["Lakemoor Township"]},
    }
    # Pinpoint members are as before: no provider, so an older front door reads them unchanged.
    assert "provider" not in members["region"] and members["region"]["base_url"] == "http://region-api:8000"
    assert set(body["api_keys"]) == {members["region"]["api_key_env"]}
    assert body["config"]["frontdoor"]["member"] == "region"


def test_build_hub_config_never_names_an_external_member_as_portal_or_owner():
    member = types.SimpleNamespace(kind="member", slug="lakemoor", display_name="Lakemoor", municipality=None,
                                   public_url=None, color="#6366f1", phone=None, road_categories=[], aliases=[],
                                   seal_url=None, is_host_agency=True, sort_order=0, base_url="http://x:8000",
                                   api_key_encrypted="enc", system=R.validate_system(SYSTEM))
    settings = R.RegionalSettingsModel.model_validate({"frontdoor": {"portal_member": "lakemoor"},
                                                       "road_owners": {"LOCAL": {"member": "lakemoor"}}})
    body = R.build_hub_config(settings, [member], lambda _: KEY)
    cfg = body["config"]
    assert cfg["frontdoor"]["member"] is None and cfg["road_owners"] == {}
    entry = cfg["members"]["lakemoor"]
    assert entry["is_county"] is False and entry["public_url"] == PORTAL + "/issues/map"
    for absent in ("base_url", "api_key_env", "link_token_hash"):
        assert absent not in entry
    assert body["api_keys"] == {} and body["skipped"] == []


# ---------------------------------------------------------------------------
# Before the migration
# ---------------------------------------------------------------------------

async def test_console_runs_before_the_system_column(tmp_path, role):
    engine, factory = await _engine(tmp_path / "old.sqlite", without=("system",))
    h = Harness(factory)
    async with h.client() as c:
        m = await add(c, slug="alder", display_name="Alder", base_url="http://alder-api:8000")
        assert m["system"] is None
        assert (await c.get("/api/regional/members")).json()[0]["system"] is None
        assert (await c.put(f"/api/regional/members/{m['id']}", json={"phone": "1"})).status_code == 200
        assert (await c.put(f"/api/regional/members/{m['id']}", json={"system": None})).status_code == 200
        r = await c.put(f"/api/regional/members/{m['id']}", json={"system": SYSTEM})
        assert r.status_code == 503
        r = await c.post("/api/regional/members", json={"slug": "lakemoor", "display_name": "L", "system": SYSTEM})
        assert r.status_code == 503
        assert [x["slug"] for x in (await c.get("/api/regional/members")).json()] == ["alder"]
        assert "alder" in (await hub_config(c))["skipped"]
    await engine.dispose()


async def test_previous_build_reads_the_new_schema(h):
    """The ORM never names the column, so a SELECT/INSERT/UPDATE of the
    mapped class works whether or not the column exists."""
    async with h.client() as c:
        await add(c, slug="lakemoor", display_name="Lakemoor", system=SYSTEM)
    async with h.factory() as s:
        row = (await s.execute(select(models.RegionalMember))).scalar_one()
        row.phone = "555-0100"
        s.add(models.RegionalMember(slug="alder", kind="member", display_name="Alder", color="#6366f1",
                                    aliases=[], road_categories=[], sort_order=0))
        await s.commit()
    assert "system" not in str(select(models.RegionalMember))
