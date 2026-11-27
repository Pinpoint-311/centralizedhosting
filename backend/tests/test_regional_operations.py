"""Regional hosting operations (docs/design/regional-operations.md).

Covers the console's queue (REGIONAL_ROLE=host): role gates, request /
approve (never by the requester) / cancel, one open operation per member,
the operator channel (updater token, proxy fence, one claim wins, steps,
outcome, lease expiry). The member's side (REGIONAL_ROLE=member): "host may
operate" and the recovery contact on the partnership, the grants the
operator asks for, and the lockout-recovery command. Then account end dates
(users.expires_at) at sign-in, on a request, in the user API and in the
daily task, and every piece on the schema before the migration. All names
are fictional.
"""
import asyncio
import json
import logging
import types
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("sqlalchemy.orm")
pytest.importorskip("aiosqlite")
pytest.importorskip("fastapi.routing")
httpx = pytest.importorskip("httpx")
models = pytest.importorskip("app.models")
regional_api = pytest.importorskip("app.api.regional")
operator_api = pytest.importorskip("app.api.regional_operator")
member_api = pytest.importorskip("app.api.regional_member")
updater_api = pytest.importorskip("app.api.updater_internal")
users_api = pytest.importorskip("app.api.users")
auth_api = pytest.importorskip("app.api.auth")
U = pytest.importorskip("app.services.upgrades")

from fastapi import FastAPI, HTTPException  # noqa: E402
from sqlalchemy import MetaData, Table, select, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.core.auth import create_session_token, get_current_admin, get_current_user  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.services import account_expiry, email_layout  # noqa: E402

TABLES = ("User", "Department", "AuditLog", "SystemSecret", "SystemSettings", "UpdaterToken", "UpdaterSettings",
          "RegionalMember", "RegionalPartnership", "RegionalOperation", "RegionalOperationStep")
# user_departments is a plain Table, created with Department/User below.
ALICE = types.SimpleNamespace(id=1, username="alice", email="alice@region.example", role="admin")
BOB = types.SimpleNamespace(id=2, username="bob", email="bob@region.example", role="admin")
NOW = datetime.now(timezone.utc)


class Harness:
    def __init__(self, factory, role):
        self.factory, self.role = factory, role
        self.admin = ALICE
        self.emails = []
        app = FastAPI()
        app.include_router(regional_api.router, prefix="/api/regional")
        app.include_router(member_api.router, prefix="/api/regional")
        app.include_router(operator_api.router, prefix="/api/internal/regional")
        app.include_router(updater_api.router, prefix="/api/internal/updater")
        app.include_router(users_api.router, prefix="/api/users")
        app.include_router(auth_api.router, prefix="/api/auth")

        async def _db():
            async with factory() as s:
                yield s

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_current_admin] = lambda: self.admin
        self.app = app

    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://127.0.0.1:8000")

    async def token(self):
        plaintext, prefix, digest = U.generate_token()
        async with self.factory() as s:
            s.add(models.UpdaterToken(token_prefix=prefix, token_hash=digest, created_by="alice"))
            await s.commit()
        return {"Authorization": f"Bearer {plaintext}"}

    async def rows(self, model, *where):
        async with self.factory() as s:
            return (await s.execute(select(model).where(*where))).scalars().all()

    async def events(self):
        return [a.event_type for a in await self.rows(models.AuditLog)]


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


async def _build(path, tables=TABLES, metadata=None):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with engine.begin() as conn:
        if metadata is not None:
            await conn.run_sync(metadata.create_all)
        for name in tables:
            await conn.run_sync(getattr(models, name).__table__.create)
        if "Department" in tables:
            await conn.run_sync(models.user_departments.create)
    return engine


