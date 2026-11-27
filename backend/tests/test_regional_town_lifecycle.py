"""Regional town lifecycle on the console (docs/design/regional-operations.md,
"Part 2: town lifecycle").

Covers the state table, the new-town address setting, POST /towns (a new row
or a converted non-participating one) and cancelling it, suspend / resume /
decommission (the typed name), the refusal of upgrade and the like on a town
that is not active, the operator's /provisioned report (key stored encrypted,
never answered, logged or audited) and outcomes moving the state, and the
front door showing a town that is not up as a non-member. All names are
fictional.
"""
import json
import logging
import types
from datetime import timedelta

import pytest

pytest.importorskip("sqlalchemy.orm")
pytest.importorskip("aiosqlite")
pytest.importorskip("fastapi.routing")
httpx = pytest.importorskip("httpx")
models = pytest.importorskip("app.models")
regional_api = pytest.importorskip("app.api.regional")
operator_api = pytest.importorskip("app.api.regional_operator")
U = pytest.importorskip("app.services.upgrades")

from fastapi import FastAPI  # noqa: E402
from sqlalchemy import MetaData, Table, select, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.core.auth import get_current_admin  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.services import email_layout  # noqa: E402
from app.services import regional_hosting as RH  # noqa: E402

TABLES = ("User", "AuditLog", "SystemSecret", "SystemSettings", "UpdaterToken", "UpdaterSettings",
          "RegionalMember", "RegionalSettings", "RegionalHubToken", "RegionalOperation", "RegionalOperationStep")
ALICE = types.SimpleNamespace(id=1, username="alice", email="alice@region.example", role="admin")
BOB = types.SimpleNamespace(id=2, username="bob", email="bob@region.example", role="admin")
KEY = "pp311_" + "k" * 40
TEMPLATE = "{slug}.towns.example.org"


class Harness:
    def __init__(self, factory):
        self.factory = factory
        self.admin = ALICE
        self.emails = []
        app = FastAPI()
        app.include_router(regional_api.router, prefix="/api/regional")
        app.include_router(operator_api.router, prefix="/api/internal/regional")

        async def _db():
            async with factory() as s:
                yield s

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_current_admin] = lambda: self.admin
        self.app = app
        self.responses = []

    def client(self):
        h = self

        async def keep(response):
            await response.aread()
            h.responses.append(response.text)

        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://127.0.0.1:8000",
                                 event_hooks={"response": [keep]})

    async def token(self):
        plaintext, prefix, digest = U.generate_token()
        async with self.factory() as s:
            s.add(models.UpdaterToken(token_prefix=prefix, token_hash=digest, created_by="alice"))
            await s.commit()
        return {"Authorization": f"Bearer {plaintext}"}

    async def member(self, member_id):
        async with self.factory() as s:
            row = await s.get(models.RegionalMember, member_id)
            if row is None:
                return None
            await RH.attach(s, [row])
            return row

    async def audit_text(self):
        async with self.factory() as s:
            rows = (await s.execute(select(models.AuditLog))).scalars().all()
        return json.dumps([(a.event_type, a.details, a.failure_reason) for a in rows], default=str)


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


async def _engine(path, metadata=None, tables=TABLES):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with engine.begin() as conn:
        if metadata is not None:
            await conn.run_sync(metadata.create_all)
        for name in tables:
            await conn.run_sync(getattr(models, name).__table__.create)
    return engine


async def _seed(factory):
    async with factory() as s:
        for who in (ALICE, BOB):
            s.add(models.User(id=who.id, username=who.username, email=who.email, role="admin", is_active=True))
        s.add(models.RegionalMember(id=1, slug="alder", kind="member", display_name="Alder Township",
                                    municipality="Alder", base_url="http://alder-api:8000",
                                    public_url="https://alder.example", aliases=[], road_categories=[],
                                    color="#6366f1", sort_order=0))
        s.add(models.RegionalMember(id=2, slug="birchfield", kind="non_member", display_name="Birchfield Borough",
                                    municipality="Birchfield", phone="555-0100", website="https://birchfield.example",
                                    email="clerk@birchfield.example", aliases=[], road_categories=[],
                                    color="#6366f1", sort_order=0))
        await s.commit()


