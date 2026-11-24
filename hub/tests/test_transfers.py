"""Transfers between members: link-token auth, targets, services, filing."""
import hashlib
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_console_app
from conftest import JPEG, data_uri
from test_console_source import TOKEN, URL, FakeConsole, answer

ALDER_TOKEN = "lt_alder_secret_token_value"
BIRCH_TOKEN = "lt_birch_secret_token_value"
ON = {"accepts_transfers": True, "sends_transfers": True}
OFF = {"accepts_transfers": False, "sends_transfers": True}


def sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


def auth(token=ALDER_TOKEN):
    return {"Authorization": f"Bearer {token}"}


def body(**kw):
    b = {"target": "birchfield", "service_code": "pothole", "description": "Deep hole on the county road.",
         "address": "1 Main St", "lat": 40.18, "long": -74.98, "media_url": [data_uri(JPEG)],
         "preferred_language": "es", "from_request_id": "REQ-20261101-ALDE0042",
         "from_tracking_url": "https://alder.example/#track/REQ-20261101-ALDE0042",
         "note": "This is a borough road.", "first_name": "Pat", "email": "pat@example.com"}
    b.update(kw)
    return b


@pytest.fixture
def t(cfg, fake, client):
    # client.hub.cfg is this same object, so the hashes apply to the running app.
    cfg.members["alder"].link_token_hash = sha(ALDER_TOKEN)
    cfg.members["birchfield"].link_token_hash = sha(BIRCH_TOKEN)
    fake.transfer_status.update({"lakemoor": OFF, "birchfield": ON, "dunmore": OFF, "alder": ON})
    return client


def status_calls(fake, host=None):
    return [c for c in fake.calls if c[2] == "/api/regional/partnership/status" and (host is None or c[1] == host)]


def submits(fake):
    return [r for r in fake.requests if r.url.path == "/api/open311/v2/requests.json"]


# ------------------------------------------------------------------ auth
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer "}, {"Authorization": "Basic abc"},
                                     auth("not-a-token"), {"Authorization": ALDER_TOKEN}])
def test_bad_or_missing_token_is_401(t, fake, headers):
    for method, path in (("GET", "/api/transfer/targets"), ("GET", "/api/transfer/targets/birchfield/services"),
                         ("POST", "/api/transfer")):
        r = t.request(method, path, headers=headers, json=body() if method == "POST" else None)
        assert r.status_code == 401, (path, r.text)
        assert r.json()["error"] == "unauthorized"
    assert not status_calls(fake) and not submits(fake)


def test_revoked_token_is_401(t, cfg):
    assert t.get("/api/transfer/targets", headers=auth()).status_code == 200
    cfg.members["alder"].link_token_hash = None
    assert t.get("/api/transfer/targets", headers=auth()).status_code == 401


def test_link_token_hash_validated(cfg):
    from app.config import Member
    base = cfg.members["alder"].model_dump()
    assert Member.model_validate({**base, "link_token_hash": sha("x").upper()}).link_token_hash == sha("x")
    with pytest.raises(ValueError):
        Member.model_validate({**base, "link_token_hash": "abc"})


# ------------------------------------------------------------------ targets
def test_targets_are_accepting_members_other_than_caller(t, fake):
    fake.transfer_status["lakemoor"] = lambda r: httpx.Response(500)
    r = t.get("/api/transfer/targets", headers=auth())
    assert r.status_code == 200
    assert r.json() == [{"id": "birchfield", "name": "Birchfield Borough"}]
    # Asked with each member's own key, never the caller's; the caller not asked.
    asked = {req.url.host.replace("-backend", ""): req.headers.get("x-api-key") for req in fake.requests
             if req.url.path == "/api/regional/partnership/status"}
    assert asked == {"lakemoor": "key-lakemoor", "birchfield": "key-birchfield", "dunmore": "key-dunmore"}
    # The other side sees alder (birchfield's caller is birchfield).
    ids = [x["id"] for x in t.get("/api/transfer/targets", headers=auth(BIRCH_TOKEN)).json()]
    assert ids == ["alder"]


def test_unreachable_member_left_out(t, fake):
    def down(request):
        raise httpx.ConnectError("down")
    fake.transfer_status["birchfield"] = down
    assert t.get("/api/transfer/targets", headers=auth()).json() == []


