"""Transfers between members of a region (docs/design/regional-transfers.md).

Covers the member's routes (REGIONAL_ROLE=member): partnership settings with a
write-only link token, the status the front door asks with an Open311 key, the
staff relay of targets and categories, and sending a report -- the front door
is an httpx MockTransport, and the original is closed through the real staff
status change. Then receiving (the transfer_* fields on Open311
requests.json), the transfers on the staff detail response, and the console's
link tokens (REGIONAL_ROLE=host). All names are fictional.
"""
import hashlib
import json
import logging
import types

import pytest

pytest.importorskip("sqlalchemy.orm")
pytest.importorskip("aiosqlite")
pytest.importorskip("fastapi.routing")
httpx = pytest.importorskip("httpx")
models = pytest.importorskip("app.models")
open311 = pytest.importorskip("app.api.open311")
regional_api = pytest.importorskip("app.api.regional")
member_api = pytest.importorskip("app.api.regional_member")
open311_keys = pytest.importorskip("app.services.open311_keys")

from fastapi import FastAPI  # noqa: E402
from sqlalchemy import MetaData, Table, event, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402

from app.core.auth import get_current_admin, get_current_staff  # noqa: E402
from app.db.session import get_db  # noqa: E402

ADMIN = types.SimpleNamespace(id=1, username="alice", email="alice@alder.example", role="admin")
CLERK = types.SimpleNamespace(id=2, username="parks.clerk", email="clerk@alder.example", role="staff")
PARKS, ROADS = 1, 2
TOKEN = "L" * 43
TABLES = ("User", "Department", "ServiceDefinition", "RequestAuditLog", "AuditLog", "Open311ApiKey",
          "Open311Settings", "IntegrationConfig", "IntegrationLink", "RegionalMember", "RegionalAgreement",
          "RegionalSettings", "RegionalHubToken", "RegionalPartnership", "RequestTransfer")


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------

@pytest.fixture
def role(monkeypatch):
    state = {"role": "member"}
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
def queued(monkeypatch):
    calls = []
    monkeypatch.setattr(open311, "enqueue", lambda task, *a, **k: calls.append((task.__name__, a, k)) or True)
    return calls


@pytest.fixture
def frontdoor(monkeypatch):
    """The front door: records every call, answers from `answers`."""
    state = {"calls": [], "answers": {}}

    def handler(request):
        body = json.loads(request.content) if request.content else None
        state["calls"].append({"method": request.method, "path": request.url.path, "body": body,
                               "auth": request.headers.get("authorization")})
        answer = state["answers"].get((request.method, request.url.path))
        if answer is None:
            return httpx.Response(404, json={"detail": "Not Found"})
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], json=answer[1])

    monkeypatch.setattr(member_api, "_transport", httpx.MockTransport(handler))
    return state


def _sqlite_geometry(engine):
    """ServiceRequest.location is a PostGIS point; SQLite gets pass-throughs
    for the two functions geoalchemy wraps it in, so the real table works."""
    @event.listens_for(engine.sync_engine, "connect")
    def _fns(conn, _record):
        conn.create_function("AsEWKB", 1, lambda v: v)
        conn.create_function("GeomFromEWKT", 1, lambda v: v)


class Harness:
    def __init__(self, factory, role):
        self.factory, self.role = factory, role
        self.user = ADMIN
        app = FastAPI()
        app.state.limiter = open311.limiter
        app.include_router(regional_api.router, prefix="/api/regional")
        app.include_router(member_api.router, prefix="/api/regional")
        app.include_router(open311.router, prefix="/api/open311/v2")

        async def _db():
            async with factory() as s:
                yield s

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_current_admin] = lambda: ADMIN
        app.dependency_overrides[get_current_staff] = lambda: self.user
        self.app = app

    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://alder:8000")

    async def rows(self, model):
        async with self.factory() as s:
            return (await s.execute(select(model))).scalars().all()

    async def request(self, srid):
        async with self.factory() as s:
            return (await s.execute(select(models.ServiceRequest).where(
                models.ServiceRequest.service_request_id == srid))).scalar_one()

    async def add(self, *objs):
        async with self.factory() as s:
            for o in objs:
                s.add(o)
            await s.commit()