@pytest.fixture
async def h(tmp_path, role, monkeypatch):
    engine = await _build(tmp_path / "db.sqlite")
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        for who in (ALICE, BOB):
            s.add(models.User(id=who.id, username=who.username, email=who.email, role="admin", is_active=True))
        s.add(models.User(id=3, username="clerk", email="clerk@region.example", role="staff", is_active=True))
        s.add(models.RegionalMember(id=1, slug="alder", kind="member", display_name="Alder Township",
                                    aliases=[], road_categories=[], color="#6366f1", sort_order=0))
        s.add(models.RegionalMember(id=2, slug="birch", kind="member", display_name="Birchfield Borough",
                                    aliases=[], road_categories=[], color="#6366f1", sort_order=0))
        s.add(models.RegionalMember(id=3, slug="state-dot", kind="agency", display_name="State Roads",
                                    aliases=[], road_categories=[], color="#6366f1", sort_order=0))
        await s.commit()
    harness = Harness(factory, role)

    async def fake_email(compose, *, to=None, what="message"):
        """The real composer, the real recipients; nothing leaves."""
        async with factory() as db:
            message = await compose(db, "Lakemoor Region", email_layout)
            if message is None:
                return None
            if to is None:
                from app.services.connector_alerts import admin_emails
                to = await admin_emails(db)
        subject, blocks = message
        for address in to:
            harness.emails.append({"to": address, "subject": subject, "body": json.dumps(blocks, default=str)})
        return bool(to)

    monkeypatch.setattr(U, "email_admins", fake_email)
    monkeypatch.setattr("app.db.session.SessionLocal", factory)
    monkeypatch.setenv("DOMAIN", "alder.example")
    yield harness
    await engine.dispose()


async def file(c, h, admin=ALICE, **body):
    h.admin = admin
    return await c.post("/api/regional/operations", json={"member_id": 1, "kind": "restart", **body})


async def approved(c, h, **body):
    op = (await file(c, h, **body)).json()
    h.admin = BOB
    r = await c.post(f"/api/regional/operations/{op['id']}/approve")
    assert r.status_code == 200, r.text
    return op["id"]


# ---------------------------------------------------------------------------
# Console: role gates and the admin queue
# ---------------------------------------------------------------------------

async def test_routes_answer_only_on_their_role(h, role):
    tok = await h.token()
    async with h.client() as c:
        for r_ in ("standalone", "member"):
            role["role"] = r_
            assert (await c.get("/api/regional/operations")).status_code == 404
            assert (await file(c, h)).status_code == 404
            assert (await c.get("/api/internal/regional/operations", headers=tok)).status_code == 404
        for r_ in ("standalone", "host"):
            role["role"] = r_
            assert (await c.get("/api/internal/updater/grants", headers=tok)).status_code == 404
            assert (await c.get("/api/regional/partnership")).status_code == 404
        role["role"] = "host"
        assert (await c.get("/api/regional/operations")).status_code == 200