def test_targets_cached_60s(t, fake):
    t.get("/api/transfer/targets", headers=auth())
    n = len(status_calls(fake))
    fake.transfer_status["dunmore"] = ON
    ids = [x["id"] for x in t.get("/api/transfer/targets", headers=auth()).json()]
    assert len(status_calls(fake)) == n and ids == ["birchfield"]
    # A minute later it is asked again.
    for k, (at, v) in list(t.hub.pinpoint.transfer_cache.values.items()):
        t.hub.pinpoint.transfer_cache.values[k] = (at - 61, v)
    ids = [x["id"] for x in t.get("/api/transfer/targets", headers=auth()).json()]
    assert ids == ["birchfield", "dunmore"]


# ------------------------------------------------------------------ services
def test_target_services(t):
    r = t.get("/api/transfer/targets/birchfield/services", headers=auth())
    assert r.status_code == 200
    assert r.json()[0] == {"service_code": "pothole", "service_name": "Pothole"}
    assert all(set(s) == {"service_code", "service_name"} for s in r.json())


@pytest.mark.parametrize("target", ["alder", "nowhere"])
def test_services_unknown_or_self_404(t, target):
    assert t.get(f"/api/transfer/targets/{target}/services", headers=auth()).status_code == 404


# ------------------------------------------------------------------ filing
def test_happy_path(t, fake):
    r = t.post("/api/transfer", headers=auth(), json=body())
    assert r.status_code == 201, r.text
    srid = "REQ-20261110-BIRC0001"
    assert r.json() == {"service_request_id": srid, "agency": "Birchfield Borough",
                        "tracking_url": t.hub.track_url("birchfield", srid)}
    (req,) = submits(fake)
    assert req.url.host == "birchfield-backend"
    sent = json.loads(req.content)
    assert sent["api_key"] == "key-birchfield"
    assert "key-alder" not in req.content.decode() and ALDER_TOKEN not in req.content.decode()
    assert "authorization" not in {k.lower() for k in req.headers}
    assert sent["transfer_from_name"] == "Alder Township"
    assert sent["transfer_from_request_id"] == "REQ-20261101-ALDE0042"
    assert sent["transfer_from_url"] == "https://alder.example/#track/REQ-20261101-ALDE0042"
    assert sent["transfer_note"] == "This is a borough road."
    assert sent["service_code"] == "pothole" and sent["description"] == "Deep hole on the county road."
    assert sent["address_string"] == "1 Main St" and sent["lat"] == 40.18 and sent["long"] == -74.98
    assert sent["preferred_language"] == "es" and sent["media_url"] == [data_uri(JPEG)]
    assert sent["first_name"] == "Pat" and sent["email"] == "pat@example.com" and "phone" not in sent
    # The tracker finds it.
    assert t.hub.index.find(srid)[0] == "birchfield"
    f = t.get("/api/find", params={"id": srid}).json()
    assert f["member"]["id"] == "birchfield"


def test_hosted_photo_passed_through_and_bad_body_422(t, fake):
    r = t.post("/api/transfer", headers=auth(),
               json=body(media_url=["https://alder.example/api/open311/v2/media/1/0"]))
    assert r.status_code == 201
    assert json.loads(submits(fake)[0].content)["media_url"] == ["https://alder.example/api/open311/v2/media/1/0"]
    for bad in (body(media_url=["x"] * 4), body(media_url=["ftp://x"]), body(note="n" * 501),
                body(from_tracking_url="javascript:alert(1)"), body(lat=None), body(description="")):
        assert t.post("/api/transfer", headers=auth(), json=bad).status_code == 422
    assert len(submits(fake)) == 1


def test_caller_as_target_403(t, fake):
    r = t.post("/api/transfer", headers=auth(), json=body(target="alder"))
    assert r.status_code == 403 and not submits(fake)


def test_unknown_target_404(t, fake):
    assert t.post("/api/transfer", headers=auth(), json=body(target="nowhere")).status_code == 404


def test_transfers_off_rechecked_not_cached(t, fake):
    assert [x["id"] for x in t.get("/api/transfer/targets", headers=auth()).json()] == ["birchfield"]
    fake.transfer_status["birchfield"] = OFF  # switched off within the cache minute
    r = t.post("/api/transfer", headers=auth(), json=body())
    assert r.status_code == 409 and r.json()["error"] == "transfers_off"
    assert not submits(fake)
    # And the cache now knows.
    assert t.get("/api/transfer/targets", headers=auth()).json() == []


def test_member_refusing_transfer_is_409(t, fake):
    fake.submit["birchfield"] = lambda r: httpx.Response(403, json={"error": "transfers_off"})
    r = t.post("/api/transfer", headers=auth(), json=body())
    assert r.status_code == 409 and r.json()["error"] == "transfers_off"