@pytest.fixture
async def h(tmp_path, role, monkeypatch):
    monkeypatch.setenv("DOMAIN", "alder.example")
    open311_keys.reset_limits()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    _sqlite_geometry(engine)
    async with engine.begin() as conn:
        for name in TABLES:
            await conn.run_sync(getattr(models, name).__table__.create)
        for table in (models.user_departments, models.service_departments):
            await conn.run_sync(table.create)
        ddl = str(CreateTable(models.ServiceRequest.__table__).compile(dialect=conn.dialect))
        await conn.exec_driver_sql(ddl.replace("geometry(POINT,4326)", "BLOB"))
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        s.add_all([
            models.User(id=1, username="alice", email="alice@alder.example", role="admin", is_active=True),
            models.User(id=2, username="parks.clerk", email="clerk@alder.example", role="staff", is_active=True),
            models.Department(id=PARKS, name="Parks", is_active=True),
            models.Department(id=ROADS, name="Roads", is_active=True),
            models.ServiceDefinition(service_code="POTHOLE", service_name="Pothole", description="Road damage",
                                     is_active=True, location_mode="optional", hidden_from_public=False),
        ])
        await s.execute(models.user_departments.insert().values(user_id=2, department_id=PARKS))
        for srid, dept, status in (("REQ-1", PARKS, "open"), ("REQ-2", ROADS, "open"), ("REQ-3", PARKS, "closed")):
            r = models.ServiceRequest(
                service_request_id=srid, service_code="POTHOLE", service_name="Pothole",
                description="Deep pothole on the county road", status=status, address="12 Elm Rd",
                lat=40.5, long=-74.5, media_urls=["data:image/jpeg;base64,AAAA"] * 4, preferred_language="es",
                assigned_department_id=dept, source="resident_portal")
            r.first_name, r.last_name, r.email, r.phone = "Robin", "Example", "robin@mail.example", "555-0100"
            s.add(r)
        await s.commit()
    yield Harness(factory, role)
    await engine.dispose()


async def _partnership(h, *, sends=True, accepts=False, token=TOKEN, url="https://region.example"):
    from app.core.encryption import encrypt

    await h.add(models.RegionalPartnership(frontdoor_url=url, sends_transfers=sends, accepts_transfers=accepts,
                                           link_token_encrypted=encrypt(token) if token else None))


async def _issue_key(h):
    plaintext, prefix, digest = open311_keys.generate_key()
    await h.add(models.Open311ApiKey(name="Front door", contact_email="ops@region.example",
                                     key_prefix=prefix, key_hash=digest))
    return plaintext


NEW = {"service_request_id": "REQ-B-1", "agency": "Birchfield Borough",
       "tracking_url": "https://birch.example/#track/REQ-B-1"}


# ---------------------------------------------------------------------------
# Role gate
# ---------------------------------------------------------------------------

MEMBER_ROUTES = (("get", "/partnership"), ("put", "/partnership"), ("put", "/partnership/link-token"),
                 ("delete", "/partnership/link-token"), ("get", "/partnership/status"),
                 ("get", "/transfer/targets"), ("get", "/transfer/targets/birch/services"),
                 ("post", "/transfer/REQ-1"))


@pytest.mark.parametrize("other", ["standalone", "host"])
async def test_member_routes_are_404_off_a_member(h, role, other):
    role["role"] = other
    async with h.client() as c:
        for method, path in MEMBER_ROUTES:
            kw = {"json": {}} if method in ("put", "post") else {}
            r = await getattr(c, method)("/api/regional" + path, **kw)
            assert r.status_code == 404, (other, path)
    role["role"] = "member"
    async with h.client() as c:
        assert (await c.get("/api/regional/members")).status_code == 404  # the console's stay off


# ---------------------------------------------------------------------------
# Partnership settings and status
# ---------------------------------------------------------------------------