async def test_request_approve_and_cancel(h):
    async with h.client() as c:
        r = await file(c, h, kind="upgrade", tag="v1.9.0", reason="monthly window")
        assert r.status_code == 201, r.text
        op = r.json()
        assert op["status"] == "pending_approval" and op["requested_by"] == "alice" and op["member"] == "alder"
        assert op["steps"] == []
        # The requester cannot approve their own operation.
        r = await c.post(f"/api/regional/operations/{op['id']}/approve")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "same_person"
        h.admin = BOB
        r = await c.post(f"/api/regional/operations/{op['id']}/approve")
        assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["approved_by"] == "bob"
        assert (await c.post(f"/api/regional/operations/{op['id']}/approve")).status_code == 409
        r = await c.post(f"/api/regional/operations/{op['id']}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert (await c.post(f"/api/regional/operations/{op['id']}/cancel")).status_code == 409
        assert (await c.post("/api/regional/operations/999/cancel")).status_code == 404
        listed = (await c.get("/api/regional/operations", params={"member_id": 1})).json()
        assert [o["id"] for o in listed] == [op["id"]]
        assert (await c.get("/api/regional/operations", params={"member_id": 2})).json() == []
    events = await h.events()
    for e in ("regional_operation_requested", "regional_operation_approval_refused", "regional_operation_approved",
              "regional_operation_cancelled"):
        assert e in events, e
    # Request and approval emailed to every console admin (staff are not admins).
    assert sorted(m["to"] for m in h.emails) == ["alice@region.example", "alice@region.example",
                                                "bob@region.example", "bob@region.example"]
    assert any("needs a second admin" in m["subject"] for m in h.emails)
    assert any("approved" in m["subject"] and "Upgrade Alder Township to v1.9.0" in m["subject"] for m in h.emails)


async def test_request_validation(h):
    async with h.client() as c:
        assert (await file(c, h, kind="upgrade")).status_code == 422  # no tag
        assert (await file(c, h, kind="upgrade", tag="v1 ;rm")).status_code == 422
        assert (await file(c, h, kind="reboot")).status_code == 422
        assert (await file(c, h, reason="x" * 501)).status_code == 422
        assert (await file(c, h, member_id=3)).status_code == 422  # an agency has no instance
        assert (await file(c, h, member_id=99)).status_code == 404
        r = await file(c, h, kind="rollback", tag="v1.9.0")
        assert r.status_code == 201 and r.json()["tag"] is None


async def test_one_open_operation_per_member(h):
    async with h.client() as c:
        first = (await file(c, h)).json()
        r = await file(c, h, kind="recovery_link")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "operation_open"
        assert (await file(c, h, member_id=2)).status_code == 201  # another member is free
        await c.post(f"/api/regional/operations/{first['id']}/cancel")
        assert (await file(c, h, kind="recovery_link")).status_code == 201
        # The database refuses a second open one even if the check is raced.
        async with h.factory() as s:
            s.add(models.RegionalOperation(member_id=1, kind="restart", status="approved", requested_by="x"))
            with pytest.raises(Exception):
                await s.commit()


# ---------------------------------------------------------------------------
# Operator channel
# ---------------------------------------------------------------------------

async def test_channel_needs_a_token_and_refuses_proxied_requests(h):
    tok = await h.token()
    async with h.client() as c:
        assert (await c.get("/api/internal/regional/operations")).status_code == 401
        assert (await c.get("/api/internal/regional/operations",
                            headers={"Authorization": "Bearer ppu_nottherightone"})).status_code == 401
        for header in ("X-Forwarded-For", "Via", "Forwarded"):
            r = await c.get("/api/internal/regional/operations", headers={**tok, header: ""})
            assert r.status_code == 404, header
        assert (await c.get("/api/internal/regional/operations", headers=tok)).status_code == 200


async def test_only_approved_operations_are_offered_and_one_claim_wins(h):
    tok = await h.token()
    async with h.client() as c:
        await file(c, h, member_id=2)  # pending: not offered
        oid = await approved(c, h, kind="upgrade", tag="v1.9.0", reason="patch")
        offered = (await c.get("/api/internal/regional/operations", headers=tok)).json()
        assert offered == [{"id": oid, "member": "alder", "kind": "upgrade", "tag": "v1.9.0", "reason": "patch",
                            "requested_by": "alice", "approved_by": "bob", "payload": None}]
        url = f"/api/internal/regional/operations/{oid}/claim"
        results = await asyncio.gather(*[c.post(url, headers=tok) for _ in range(5)])
        assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]
        assert (await c.get("/api/internal/regional/operations", headers=tok)).json() == []
        (row,) = await h.rows(models.RegionalOperation, models.RegionalOperation.id == oid)
        assert row.status == "running" and row.claimed_at is not None and row.lease_expires_at is not None
        # Claimed: too late to cancel, and still the member's one open operation.
        assert (await c.post(f"/api/regional/operations/{oid}/cancel")).status_code == 409
        assert (await file(c, h)).status_code == 409
        assert (await c.post("/api/internal/regional/operations/999/claim", headers=tok)).status_code == 404
    assert "regional_operation_claimed" in await h.events()