@pytest.fixture
async def h(tmp_path, role, monkeypatch):
    from app.db import schema_features

    schema_features.reset()
    engine = await _engine(tmp_path / "db.sqlite")
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await _seed(factory)
    harness = Harness(factory)

    async def fake_email(compose, *, to=None, what="message"):
        async with factory() as db:
            message = await compose(db, "Lakemoor Region", email_layout)
        if message is not None:
            harness.emails.append(message[0])
        return True

    monkeypatch.setattr(U, "email_admins", fake_email)
    monkeypatch.setattr("app.db.session.SessionLocal", factory)
    yield harness
    await engine.dispose()
    schema_features.reset()


async def set_template(c, template=TEMPLATE):
    r = await c.put("/api/regional/settings", json={"town_hostname_template": template})
    assert r.status_code == 200, r.text
    return r


async def approve(c, h, op_id):
    h.admin = BOB
    r = await c.post(f"/api/regional/operations/{op_id}/approve")
    h.admin = ALICE
    assert r.status_code == 200, r.text
    return r.json()


async def run_op(c, h, tok, op_id, status="succeeded", outcome=None, **extra):
    await approve(c, h, op_id)
    assert (await c.post(f"/api/internal/regional/operations/{op_id}/claim", headers=tok)).status_code == 200
    r = await c.post(f"/api/internal/regional/operations/{op_id}/outcome", headers=tok,
                     json={"status": status, "outcome": outcome or status, **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def new_town(c, **body):
    r = await c.post("/api/regional/towns", json={"display_name": "Lakemoor Village", "slug": "lakemoor",
                                                  "municipality": "Lakemoor", "color": "#22c55e",
                                                  "phone": "555-0111", "admin_email": "Admin@Lakemoor.example",
                                                  **body})
    assert r.status_code == 201, r.text
    return r.json()


async def provisioned_town(c, h, tok):
    """Set up a new town all the way to active; its member id."""
    town = await new_town(c)
    op_id = town["operation"]["id"]
    await approve(c, h, op_id)
    assert (await c.post(f"/api/internal/regional/operations/{op_id}/claim", headers=tok)).status_code == 200
    r = await c.post(f"/api/internal/regional/operations/{op_id}/provisioned", headers=tok, json={
        "base_url": "http://town-lakemoor-backend:8000", "public_url": "https://lakemoor.towns.example.org",
        "api_key": KEY})
    assert r.status_code == 200, r.text
    r = await c.post(f"/api/internal/regional/operations/{op_id}/outcome", headers=tok,
                     json={"status": "succeeded", "outcome": "succeeded"})
    assert r.status_code == 200 and r.json()["hosting_state"] == "active"
    return town["member"]["id"]


async def hub(c):
    r = await c.post("/api/regional/hub-tokens", json={})
    tok = r.json()["token"]
    r = await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    return r.json()


# ---------------------------------------------------------------------------
# States and the setting
# ---------------------------------------------------------------------------

def test_state_table():
    assert RH.AFTER == {"provision": ("active", "failed"), "suspend": ("suspended", "active"),
                        "resume": ("active", "suspended"), "decommission": ("decommissioned", "suspended")}
    assert RH.NEEDS == {"suspend": "active", "resume": "suspended", "decommission": "suspended"}
    assert set(RH.STATES) == {"pending", "provisioning", "active", "suspended", "decommissioned", "failed"}
    for good in ("{slug}.example.org", "{slug}-311.towns.example.org", " {SLUG}.Example.org "):
        assert RH.validate_template(good) == good.strip().lower()
    for bad in ("example.org", "https://{slug}.example.org", "{slug}.example.org/path", "{slug}.example.org:8443",
                "{slug}", "{slug}.{x}.org", "{slug}." + "a" * 200 + ".org"):
        with pytest.raises(ValueError):
            RH.validate_template(bad)
    assert RH.validate_template("") is None
    assert RH.hostname_for(TEMPLATE, "lakemoor") == "lakemoor.towns.example.org"


async def test_the_new_town_address_setting(h):
    async with h.client() as c:
        assert (await c.get("/api/regional/settings")).json()["town_hostname_template"] is None
        for bad in ("lakemoor.example.org", "https://{slug}.example.org", "{slug}.example.org/x"):
            assert (await c.put("/api/regional/settings", json={"town_hostname_template": bad})).status_code == 422
        await set_template(c)
        assert (await c.get("/api/regional/settings")).json()["town_hostname_template"] == TEMPLATE


# ---------------------------------------------------------------------------
# POST /towns and cancelling it
# ---------------------------------------------------------------------------

async def test_a_new_town_needs_the_address_setting_and_a_free_id(h):
    async with h.client() as c:
        r = await c.post("/api/regional/towns", json={"display_name": "Lakemoor Village", "slug": "lakemoor"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "no_hostname_template"
        await set_template(c)
        for slug in ("alder", "birchfield"):
            r = await c.post("/api/regional/towns", json={"display_name": "Twin", "slug": slug})
            assert r.status_code == 409 and r.json()["detail"]["error"] == "slug_taken"
        for slug in ("Lakemoor", "lake_moor", "-lakemoor"):
            assert (await c.post("/api/regional/towns", json={"display_name": "X", "slug": slug})).status_code == 422
        assert (await c.post("/api/regional/towns", json={"slug": "lakemoor"})).status_code == 422
        assert (await c.post("/api/regional/towns", json={"display_name": "X", "slug": "x", "extra": 1})
                ).status_code == 422


async def test_a_new_town_is_requested_and_cancelling_deletes_it(h):
    async with h.client() as c:
        await set_template(c)
        town = await new_town(c, reason="joining this spring")
        member, op = town["member"], town["operation"]
        assert member["kind"] == "member" and member["slug"] == "lakemoor" and member["has_api_key"] is False
        assert member["hosting"]["state"] == "pending"
        assert member["hosting"]["hostname"] == "lakemoor.towns.example.org" and member["hosting"]["since"]
        assert op["kind"] == "provision" and op["status"] == "pending_approval" and op["member"] == "lakemoor"
        assert op["payload"] == {"display_name": "Lakemoor Village", "slug": "lakemoor", "municipality": "Lakemoor",
                                 "color": "#22c55e", "phone": "555-0111", "admin_email": "admin@lakemoor.example",
                                 "from_member_id": None, "hostname": "lakemoor.towns.example.org"}
        assert any("Set up Lakemoor Village" in e for e in h.emails)
        # The same ID again, or a second operation on it, is refused.
        r = await c.post("/api/regional/towns", json={"display_name": "Again", "slug": "lakemoor"})
        assert r.status_code == 409
        r = await c.post("/api/regional/operations", json={"member_id": member["id"], "kind": "restart"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "not_active"
        r = await c.post(f"/api/regional/operations/{op['id']}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert await h.member(member["id"]) is None
        ids = [m["slug"] for m in (await c.get("/api/regional/members")).json()]
        assert "lakemoor" not in ids
        # The ID is free again.
        await new_town(c)
    assert "regional_operation_cancelled" in await h.audit_text()


async def test_converting_a_non_member_keeps_its_contacts_and_cancel_reverts(h):
    async with h.client() as c:
        await set_template(c)
        r = await c.post("/api/regional/towns", json={"from_member_id": 1})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "not_convertible"
        town = (await c.post("/api/regional/towns", json={"from_member_id": 2, "color": "#0ea5e9"})).json()
        member, op = town["member"], town["operation"]
        assert member["id"] == 2 and member["kind"] == "non_member" and member["hosting"]["state"] == "pending"
        assert member["phone"] == "555-0100" and member["email"] == "clerk@birchfield.example"
        assert member["website"] == "https://birchfield.example" and member["color"] == "#0ea5e9"
        assert op["payload"]["from_member_id"] == 2 and op["payload"]["slug"] == "birchfield"
        assert op["payload"]["hostname"] == "birchfield.towns.example.org"
        # Approved but not claimed: still cancellable, and the row goes back.
        await approve(c, h, op["id"])
        assert (await c.post(f"/api/regional/operations/{op['id']}/cancel")).status_code == 200
        row = await h.member(2)
        assert row is not None and row.kind == "non_member" and vars(row)["hosting"] is None
        assert row.phone == "555-0100"


# ---------------------------------------------------------------------------
# The operator sets it up
# ---------------------------------------------------------------------------

async def test_provision_stores_the_key_encrypted_and_never_answers_it(h, caplog):
    from app.core.encryption import decrypt

    caplog.set_level(logging.DEBUG)
    tok = await h.token()
    async with h.client() as c:
        await set_template(c)
        town = await new_town(c)
        op_id, member_id = town["operation"]["id"], town["member"]["id"]
        await approve(c, h, op_id)
        offered = (await c.get("/api/internal/regional/operations", headers=tok)).json()
        assert offered[0]["kind"] == "provision" and offered[0]["member"] == "lakemoor"
        assert offered[0]["payload"]["hostname"] == "lakemoor.towns.example.org"
        assert (await c.post(f"/api/internal/regional/operations/{op_id}/claim", headers=tok)).status_code == 200
        assert (await h.member(member_id)).hosting["state"] == "provisioning"
        # Success before the town is reported up is refused.
        r = await c.post(f"/api/internal/regional/operations/{op_id}/outcome", headers=tok,
                         json={"status": "succeeded", "outcome": "succeeded"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "not_provisioned"
        # A bad report names the field, never the value.
        short = "pp311_short"
        for body in ({"base_url": "ftp://x", "public_url": "https://lakemoor.towns.example.org", "api_key": KEY},
                     {"base_url": "http://town-lakemoor-backend:8000", "public_url": "https://x", "api_key": short},
                     {"base_url": "http://town-lakemoor-backend:8000", "public_url": "https://x", "api_key": 7}):
            r = await c.post(f"/api/internal/regional/operations/{op_id}/provisioned", headers=tok, json=body)
            assert r.status_code == 422 and short not in r.text and KEY not in r.text
        assert (await c.post(f"/api/internal/regional/operations/{op_id}/provisioned", json={
            "base_url": "http://a:1", "public_url": "https://a", "api_key": KEY})).status_code == 401
        r = await c.post(f"/api/internal/regional/operations/{op_id}/provisioned", headers=tok, json={
            "base_url": "http://town-lakemoor-backend:8000/", "public_url": "https://lakemoor.towns.example.org",
            "api_key": KEY})
        assert r.status_code == 200 and r.json() == {"ok": True}
        row = await h.member(member_id)
        assert row.kind == "member" and row.base_url == "http://town-lakemoor-backend:8000"
        assert row.api_key_encrypted != KEY and decrypt(row.api_key_encrypted) == KEY
        assert row.hosting["hostname"] == "lakemoor.towns.example.org" and row.hosting["state"] == "provisioning"
        r = await c.post(f"/api/internal/regional/operations/{op_id}/outcome", headers=tok,
                         json={"status": "succeeded", "outcome": "succeeded", "message": "Up"})
        assert r.status_code == 200 and r.json()["hosting_state"] == "active"
        listed = {m["slug"]: m for m in (await c.get("/api/regional/members")).json()}
        assert listed["lakemoor"]["hosting"]["state"] == "active" and listed["lakemoor"]["has_api_key"] is True
        await c.get("/api/regional/operations")
        # /provisioned on anything but a running provision is refused.
        r = await c.post(f"/api/internal/regional/operations/{op_id}/provisioned", headers=tok, json={
            "base_url": "http://a:1", "public_url": "https://a", "api_key": KEY})
        assert r.status_code == 409
        # Now on the front door as a member, with the key it presents.
        body = await hub(c)
        assert "lakemoor" in body["config"]["members"] and KEY in body["api_keys"].values()
    # The key appears nowhere but the front door's own config.
    console = [t for t in h.responses if "api_keys" not in t]
    assert not any(KEY in t for t in console)
    assert KEY not in caplog.text and KEY not in await h.audit_text()
    assert "regional_town_provisioned" in await h.audit_text()


async def test_a_failed_setup_can_be_retried_and_a_cancelled_retry_stays_failed(h):
    tok = await h.token()
    async with h.client() as c:
        await set_template(c)
        town = await new_town(c)
        op_id, member_id = town["operation"]["id"], town["member"]["id"]
        out = await run_op(c, h, tok, op_id, status="failed", outcome="start_failed")
        assert out["hosting_state"] == "failed"
        row = await h.member(member_id)
        assert row.hosting["state"] == "failed" and row.api_key_encrypted is None and row.kind == "member"
        # Suspend etc. need a running town.
        r = await c.post("/api/regional/operations", json={"member_id": member_id, "kind": "suspend"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "wrong_state"
        r = await c.post("/api/regional/operations", json={"member_id": member_id, "kind": "provision"})
        assert r.status_code == 201 and r.json()["payload"]["hostname"] == "lakemoor.towns.example.org"
        assert (await h.member(member_id)).hosting["state"] == "pending"
        assert (await c.post(f"/api/regional/operations/{r.json()['id']}/cancel")).status_code == 200
        assert (await h.member(member_id)).hosting["state"] == "failed"
        # Retry again, and this time the operator loses track of it.
        r = await c.post("/api/regional/operations", json={"member_id": member_id, "kind": "provision"})
        retry = r.json()["id"]
        await approve(c, h, retry)
        assert (await c.post(f"/api/internal/regional/operations/{retry}/claim", headers=tok)).status_code == 200
        async with h.factory() as s:
            await s.execute(update(models.RegionalOperation).where(models.RegionalOperation.id == retry).values(
                lease_expires_at=U.now_utc() - timedelta(minutes=1)))
            await s.commit()
        ops = (await c.get("/api/regional/operations")).json()
        assert ops[0]["outcome"] == "lost_track"
        assert (await h.member(member_id)).hosting["state"] == "failed"
        # Provision is a retry only: on a member never set up here, it is refused.
        r = await c.post("/api/regional/operations", json={"member_id": 1, "kind": "provision"})
        assert r.status_code == 409


async def test_a_failed_conversion_goes_back_to_a_non_member(h):
    tok = await h.token()
    async with h.client() as c:
        await set_template(c)
        op_id = (await c.post("/api/regional/towns", json={"from_member_id": 2})).json()["operation"]["id"]
        await approve(c, h, op_id)
        await c.post(f"/api/internal/regional/operations/{op_id}/claim", headers=tok)
        await c.post(f"/api/internal/regional/operations/{op_id}/provisioned", headers=tok, json={
            "base_url": "http://town-birchfield-backend:8000", "public_url": "https://birchfield.towns.example.org",
            "api_key": KEY})
        assert (await h.member(2)).kind == "member"
        r = await c.post(f"/api/internal/regional/operations/{op_id}/outcome", headers=tok,
                         json={"status": "failed", "outcome": "verify_failed"})
        assert r.json()["hosting_state"] == "failed"
    row = await h.member(2)
    assert row.kind == "non_member" and row.api_key_encrypted is None and row.base_url is None
    assert row.phone == "555-0100"


# ---------------------------------------------------------------------------
# Suspend, resume, decommission
# ---------------------------------------------------------------------------

async def test_suspend_resume_and_decommission(h):
    tok = await h.token()
    async with h.client() as c:
        await set_template(c)
        mid = await provisioned_town(c, h, tok)
        # Upgrades work on an active town as before.
        r = await c.post("/api/regional/operations", json={"member_id": mid, "kind": "restart"})
        assert r.status_code == 201
        await c.post(f"/api/regional/operations/{r.json()['id']}/cancel")
        for kind in ("resume", "decommission"):
            r = await c.post("/api/regional/operations", json={"member_id": mid, "kind": kind, "confirm": "x"})
            assert r.status_code == 409 and r.json()["detail"]["error"] == "wrong_state", kind
        # Suspend that fails leaves it active.
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "suspend"})).json()
        assert (await run_op(c, h, tok, op["id"], status="failed", outcome="stop_failed"))["hosting_state"] == "active"
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "suspend"})).json()
        assert op["payload"] is None
        assert (await run_op(c, h, tok, op["id"]))["hosting_state"] == "suspended"
        # Not active: no upgrade, rollback, restart or recovery link.
        for kind, extra in (("upgrade", {"tag": "v1.9.1"}), ("rollback", {}), ("restart", {}),
                            ("recovery_link", {})):
            r = await c.post("/api/regional/operations", json={"member_id": mid, "kind": kind, **extra})
            assert r.status_code == 409 and r.json()["detail"]["error"] == "not_active", kind
        # The front door shows it as a non-member, with the note.
        body = await hub(c)
        assert "lakemoor" not in body["config"]["members"] and KEY not in body["api_keys"].values()
        entry = body["config"]["non_members"]["Lakemoor"]
        assert entry["note"] == "Temporarily unavailable." and entry["phone"] == "555-0111"
        # Resume that fails stays suspended; one that works is active.
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "resume"})).json()
        assert (await run_op(c, h, tok, op["id"], status="refused", outcome="x"))["hosting_state"] == "suspended"
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "resume"})).json()
        assert (await run_op(c, h, tok, op["id"]))["hosting_state"] == "active"
        assert "lakemoor" in (await hub(c))["config"]["members"]
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "suspend"})).json()
        await run_op(c, h, tok, op["id"])
        # The member form cannot pull a hosted town out from under the lifecycle.
        r = await c.put(f"/api/regional/members/{mid}", json={"kind": "non_member"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "hosted"
        assert (await c.delete(f"/api/regional/members/{mid}")).status_code == 409
        assert (await c.put(f"/api/regional/members/{mid}", json={"phone": "555-0112"})).status_code == 200
        # Decommission needs the name typed.
        for typed in (None, "", "Lakemoor", "lakemoor"):
            r = await c.post("/api/regional/operations", json={"member_id": mid, "kind": "decommission",
                                                               "confirm": typed})
            assert r.status_code == 422 and r.json()["detail"]["error"] == "confirm_mismatch", typed
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "decommission",
                                                             "confirm": " lakemoor  village "})).json()
        assert any("Decommission Lakemoor Village" in e for e in h.emails)
        # A failure keeps it suspended (and keeps an archive if one was made).
        out = await run_op(c, h, tok, op["id"], status="failed", outcome="remove_failed",
                           archive={"ref": "lakemoor-20261127T0101Z.ppa", "kept_until": "2027-02-25"})
        assert out["hosting_state"] == "suspended"
        op = (await c.post("/api/regional/operations", json={"member_id": mid, "kind": "decommission",
                                                             "confirm": "Lakemoor Village"})).json()
        await approve(c, h, op["id"])
        await c.post(f"/api/internal/regional/operations/{op['id']}/claim", headers=tok)
        r = await c.post(f"/api/internal/regional/operations/{op['id']}/outcome", headers=tok, json={
            "status": "succeeded", "outcome": "succeeded",
            "archive": {"ref": "../../etc/passwd", "kept_until": "2027-02-25"}})
        assert r.status_code == 422
        r = await c.post(f"/api/internal/regional/operations/{op['id']}/outcome", headers=tok, json={
            "status": "succeeded", "outcome": "succeeded",
            "archive": {"ref": "lakemoor-20261127T0202Z.ppa", "kept_until": "2027-02-25"}})
        assert r.status_code == 200 and r.json()["hosting_state"] == "decommissioned"
        row = await h.member(mid)
        assert row.kind == "non_member" and row.api_key_encrypted is None and row.base_url is None
        assert row.public_url is None and row.phone == "555-0112"
        assert row.hosting["state"] == "decommissioned" and row.hosting["hostname"] == "lakemoor.towns.example.org"
        assert row.hosting["archive"] == {"ref": "lakemoor-20261127T0202Z.ppa", "kept_until": "2027-02-25"}
        listed = {m["slug"]: m for m in (await c.get("/api/regional/members")).json()}
        assert listed["lakemoor"]["hosting"]["archive"]["ref"] == "lakemoor-20261127T0202Z.ppa"
        # On the front door: a non-member with its contacts, no note added.
        entry = (await hub(c))["config"]["non_members"]["Lakemoor"]
        assert entry["note"] is None and entry["phone"] == "555-0112"
        # A retired town can be set up again from its row.
        again = await c.post("/api/regional/towns", json={"from_member_id": mid})
        assert again.status_code == 201
        assert (await c.post(f"/api/regional/operations/{again.json()['operation']['id']}/cancel")).status_code == 200
        assert (await h.member(mid)).hosting["state"] == "decommissioned"
    assert "lakemoor-20261127T0202Z.ppa" in await h.audit_text()