async def test_partnership_settings_and_write_only_token(h):
    async with h.client() as c:
        r = await c.get("/api/regional/partnership")
        assert r.json() == {"frontdoor_url": None, "has_link_token": False,
                            "sends_transfers": False, "accepts_transfers": False,
                            "host_operations": False, "recovery_email": None}
        assert (await c.put("/api/regional/partnership", json={"frontdoor_url": "ftp://x"})).status_code == 422
        r = await c.put("/api/regional/partnership", json={"frontdoor_url": "https://region.example/",
                                                           "sends_transfers": True})
        assert r.json()["frontdoor_url"] == "https://region.example" and r.json()["sends_transfers"] is True
        r = await c.put("/api/regional/partnership", json={"accepts_transfers": True})
        assert r.json()["sends_transfers"] is True and r.json()["accepts_transfers"] is True
        r = await c.put("/api/regional/partnership/link-token", json={"token": TOKEN})
        assert r.status_code == 200 and r.json()["has_link_token"] is True and TOKEN not in r.text
        assert TOKEN not in (await c.get("/api/regional/partnership")).text
        stored = (await h.rows(models.RegionalPartnership))[0].link_token_encrypted
        assert stored and TOKEN not in stored
        r = await c.delete("/api/regional/partnership/link-token")
        assert r.json()["has_link_token"] is False
    audit = await h.rows(models.AuditLog)
    events = [a.event_type for a in audit]
    assert events.count("regional_partnership_updated") == 2
    assert "regional_link_token_set" in events and "regional_link_token_cleared" in events
    assert TOKEN not in json.dumps([a.details for a in audit], default=str)


async def test_status_needs_a_live_open311_key(h):
    key = await _issue_key(h)
    async with h.client() as c:
        assert (await c.get("/api/regional/partnership/status")).status_code == 401
        assert (await c.get("/api/regional/partnership/status",
                            headers={"X-API-Key": "x" * 43})).status_code == 401
        r = await c.get("/api/regional/partnership/status", headers={"X-API-Key": key})
        assert r.json() == {"accepts_transfers": False, "sends_transfers": False}
    await _partnership(h, accepts=True)
    async with h.client() as c:
        r = await c.get("/api/regional/partnership/status", headers={"X-API-Key": key})
        assert r.json() == {"accepts_transfers": True, "sends_transfers": True}


# ---------------------------------------------------------------------------
# Relays
# ---------------------------------------------------------------------------

async def test_targets_and_services_relay_with_the_link_token(h, frontdoor, caplog):
    h.user = CLERK
    async with h.client() as c:
        r = await c.get("/api/regional/transfer/targets")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "transfers_off"
    assert frontdoor["calls"] == []
    await _partnership(h)
    frontdoor["answers"][("GET", "/api/transfer/targets")] = (
        200, [{"id": "birch", "name": "Birchfield Borough"}, {"name": "no id"}])
    frontdoor["answers"][("GET", "/api/transfer/targets/birch/services")] = (
        200, [{"service_code": "ROAD", "service_name": "Road damage", "extra": 1}])
    async with h.client() as c:
        r = await c.get("/api/regional/transfer/targets")
        assert r.json() == [{"id": "birch", "name": "Birchfield Borough"}]
        r = await c.get("/api/regional/transfer/targets/birch/services")
        assert r.json() == [{"service_code": "ROAD", "service_name": "Road damage"}]
        assert (await c.get("/api/regional/transfer/targets/Bad..Id/services")).status_code == 404
        frontdoor["answers"][("GET", "/api/transfer/targets")] = (500, {"detail": "boom"})
        with caplog.at_level(logging.DEBUG):
            r = await c.get("/api/regional/transfer/targets")
        assert r.status_code == 502
        frontdoor["answers"][("GET", "/api/transfer/targets")] = httpx.ConnectError("refused")
        with caplog.at_level(logging.DEBUG):
            assert (await c.get("/api/regional/transfer/targets")).status_code == 502
    assert {call["auth"] for call in frontdoor["calls"]} == {f"Bearer {TOKEN}"}
    assert TOKEN not in caplog.text


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