async def test_steps_heartbeat_and_outcome(h):
    tok = await h.token()
    async with h.client() as c:
        oid = await approved(c, h)
        base = f"/api/internal/regional/operations/{oid}"
        # Nothing before the claim.
        assert (await c.post(f"{base}/steps", json={"step": "grants", "status": "ok"}, headers=tok)).status_code == 409
        assert (await c.post(f"{base}/heartbeat", headers=tok)).status_code == 409
        await c.post(f"{base}/claim", headers=tok)
        r = await c.post(f"{base}/steps", json={"step": "grants", "status": "ok", "detail": "host_operations on"},
                         headers=tok)
        assert r.status_code == 200
        r = await c.post(f"{base}/steps", json={"name": "restart", "status": "info", "detail": "d" * 3000},
                         headers=tok)
        assert r.status_code == 200
        assert (await c.post(f"{base}/steps", json={"step": "x", "status": "skipped"}, headers=tok)).status_code == 422
        assert (await c.post(f"{base}/heartbeat", headers=tok)).status_code == 200
        assert (await c.post(f"{base}/outcome", json={"status": "running", "outcome": "x"},
                             headers=tok)).status_code == 422
        assert (await c.post(f"{base}/outcome", json={"status": "succeeded", "outcome": "Bad Word"},
                             headers=tok)).status_code == 422
        r = await c.post(f"{base}/outcome", json={"status": "succeeded", "outcome": "succeeded",
                                                  "message": "Restarted"}, headers=tok)
        assert r.status_code == 200 and r.json()["status"] == "succeeded"
        assert (await c.post(f"{base}/outcome", json={"status": "failed", "outcome": "x"},
                             headers=tok)).status_code == 409
        (op,) = (await c.get("/api/regional/operations")).json()
        assert op["status"] == "succeeded" and op["outcome"] == "succeeded" and op["message"] == "Restarted"
        assert [s["step"] for s in op["steps"]] == ["grants", "restart"]
        assert len(op["steps"][1]["detail"]) == 1000
        # The member is free again.
        assert (await file(c, h)).status_code == 201
    assert "regional_operation_finished" in await h.events()


async def test_an_unclaimed_operation_can_only_be_refused(h):
    tok = await h.token()
    async with h.client() as c:
        oid = await approved(c, h)
        base = f"/api/internal/regional/operations/{oid}"
        assert (await c.post(f"{base}/outcome", json={"status": "succeeded", "outcome": "succeeded"},
                             headers=tok)).status_code == 409
        r = await c.post(f"{base}/outcome", json={"status": "refused", "outcome": "unknown_member"}, headers=tok)
        assert r.status_code == 200 and r.json()["status"] == "refused"


async def test_a_lost_lease_fails_the_operation_and_late_reports_are_refused(h):
    tok = await h.token()
    async with h.client() as c:
        oid = await approved(c, h)
        base = f"/api/internal/regional/operations/{oid}"
        await c.post(f"{base}/claim", headers=tok)
        async with h.factory() as s:
            await s.execute(update(models.RegionalOperation).values(lease_expires_at=NOW - timedelta(minutes=1)))
            await s.commit()
        (op,) = (await c.get("/api/regional/operations")).json()
        assert op["status"] == "failed" and op["outcome"] == "lost_track"
        assert (await c.post(f"{base}/steps", json={"step": "late", "status": "ok"}, headers=tok)).status_code == 409
        assert (await c.post(f"{base}/heartbeat", headers=tok)).status_code == 409
        assert (await c.post(f"{base}/outcome", json={"status": "succeeded", "outcome": "succeeded"},
                             headers=tok)).status_code == 409
    assert "regional_operation_finished" in await h.events()


async def test_the_lease_is_applied_when_the_operator_reads_too(h):
    tok = await h.token()
    async with h.client() as c:
        oid = await approved(c, h)
        await c.post(f"/api/internal/regional/operations/{oid}/claim", headers=tok)
        async with h.factory() as s:
            await s.execute(update(models.RegionalOperation).values(lease_expires_at=NOW - timedelta(seconds=1)))
            await s.commit()
        await c.get("/api/internal/regional/operations", headers=tok)
    (row,) = await h.rows(models.RegionalOperation)
    assert row.status == "failed" and row.outcome == "lost_track"


# ---------------------------------------------------------------------------
# Member: partnership grants, the updater's grants call
# ---------------------------------------------------------------------------