async def test_the_front_door_shows_a_town_not_yet_up_as_a_non_member(h):
    async with h.client() as c:
        await set_template(c)
        await new_town(c)
        body = await hub(c)
    cfg = body["config"]
    assert "lakemoor" not in cfg["members"] and "lakemoor" not in body["skipped"]
    assert cfg["non_members"]["Lakemoor"] == {
        "display_name": "Lakemoor Village", "phone": "555-0111", "website": None, "email": None, "note": None,
        "tool_name": None, "tool_url": None}
    # A member not hosted here is untouched.
    assert "alder" in body["skipped"] or "alder" in cfg["members"]


# ---------------------------------------------------------------------------
# On the schema before the migration
# ---------------------------------------------------------------------------

async def test_everything_else_runs_before_the_migration(tmp_path, role, monkeypatch):
    from app.db import schema_features

    schema_features.reset()
    meta = MetaData()
    for model, gone in ((models.RegionalMember, ("hosting",)), (models.RegionalOperation, ("payload",))):
        Table(model.__tablename__, meta, *[c._copy() for c in model.__table__.columns if c.name not in gone])
    engine = await _engine(tmp_path / "old.sqlite", meta,
                           tuple(t for t in TABLES if t not in ("RegionalMember", "RegionalOperation")))
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await _seed(factory)
    h = Harness(factory)
    monkeypatch.setattr(U, "email_admins", lambda *a, **k: _true())
    try:
        async with h.client() as c:
            await set_template(c)
            assert (await c.post("/api/regional/towns", json={"display_name": "X", "slug": "x"})).status_code == 503
            r = await c.post("/api/regional/operations", json={"member_id": 1, "kind": "suspend"})
            assert r.status_code == 503
            members = (await c.get("/api/regional/members")).json()
            assert all(m["hosting"] is None for m in members)
            r = await c.post("/api/regional/operations", json={"member_id": 1, "kind": "restart"})
            assert r.status_code == 201 and r.json()["payload"] is None
            assert (await c.get("/api/regional/operations")).status_code == 200
            assert "alder" in (await hub(c))["skipped"]
    finally:
        await engine.dispose()
        schema_features.reset()


async def _true():
    return True