async def test_transfer_files_there_and_closes_here(h, frontdoor, queued):
    await _partnership(h)
    frontdoor["answers"][("POST", "/api/transfer")] = (200, NEW)
    h.user = CLERK
    async with h.client() as c:
        r = await c.post("/api/regional/transfer/REQ-1", json={
            "target": "birch", "service_code": "ROAD", "note": "Birch Rd is the borough's."})
        assert r.status_code == 200, r.text
        assert r.json() == NEW
        detail = (await c.get("/api/open311/v2/staff/requests/REQ-1")).json()
    (call,) = frontdoor["calls"]
    assert call["auth"] == f"Bearer {TOKEN}" and call["path"] == "/api/transfer"
    body = call["body"]
    assert body["target"] == "birch" and body["service_code"] == "ROAD"
    assert body["description"] == "Deep pothole on the county road" and body["address"] == "12 Elm Rd"
    assert (body["lat"], body["long"]) == (40.5, -74.5) and len(body["media_url"]) == 3
    assert body["preferred_language"] == "es" and body["from_request_id"] == "REQ-1"
    assert body["from_tracking_url"] == "https://alder.example/#track/REQ-1"
    assert body["note"] == "Birch Rd is the borough's."
    assert (body["first_name"], body["last_name"], body["email"], body["phone"]) == (
        "Robin", "Example", "robin@mail.example", "555-0100")

    original = await h.request("REQ-1")
    message = ("Transferred to Birchfield Borough. New request REQ-B-1: https://birch.example/#track/REQ-B-1"
               "\n\nBirch Rd is the borough's.")
    assert original.status == "closed" and original.closed_substatus == "third_party"
    assert original.completion_message == message and original.closed_datetime is not None
    (row,) = await h.rows(models.RequestTransfer)
    assert (row.direction, row.other_agency, row.other_request_id, row.created_by) == (
        "out", "Birchfield Borough", "REQ-B-1", "parks.clerk")
    # The resident hears through the normal status-change email.
    sent = [q for q in queued if q[0] == "send_branded_notification"]
    assert sent and sent[0][1][1] == "status_update" and sent[0][2]["completion_message"] == message
    history = [a for a in await h.rows(models.RequestAuditLog) if a.action == "status_change"]
    assert history and history[0].new_value == "closed" and history[0].actor_name == "parks.clerk"
    assert "request_transferred" in [a.event_type for a in await h.rows(models.AuditLog)]
    # Staff see where it went.
    assert detail["transfers"][0]["direction"] == "out"
    assert detail["transfers"][0]["other_request_id"] == "REQ-B-1"


async def test_transfer_without_contact(h, frontdoor, queued):
    await _partnership(h)
    frontdoor["answers"][("POST", "/api/transfer")] = (200, {**NEW, "tracking_url": None})
    async with h.client() as c:
        r = await c.post("/api/regional/transfer/REQ-1", json={"target": "birch", "service_code": "ROAD",
                                                                "include_contact": False})
    assert r.status_code == 200
    body = frontdoor["calls"][0]["body"]
    assert not {"first_name", "last_name", "email", "phone"} & set(body) and body["note"] is None
    assert (await h.request("REQ-1")).completion_message == "Transferred to Birchfield Borough. New request REQ-B-1."


async def test_transfer_refusals(h, frontdoor, queued):
    body = {"target": "birch", "service_code": "ROAD"}
    async with h.client() as c:
        r = await c.post("/api/regional/transfer/REQ-1", json=body)
        assert r.status_code == 409 and r.json()["detail"]["error"] == "transfers_off"
    await _partnership(h, sends=False)
    async with h.client() as c:
        assert (await c.post("/api/regional/transfer/REQ-1", json=body)).json()["detail"]["error"] == "transfers_off"
    async with h.factory() as s:
        row = (await s.execute(select(models.RegionalPartnership))).scalar_one()
        row.sends_transfers = True
        s.add(models.RequestTransfer(service_request_id=(await h.request("REQ-1")).id, direction="out",
                                     other_agency="Birchfield Borough", other_request_id="REQ-B-0"))
        await s.commit()
    frontdoor["answers"][("POST", "/api/transfer")] = (200, NEW)
    h.user = CLERK
    async with h.client() as c:
        r = await c.post("/api/regional/transfer/REQ-2", json=body)  # Roads: not the clerk's
        assert r.status_code == 404
        r = await c.post("/api/regional/transfer/REQ-3", json=body)
        assert r.status_code == 409 and r.json()["detail"]["error"] == "already_closed"
        r = await c.post("/api/regional/transfer/REQ-1", json=body)
        assert r.status_code == 409 and r.json()["detail"]["error"] == "already_transferred"
        assert (await c.post("/api/regional/transfer/REQ-1", json={**body, "target": "../x"})).status_code == 422
    assert frontdoor["calls"] == [] and queued == []