async def test_partnership_grants_are_audited_and_emailed(h, role):
    role["role"] = "member"
    async with h.client() as c:
        r = await c.get("/api/regional/partnership")
        assert r.json()["host_operations"] is False and r.json()["recovery_email"] is None
        assert (await c.put("/api/regional/partnership", json={"recovery_email": "not an address"})).status_code == 422
        r = await c.put("/api/regional/partnership", json={"host_operations": True,
                                                           "recovery_email": " Help@Alder.example "})
        assert r.status_code == 200, r.text
        assert r.json()["host_operations"] is True and r.json()["recovery_email"] == "help@alder.example"
        got = (await c.get("/api/regional/partnership")).json()
        assert got["host_operations"] is True and got["recovery_email"] == "help@alder.example"
        # Another switch alone leaves them be and emails nobody.
        sent = len(h.emails)
        r = await c.put("/api/regional/partnership", json={"accepts_transfers": True})
        assert r.json()["host_operations"] is True and len(h.emails) == sent
        r = await c.put("/api/regional/partnership", json={"recovery_email": ""})
        assert r.json()["recovery_email"] is None
    audit = await h.rows(models.AuditLog)
    updates = [a.details for a in audit if a.event_type == "regional_partnership_updated"]
    assert updates[0]["host_operations"] is True and updates[0]["recovery_email"] == "h***@alder.example"
    assert "help@alder.example" not in json.dumps([a.details for a in audit], default=str)
    # Every admin of this town, twice (the change and the clearing).
    assert sorted(m["to"] for m in h.emails) == ["alice@region.example", "alice@region.example",
                                                "bob@region.example", "bob@region.example"]
    assert "Host may operate" in h.emails[0]["body"] and "help@alder.example" not in h.emails[0]["body"]


async def test_grants_on_the_members_updater_channel(h, role):
    role["role"] = "member"
    tok = await h.token()
    async with h.client() as c:
        assert (await c.get("/api/internal/updater/grants", headers=tok)).json() == {
            "host_operations": False, "recovery_contact_set": False}
        await c.put("/api/regional/partnership", json={"host_operations": True, "recovery_email": "help@alder.example"})
        r = await c.get("/api/internal/updater/grants", headers=tok)
        assert r.json() == {"host_operations": True, "recovery_contact_set": True}
        assert "alder.example" not in r.text
        assert (await c.get("/api/internal/updater/grants")).status_code == 401
        assert (await c.get("/api/internal/updater/grants", headers={**tok, "X-Real-IP": "1.2.3.4"})).status_code == 404


# ---------------------------------------------------------------------------
# Lockout recovery
# ---------------------------------------------------------------------------

async def _contact(h, address="help@alder.example"):
    async with h.client() as c:
        await c.put("/api/regional/partnership", json={"recovery_email": address})
    h.emails.clear()


def _link_from(email):
    url = next(b["url"] for b in json.loads(email["body"]) if b.get("url"))
    return url, parse_qs(urlparse(url).query)["token"][0]


async def test_recovery_link_is_sent_masked_audited_and_single_use(h, role, caplog):
    from app.cli import recovery_link

    role["role"] = "member"
    await _contact(h)
    caplog.set_level(logging.DEBUG)
    code, line = await recovery_link.run()
    assert (code, line) == (0, "sent to h***@alder.example")
    to_contact = [m for m in h.emails if m["subject"].endswith("your sign-in link")]
    assert len(to_contact) == 1 and to_contact[0]["to"] == "help@alder.example"
    url, token = _link_from(to_contact[0])
    assert url.startswith("https://alder.example/onboarding?token=")
    # Only the contact got the link; every admin (now including the new one) got a notice without it.
    notices = [m for m in h.emails if m is not to_contact[0]]
    assert sorted(m["to"] for m in notices) == ["alice@region.example", "bob@region.example", "help@alder.example"]
    assert all(token not in m["body"] for m in notices)
    assert token not in line and token not in caplog.text
    (user,) = await h.rows(models.User, models.User.email == "help@alder.example")
    assert user.role == "admin" and user.is_active
    audit = await h.rows(models.AuditLog)
    (sent,) = [a for a in audit if a.event_type == "recovery_link_sent"]
    assert sent.details["recipient"] == "h***@alder.example" and sent.details["account_created"] is True
    assert token not in json.dumps([a.details for a in audit], default=str)
    # Four hours, and it works once.
    from app.core.auth import decode_token
    claims = decode_token(token)
    left = datetime.fromtimestamp(claims["exp"], tz=timezone.utc) - datetime.now(timezone.utc)
    assert claims["purpose"] == "onboarding" and timedelta(hours=3, minutes=59) < left <= timedelta(hours=4)
    async with h.client() as c:
        r = await c.post("/api/auth/onboarding/redeem", data={"token": token})
        assert r.status_code == 200 and r.json()["role"] == "admin"
        assert (await c.post("/api/auth/onboarding/redeem", data={"token": token})).status_code == 401