def test_status_unreachable_at_filing_is_502(t, fake):
    fake.transfer_status["birchfield"] = lambda r: httpx.Response(503)
    r = t.post("/api/transfer", headers=auth(), json=body())
    assert r.status_code == 502 and not submits(fake)


@pytest.mark.parametrize("answer_,status,error", [
    (lambda r: httpx.Response(422, json=[{"code": 422, "description": "Description too short"}]), 422, "rejected"),
    (lambda r: httpx.Response(409, json=[{"code": 409, "description": "County road", "redirect": {
        "jurisdiction": "Lakemoor County", "message": "County road", "contacts": [], "road": "CR 601"}}]),
     409, "redirected"),
    (lambda r: httpx.Response(503), 502, "unavailable"),
    (lambda r: httpx.Response(429), 503, "busy"),
    (lambda r: httpx.Response(401), 502, "config_error"),
])
def test_outcomes_mapped(t, fake, answer_, status, error):
    fake.submit["birchfield"] = answer_
    r = t.post("/api/transfer", headers=auth(), json=body())
    assert r.status_code == status and r.json()["error"] == error
    if error == "rejected":
        assert r.json()["messages"] == ["Description too short"]
    if error == "redirected":
        assert r.json()["jurisdiction"] == "Lakemoor County" and r.json()["road"] == "CR 601"
    assert t.hub.index.find("REQ-20261110-BIRC0001") is None


def test_rate_limited_per_caller(t, fake):
    t.hub.limiter.limits["transfer"] = (2, 60.0)
    assert t.get("/api/transfer/targets", headers=auth()).status_code == 200
    assert t.get("/api/transfer/targets", headers=auth()).status_code == 200
    r = t.get("/api/transfer/targets", headers=auth())
    assert r.status_code == 429 and r.headers["Retry-After"]
    # Another member, same address: its own budget.
    assert t.get("/api/transfer/targets", headers=auth(BIRCH_TOKEN)).status_code == 200


def test_body_as_large_as_a_report_with_photos(t, fake):
    big = data_uri(JPEG + b"\x00" * (3 * 1024 * 1024))  # over the resident 64 KB / 2.5 MB caps
    r = t.post("/api/transfer", headers=auth(), json=body(media_url=[big, big]))
    assert r.status_code == 201, r.text
    too_big = "x" * (14 * 1024 * 1024)
    r = t.post("/api/transfer", headers=auth(), json=body(description=too_big))
    assert r.status_code == 413


def test_token_never_logged(t, fake, caplog):
    caplog.set_level(logging.DEBUG)
    t.get("/api/transfer/targets", headers=auth())
    t.post("/api/transfer", headers=auth(), json=body())
    t.post("/api/transfer", headers=auth("wrong-" + ALDER_TOKEN), json=body())
    fmt = logging.Formatter("%(message)s %(args)s")
    out = "\n".join(fmt.format(r) + json.dumps(r.__dict__, default=str) for r in caplog.records)
    assert "transfer filed" in out
    assert ALDER_TOKEN not in out and sha(ALDER_TOKEN) not in out


# ------------------------------------------------------------------ console enabled:false
def test_works_while_front_door_closed(tmp_path, fake, web_dir):
    raw = answer(enabled=False)
    raw["config"]["members"]["alder"]["link_token_hash"] = sha(ALDER_TOKEN)
    console = FakeConsole(raw)
    local = tmp_path / "config.json"
    from conftest import HUB
    local.write_text(json.dumps({"geodata": {
        "municipalities_path": str(HUB / "example" / "municipalities.geojson"),
        "roads_path": str(HUB / "example" / "roads.geojson")}}))
    app = create_console_app(
        url=URL, token=TOKEN, local_path=str(local), cache_path=str(tmp_path / "cache.json"), poll_seconds=0,
        console_transport=httpx.MockTransport(console.handler), db_path=str(tmp_path / "hub.sqlite3"),
        transport=httpx.MockTransport(fake.handler),
        geocode_transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})), web_dir=web_dir)
    fake.transfer_status.update({"birchfield": ON})
    with TestClient(app, client=("203.0.113.9", 5555)) as c:
        assert c.get("/api/config").status_code == 503  # residents still see the holding answer
        assert c.get("/api/transfer/targets", headers=auth()).json() == [{"id": "birchfield",
                                                                           "name": "Birchfield Borough"}]
        assert c.get("/api/transfer/targets/birchfield/services", headers=auth()).status_code == 200
        r = c.post("/api/transfer", headers=auth(), json=body())
        assert r.status_code == 201, r.text
        sent = json.loads(submits(fake)[0].content)
        assert sent["api_key"] == "console-key-birchfield"