async def test_one_send_at_a_time(h, frontdoor, queued):
    """A send in flight holds the request: a second Send is refused before
    anything leaves, and the database refuses a second outgoing row outright.
    A reservation abandoned by a crash is cleared after ten minutes."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy.exc import IntegrityError

    await _partnership(h)
    pk = (await h.request("REQ-1")).id
    async with h.factory() as s:
        s.add(models.RequestTransfer(service_request_id=pk, direction="out", other_agency="birch"))
        await s.commit()
    body = {"target": "birch", "service_code": "ROAD"}
    async with h.client() as c:
        r = await c.post("/api/regional/transfer/REQ-1", json=body)
        assert r.status_code == 409 and r.json()["detail"]["error"] == "already_transferred"
    assert frontdoor["calls"] == []
    async with h.factory() as s:
        s.add(models.RequestTransfer(service_request_id=pk, direction="out", other_agency="birch"))
        with pytest.raises(IntegrityError):
            await s.commit()
    # The in-flight row is not shown to staff as a transfer.
    async with h.factory() as s:
        from app.services import regional_transfers as T
        assert await T.transfers_for(s, pk) == []
    # Abandoned: old and still without a number.
    async with h.factory() as s:
        row = (await s.execute(select(models.RequestTransfer))).scalar_one()
        row.created_at = datetime.now(timezone.utc) - timedelta(minutes=11)
        await s.commit()
    frontdoor["answers"][("POST", "/api/transfer")] = (200, NEW)
    async with h.client() as c:
        r = await c.post("/api/regional/transfer/REQ-1", json=body)
        assert r.status_code == 200, r.text
    rows = await h.rows(models.RequestTransfer)
    assert len(rows) == 1 and rows[0].other_request_id


@pytest.mark.parametrize("answer", [(503, {"detail": {"error": "unavailable", "message": "Try later"}}),
                                    (200, {"agency": "Birchfield Borough"}),
                                    httpx.ReadTimeout("slow")])
async def test_a_front_door_failure_leaves_the_original_open(h, frontdoor, queued, answer, caplog):
    await _partnership(h)
    frontdoor["answers"][("POST", "/api/transfer")] = answer
    async with h.client() as c:
        with caplog.at_level(logging.DEBUG):
            r = await c.post("/api/regional/transfer/REQ-1", json={"target": "birch", "service_code": "ROAD"})
    assert r.status_code == 502 and r.json()["detail"]["error"] == "frontdoor_error"
    assert (await h.request("REQ-1")).status == "open"
    assert await h.rows(models.RequestTransfer) == [] and queued == []
    assert TOKEN not in caplog.text and TOKEN not in r.text


# ---------------------------------------------------------------------------
# Receiving
# ---------------------------------------------------------------------------

@pytest.fixture
def intake(monkeypatch):
    calls = []

    async def fake_intake(db, request_data, *, source, notify_resident=True, audit_extra=None):
        calls.append({"data": request_data, "source": source, "audit_extra": audit_extra})
        return types.SimpleNamespace(id=1, service_request_id="REQ-NEW-1", photos_pending_review=0)

    monkeypatch.setattr(open311, "_intake_resident_report", fake_intake)
    return calls


FORM = {"service_code": "POTHOLE", "description": "Road damage near the bridge", "lat": "40.5", "long": "-74.5"}
TRANSFER = {"transfer_from_name": "Alder Township", "transfer_from_request_id": "REQ-A-9",
            "transfer_from_url": "https://alder.example/#track/REQ-A-9", "transfer_note": "Borough road"}


async def test_without_transfer_fields_nothing_changes(h, intake):
    key = await _issue_key(h)
    async with h.client() as c:
        r = await c.post("/api/open311/v2/requests.json", data={**FORM, "api_key": key})
    assert r.status_code == 201
    assert r.content == b'[{"service_request_id":"REQ-NEW-1","service_notice":null,"account_id":null}]'
    assert intake[0]["source"] == "open311" and "transfer_from" not in intake[0]["audit_extra"]
    assert await h.rows(models.RequestTransfer) == []


async def test_a_transfer_is_refused_unless_accepted(h, intake, role):
    key = await _issue_key(h)
    async with h.client() as c:
        r = await c.post("/api/open311/v2/requests.json", json={**FORM, **TRANSFER, "api_key": key})
        assert r.status_code == 403 and r.json() == {"error": "transfers_off"}
        await _partnership(h, accepts=True)
        role["role"] = "standalone"
        r = await c.post("/api/open311/v2/requests.json", json={**FORM, **TRANSFER, "api_key": key})
        assert r.status_code == 403 and r.json() == {"error": "transfers_off"}
        role["role"] = "member"
        r = await c.post("/api/open311/v2/requests.json", json={**FORM, "transfer_note": "x"})  # no key
        assert r.status_code == 403
    assert intake == []


async def test_an_accepted_transfer_is_filed_and_recorded(h, intake):
    key = await _issue_key(h)
    await _partnership(h, accepts=True, sends=False)
    async with h.client() as c:
        bad = await c.post("/api/open311/v2/requests.json",
                           json={**FORM, **TRANSFER, "transfer_from_url": "javascript:alert(1)", "api_key": key})
        assert bad.status_code == 400
        r = await c.post("/api/open311/v2/requests.json", json={**FORM, **TRANSFER, "api_key": key})
    assert r.status_code == 201 and r.json()[0]["service_request_id"] == "REQ-NEW-1"
    (call,) = intake
    assert call["source"] == "transfer" and call["audit_extra"]["transfer_from"] == "Alder Township"
    (row,) = await h.rows(models.RequestTransfer)
    assert (row.direction, row.other_agency, row.other_request_id, row.other_tracking_url, row.note) == (
        "in", "Alder Township", "REQ-A-9", "https://alder.example/#track/REQ-A-9", "Borough road")


async def test_detail_transfers_before_the_migration(tmp_path):
    """Expand-first: on a schema without request_transfers, none, no error."""
    from app.services.regional_transfers import transfers_for

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.sqlite'}")
    async with AsyncSession(engine) as db:
        assert await transfers_for(db, 1) == []
    await engine.dispose()


# ---------------------------------------------------------------------------
# Console: link tokens (host)
# ---------------------------------------------------------------------------

async def test_console_issues_and_revokes_link_tokens(h, role):
    role["role"] = "host"
    async with h.client() as c:
        m = (await c.post("/api/regional/members", json={
            "slug": "alder", "display_name": "Alder Township", "base_url": "http://alder-api:8000",
            "public_url": "https://alder.example"})).json()
        assert m["has_link_token"] is False
        await c.put(f"/api/regional/members/{m['id']}/api-key", json={"api_key": "k" * 43})
        r = await c.post(f"/api/regional/members/{m['id']}/link-token")
        assert r.status_code == 201
        token = r.json()["token"]
        assert token not in (await c.get("/api/regional/members")).text
        assert (await c.get("/api/regional/members")).json()[0]["has_link_token"] is True
        r = await c.put(f"/api/regional/members/{m['id']}", json={"phone": "555-0101"})
        assert r.json()["has_link_token"] is True
        t = (await c.post("/api/regional/hub-tokens", json={"label": "fd"})).json()
        cfg = (await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {t['token']}"})).json()
        assert cfg["config"]["members"]["alder"]["link_token_hash"] == hashlib.sha256(token.encode()).hexdigest()
        # A new one replaces the old.
        token2 = (await c.post(f"/api/regional/members/{m['id']}/link-token")).json()["token"]
        assert token2 != token
        r = await c.delete(f"/api/regional/members/{m['id']}/link-token")
        assert r.json()["has_link_token"] is False
        cfg = (await c.get("/api/regional/hub-config", headers={"Authorization": f"Bearer {t['token']}"})).json()
        assert "link_token_hash" not in cfg["config"]["members"]["alder"]
        other = (await c.post("/api/regional/members", json={"slug": "birch", "kind": "non_member",
                                                              "display_name": "Birch"})).json()
        assert (await c.post(f"/api/regional/members/{other['id']}/link-token")).status_code == 422
    audit = await h.rows(models.AuditLog)
    events = [a.event_type for a in audit]
    assert events.count("regional_member_link_token_issued") == 2
    assert "regional_member_link_token_revoked" in events
    assert token not in json.dumps([a.details for a in audit], default=str)


async def test_console_runs_before_the_link_token_migration(tmp_path, role):
    """The members table as the previous migration left it: no link columns."""
    role["role"] = "host"
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.sqlite'}")
    meta = MetaData()
    cols = [c._copy() for c in models.RegionalMember.__table__.columns if not c.name.startswith("link_token")]
    Table("regional_members", meta, *cols)
    async with engine.begin() as conn:
        await conn.run_sync(meta.create_all)
        for name in ("AuditLog", "User", "RegionalHubToken", "RegionalSettings"):
            await conn.run_sync(getattr(models, name).__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    h = Harness(factory, role)
    async with h.client() as c:
        m = await c.post("/api/regional/members", json={"slug": "alder", "display_name": "Alder"})
        assert m.status_code == 201 and m.json()["has_link_token"] is False
        assert (await c.get("/api/regional/members")).status_code == 200
        assert (await c.put(f"/api/regional/members/{m.json()['id']}", json={"phone": "1"})).status_code == 200
        assert (await c.post(f"/api/regional/members/{m.json()['id']}/link-token")).status_code == 503
    await engine.dispose()