async def test_an_expired_recovery_link_is_refused(h, role):
    from app.api.provisioning import make_onboarding_link

    async with h.factory() as s:
        alice = await s.get(models.User, 1)
    token = parse_qs(urlparse(make_onboarding_link("https://alder.example", alice, -1)).query)["token"][0]
    async with h.client() as c:
        assert (await c.post("/api/auth/onboarding/redeem", data={"token": token})).status_code == 401


async def test_recovery_reuses_and_reopens_an_existing_account(h, role):
    from app.cli import recovery_link

    role["role"] = "member"
    await _contact(h, "clerk@region.example")
    async with h.factory() as s:
        clerk = await s.get(models.User, 3)
        clerk.is_active = False
        await account_expiry.write(s, 3, NOW - timedelta(days=1))
        await s.commit()
    assert (await recovery_link.run())[0] == 0
    (clerk,) = await h.rows(models.User, models.User.id == 3)
    assert clerk.role == "admin" and clerk.is_active
    async with h.factory() as s:
        assert (await account_expiry.read(s, [3])) == {3: None}
    assert len(await h.rows(models.User)) == 3


async def test_recovery_refuses_without_a_contact_or_off_a_member(h, role):
    from app.cli import recovery_link

    role["role"] = "member"
    assert await recovery_link.run() == (3, "no recovery contact")
    role["role"] = "host"
    assert (await recovery_link.run())[0] == 3
    assert h.emails == [] and "recovery_link_sent" not in await h.events()


async def test_recovery_fails_when_the_email_cannot_be_sent(h, role, monkeypatch):
    from app.cli import recovery_link

    role["role"] = "member"
    await _contact(h)

    async def broken(compose, *, to=None, what="message"):
        return False

    monkeypatch.setattr(U, "email_admins", broken)
    code, line = await recovery_link.run()
    assert code == 1 and line == "error: the email to h***@alder.example could not be sent"
    assert "recovery_link_sent" not in await h.events()
    # The account was still made an admin: that and the failed send are on record.
    events = await h.events()
    assert "recovery_account_prepared" in events and "recovery_link_failed" in events


def test_the_command_prints_one_line_and_never_the_link(monkeypatch, capsys):
    from app.cli import recovery_link

    async def ok():
        return 0, "sent to h***@alder.example"

    monkeypatch.setattr(recovery_link, "run", ok)
    assert recovery_link.main() == 0
    assert capsys.readouterr().out == "sent to h***@alder.example\n"

    async def boom():
        raise RuntimeError("https://alder.example/onboarding?token=secret")

    monkeypatch.setattr(recovery_link, "run", boom)
    assert recovery_link.main() == 1
    out = capsys.readouterr().out
    assert out == "error: RuntimeError\n" and "secret" not in out


# ---------------------------------------------------------------------------
# Account end dates
# ---------------------------------------------------------------------------

async def _set_end(h, user_id, when):
    async with h.factory() as s:
        await account_expiry.write(s, user_id, when)
        await s.commit()


async def test_an_expired_account_is_refused_on_a_request_and_at_sign_in(h):
    from app.api.provisioning import make_onboarding_link

    async with h.factory() as s:
        clerk = await s.get(models.User, 3)
        session = create_session_token(clerk)
        assert (await get_current_user(token=session, db=s)).id == 3
    await _set_end(h, 3, NOW + timedelta(days=1))
    async with h.factory() as s:
        assert (await get_current_user(token=session, db=s)).id == 3
    await _set_end(h, 3, NOW - timedelta(minutes=1))
    async with h.factory() as s:
        with pytest.raises(HTTPException) as refused:
            await get_current_user(token=session, db=s)
        assert refused.value.status_code == 403
    token = parse_qs(urlparse(make_onboarding_link("https://x.example", clerk, 1)).query)["token"][0]
    async with h.client() as c:
        r = await c.post("/api/auth/onboarding/redeem", data={"token": token})
        assert r.status_code == 401


async def test_end_date_in_the_user_api(h):
    end = (NOW + timedelta(days=30)).replace(microsecond=0)
    async with h.client() as c:
        r = await c.post("/api/users/", json={"username": "support1", "email": "support1@vendor.example",
                                              "role": "admin", "send_invite": False, "expires_at": end.isoformat()})
        assert r.status_code == 201, r.text
        uid = r.json()["id"]
        assert datetime.fromisoformat(r.json()["expires_at"]).replace(tzinfo=timezone.utc) == end
        listed = {u["id"]: u for u in (await c.get("/api/users/")).json()}
        assert listed[uid]["expires_at"] is not None and listed[1]["expires_at"] is None
        r = await c.put(f"/api/users/{uid}", json={"full_name": "Vendor support"})
        assert r.json()["expires_at"] is not None  # untouched
        r = await c.put(f"/api/users/{uid}", json={"expires_at": None})
        assert r.status_code == 200 and r.json()["expires_at"] is None
    updated = [a.details for a in await h.rows(models.AuditLog) if a.event_type == "user_updated"]
    assert "expires_at" in updated[-1]["fields"]


async def test_the_daily_task_deactivates_expired_accounts(h):
    await _set_end(h, 3, NOW - timedelta(hours=1))
    await _set_end(h, 2, NOW + timedelta(days=1))
    async with h.factory() as s:
        before = (await s.get(models.User, 3)).token_version
        assert await account_expiry.deactivate_expired(s) == ["clerk"]
        assert await account_expiry.deactivate_expired(s) == []
    (clerk,) = await h.rows(models.User, models.User.id == 3)
    (bob,) = await h.rows(models.User, models.User.id == 2)
    assert not clerk.is_active and clerk.token_version == (before or 0) + 1 and bob.is_active
    assert "user_expired_deactivated" in await h.events()


def test_the_daily_task_is_scheduled():
    celery = pytest.importorskip("app.core.celery_app")
    entry = celery.celery_app.conf.beat_schedule["daily-account-expiry"]
    assert entry["task"] == "app.tasks.accounts.deactivate_expired_accounts"
    from app.tasks import accounts
    assert accounts.deactivate_expired_accounts.name == entry["task"]


async def test_an_expired_admin_is_not_emailed(h):
    from app.services.connector_alerts import admin_emails

    await _set_end(h, 2, NOW - timedelta(hours=1))
    async with h.factory() as s:
        assert await admin_emails(s) == ["alice@region.example"]


# ---------------------------------------------------------------------------
# The build on the schema before the migration
# ---------------------------------------------------------------------------

async def test_everything_runs_before_the_migration(tmp_path, role, monkeypatch):
    """users without expires_at, regional_partnership without the grants, no
    regional_operations: as the previous migration left them."""
    meta = MetaData()
    for model, new in ((models.User, ("expires_at",)),
                       (models.RegionalPartnership, ("host_operations", "recovery_email"))):
        Table(model.__tablename__, meta, *[c._copy() for c in model.__table__.columns if c.name not in new])
    engine = await _build(tmp_path / "old.sqlite", ("Department", "AuditLog", "UpdaterToken", "UpdaterSettings",
                                                    "RegionalMember"), metadata=meta)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        s.add(models.User(id=1, username="alice", email="alice@region.example", role="admin", is_active=True))
        s.add(models.RegionalPartnership(sends_transfers=False, accepts_transfers=False))
        await s.commit()
        user = await s.get(models.User, 1)
        assert (await get_current_user(token=create_session_token(user), db=s)).id == 1
        assert await account_expiry.deactivate_expired(s) == []
    h = Harness(factory, role)
    tok = await h.token()
    async with h.client() as c:
        assert (await c.get("/api/regional/operations")).status_code == 503
        assert (await c.get("/api/internal/regional/operations", headers=tok)).status_code == 503
        role["role"] = "member"
        r = await c.get("/api/regional/partnership")
        assert r.status_code == 200 and r.json()["host_operations"] is False
        assert (await c.put("/api/regional/partnership", json={"accepts_transfers": True})).status_code == 200
        assert (await c.put("/api/regional/partnership", json={"host_operations": True})).status_code == 503
        assert (await c.get("/api/internal/updater/grants", headers=tok)).json() == {
            "host_operations": False, "recovery_contact_set": False}
        assert (await c.get("/api/users/")).status_code == 200
        assert (await c.put("/api/users/1", json={"full_name": "Alice"})).status_code == 200
        assert (await c.put("/api/users/1", json={"expires_at": NOW.isoformat()})).status_code == 503
    await engine.dispose()
