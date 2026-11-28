"""Members whose town takes reports in SeeClickFix (app/seeclickfix.py).

Offline: SeeClickFix's public API is a mock answering with fictional fixtures
(tests/fixtures/scf_*.json, made from real answers' structure with every name,
place and coordinate replaced). Birchfield Borough is the SeeClickFix member.
"""
import copy
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import HubConfig, read_api_keys, resolve_paths
from app.main import build_csp, create_app
from app.seeclickfix import BACKOFF_DEFAULT
from conftest import ALDER_CLEAR, HUB, JPEG, PNG, fixture

PORTAL = "https://seeclickfix.com/web_portal/Fict10nalT0ken"
ORG = "Birchfield Borough Services"
BIRCH_CLEAR = (40.1812, -74.8213)          # in Birchfield, km from any road
BIRCH_COUNTY_ROAD = (40.1501, -74.82)      # ~11 m from County Route 601 (C)
BIRCH_STATE_ROAD = (40.18, -74.8501)       # ~8 m from State Highway 29 (S)
SUBMIT = "/api/open311/v2/portal/requests"
PUBLIC = "/api/open311/v2/public/requests"

# The keys of a Pinpoint town's public list row and detail (tests/fixtures).
LIST_KEYS = set(fixture("public_requests.json")[0]) | {"agency_name", "external_url"}
DETAIL_KEYS = set(fixture("public_detail.json")) | {"external_url", "assigned_to"}


def scf_member(**kw):
    m = {"display_name": "Birchfield Borough", "municipality": "Birchfield Borough",
         "public_url": "https://birchfield.example.org", "color": "#38bdf8", "phone": "555-0102",
         "road_categories": ["Pothole"], "is_county": False, "aliases": [], "seal_url": None,
         "provider": "seeclickfix", "seeclickfix": {"portal_url": PORTAL, "organizations": [ORG]}}
    m.update(kw)
    return m


def raw_config(**members):
    raw = json.loads((HUB / "config.example.json").read_text())
    raw["members"]["birchfield"] = scf_member()
    raw["members"].update(members)
    return raw


def make_cfg(raw=None):
    cfg = HubConfig.model_validate(raw or raw_config())
    resolve_paths(cfg, HUB)
    return cfg


def type_id(title):
    return next(t["id"] for t in fixture("scf_request_types.json")["request_types"]
                if t["title"] == title and t["organization"] == ORG)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeSCF:
    """seeclickfix.com's public API v2, plus a storage host its photos redirect to."""

    def __init__(self):
        self.types = fixture("scf_request_types.json")
        self.issues = fixture("scf_issues.json")
        self.requests = []
        self.override = None  # callable(request) -> Response | None

    def calls(self, path=None):
        return [r for r in self.requests if path is None or r.url.path == path]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.override:
            r = self.override(request)
            if r is not None:
                return r
        host, path = request.url.host, request.url.path
        if host == "storage.example.net":
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
        assert host == "seeclickfix.com", host
        if path == "/api/v2/issues/new":
            return httpx.Response(200, json=self.types)
        if path == "/api/v2/issues":
            return httpx.Response(200, json=self.issues)
        m = re.match(r"^/api/v2/issues/(\d+)(/comments)?$", path)
        if m:
            issue = next((i for i in self.issues["issues"] if i["id"] == int(m.group(1))), None)
            if issue is None:
                return httpx.Response(404, json={"errors": {"id": "not found"}})
            if m.group(2):
                return httpx.Response(200, json={"comments": issue["comments"]})
            return httpx.Response(200, json=issue)
        if path.startswith("/files/issue_images/"):
            return httpx.Response(302, headers={"location": "https://storage.example.net/p.jpg"})
        return httpx.Response(404)


@pytest.fixture
def scf():
    return FakeSCF()


@pytest.fixture
def hub_client(fake, scf, tmp_path, web_dir):
    cfg = make_cfg()
    keys = {mid: f"key-{mid}" for mid in cfg.pinpoint_members()}
    app = create_app(cfg, keys=keys, db_path=str(tmp_path / "hub.sqlite3"),
                     transport=httpx.MockTransport(fake.handler),
                     provider_transport=httpx.MockTransport(scf.handler), web_dir=web_dir)
    with TestClient(app, client=("203.0.113.9", 5555)) as c:
        c.hub = app.state.hub
        c.prov = app.state.hub.providers["seeclickfix"]
        yield c


def services(c, point):
    r = c.get("/api/services/", params={"lat": point[0], "lng": point[1]})
    assert r.status_code == 200, r.text
    return r.json()


def report(point, code, **kw):
    body = {"service_code": code, "description": "Deep hole near the curb, about a foot wide.",
            "address": "1 Elm Street", "lat": point[0], "long": point[1], "email": "resident@example.com",
            "first_name": "Ana", "media_urls": [], "custom_fields": {}}
    body.update(kw)
    return body


# ---------------------------------------------------------------- config
def test_config_accepts_the_console_shape_and_keeps_keys_pinpoint_only():
    cfg = make_cfg()
    m = cfg.members["birchfield"]
    assert m.provider == "seeclickfix" and m.base_url is None and m.api_key_env is None
    assert m.seeclickfix.organizations == [ORG]
    assert cfg.members["alder"].provider == "pinpoint"
    assert "birchfield" not in cfg.pinpoint_members() and cfg.providers_in_use() == ["seeclickfix"]
    assert cfg.outbound_user_agent == "regional-front-door/1.0"
    assert set(read_api_keys(cfg, {"HUB_KEY_ALDER": "k"})) == {"lakemoor", "alder", "dunmore"}


@pytest.mark.parametrize("change", [
    {"seeclickfix": None},
    {"seeclickfix": {"portal_url": "https://evil.example/web_portal/x", "organizations": [ORG]}},
    {"seeclickfix": {"portal_url": "http://seeclickfix.com/web_portal/x", "organizations": [ORG]}},
    {"seeclickfix": {"portal_url": PORTAL, "organizations": []}},
    {"api_key_env": "HUB_KEY_BIRCHFIELD"},
    {"base_url": "http://birchfield-backend:8000"},
    {"link_token_hash": "a" * 64},
    {"provider": "other"},
    {"seeclickfix": {"portal_url": PORTAL, "organizations": [ORG], "token": "x"}},
])
def test_config_refuses_a_bad_seeclickfix_member(change):
    raw = raw_config()
    raw["members"]["birchfield"].update(change)
    with pytest.raises(ValidationError):
        HubConfig.model_validate(raw)


def test_config_pinpoint_member_still_needs_its_address_and_key():
    for drop in ("base_url", "api_key_env"):
        raw = raw_config()
        raw["members"]["alder"].pop(drop)
        with pytest.raises(ValidationError):
            HubConfig.model_validate(raw)
    raw = raw_config()
    raw["members"]["alder"]["seeclickfix"] = {"portal_url": PORTAL, "organizations": [ORG]}
    with pytest.raises(ValidationError):
        HubConfig.model_validate(raw)


def test_config_needs_a_pinpoint_front_door():
    raw = raw_config()
    raw["frontdoor"]["member"] = "birchfield"
    with pytest.raises(ValidationError):
        HubConfig.model_validate(raw)
    raw = raw_config()
    raw["members"] = {"birchfield": scf_member()}
    raw["road_owners"] = {"S": {"agency": "state_dot"}}
    raw["frontdoor"]["member"] = None
    with pytest.raises(ValidationError):
        HubConfig.model_validate(raw)


@pytest.mark.parametrize("ua", ["ops@example.org", "https://example.org/bot", "Jane Doe www.example.org", ""])
def test_outbound_user_agent_carries_no_identity(ua):
    raw = raw_config()
    raw["outbound_user_agent"] = ua
    with pytest.raises(ValidationError):
        HubConfig.model_validate(raw)


# ---------------------------------------------------------------- categories
def test_categories_are_the_members_request_types_in_the_portal_shape(hub_client, scf):
    items = services(hub_client, BIRCH_CLEAR)
    scf_items = [s for s in items if s["service_code"].startswith("scf-")]
    ours = [t for t in fixture("scf_request_types.json")["request_types"] if t["organization"] == ORG]
    assert len(scf_items) == len(ours)  # the other organization's types are left out
    # The town's own first, then the county's it does not have (merge still works).
    assert items[:len(ours)] == scf_items
    assert {s["handled_by"]["id"] for s in items[len(ours):]} == {"lakemoor"}

    pothole = next(s for s in scf_items if s["service_name"] == "Pothole")
    tid = type_id("Pothole")
    assert pothole["service_code"] == f"scf-{tid}" and pothole["icon"] == "Construction"
    assert pothole["location_mode"] == "required" and pothole["handled_by"]["name"] == "Birchfield Borough"
    assert pothole["routing_mode"] == "external_form"
    assert pothole["routing_config"]["external_form"] == {
        "url_template": f"{PORTAL}/report/category/{tid}/location/{{lat}},{{lng}}",
        "open_url_template": f"{PORTAL}/report/category/{tid}/location/{{lat}},{{lng}}",
        "provider_name": "SeeClickFix"}

    blocked = next(s for s in scf_items if s["service_name"] == "Traffic Light Problem")
    assert blocked["routing_mode"] == "third_party"
    rc = blocked["routing_config"]
    assert rc["message"] == "Call Birchfield Borough." and rc["third_party_name"] == "Birchfield Borough"
    assert rc["contacts"][0]["phone"] == "555-0102"


def test_request_types_are_asked_at_the_rounded_spot_and_cached_a_day(hub_client, scf):
    services(hub_client, BIRCH_CLEAR)
    services(hub_client, (40.1838, -74.8191))  # rounds to the same spot
    calls = scf.calls("/api/v2/issues/new")
    assert len(calls) == 1
    assert dict(calls[0].url.params) == {"lat": "40.18", "lng": "-74.82"}
    hub_client.prov.types_cache.clock = lambda: 10 ** 9  # a day later
    services(hub_client, BIRCH_CLEAR)
    assert len(scf.calls("/api/v2/issues/new")) == 2


def test_a_rounded_spot_outside_the_member_is_moved_inside(hub_client, scf):
    services(hub_client, (40.1999, -74.8999))  # rounds to 40.2, -74.9: the corner of four towns
    lat, lng = (float(v) for v in (scf.calls("/api/v2/issues/new")[0].url.params[k] for k in ("lat", "lng")))
    assert 40.1 < lat < 40.2 and -74.9 < lng < -74.8


def test_outbound_calls_carry_the_product_user_agent_and_nothing_of_the_resident(hub_client, scf):
    hub_client.post(SUBMIT, json=report(BIRCH_CLEAR, f"scf-{type_id('Pothole')}"),
                    headers={"Cookie": "a=b", "Authorization": "Bearer x", "X-Forwarded-For": "6.6.6.6"})
    hub_client.get(PUBLIC)
    assert scf.requests
    for r in scf.requests:
        assert r.method == "GET"
        assert r.headers["user-agent"] == "regional-front-door/1.0"
        names = {k.lower() for k in r.headers}
        assert not names & {"cookie", "authorization", "x-forwarded-for", "x-api-key"}
        text = str(r.url) + r.content.decode(errors="ignore")
        assert "resident@example.com" not in text and "Deep hole" not in text and "Elm" not in text


def test_the_town_down_with_nothing_cached_is_a_502(hub_client, scf):
    scf.override = lambda r: httpx.Response(503)
    r = hub_client.get("/api/services/", params={"lat": BIRCH_CLEAR[0], "lng": BIRCH_CLEAR[1]})
    assert r.status_code == 502 and "Birchfield Borough" in r.json()["detail"]


# ---------------------------------------------------------------- routing
def road_check(c, point, code):
    r = c.post("/api/road-check", json={"service_code": code, "lat": point[0], "long": point[1]})
    assert r.status_code == 200, r.text
    return r.json()


def test_road_check_keeps_the_form_at_a_clear_spot_and_asks_no_pinpoint(hub_client, fake):
    code = f"scf-{type_id('Pothole')}"
    out = road_check(hub_client, BIRCH_CLEAR, code)
    assert out["blocked"] is False
    assert out["external_form"]["url_template"].startswith(f"{PORTAL}/report/category/{type_id('Pothole')}/")
    assert not [c for c in fake.calls if c[1] == "birchfield"]


def test_state_highway_redirects_a_seeclickfix_road_category(hub_client):
    out = road_check(hub_client, BIRCH_STATE_ROAD, f"scf-{type_id('Pothole')}")
    assert out["blocked"] is True and out["jurisdiction"] == "State Department of Transportation"
    assert out["external_form"] is None
    # Not a road category: stays on the town's form even on the highway.
    out = road_check(hub_client, BIRCH_STATE_ROAD, f"scf-{type_id('Missed Trash Pick-up')}")
    assert out["blocked"] is False and out["external_form"]


def test_county_road_goes_to_the_county_member_and_is_filed_there(hub_client, fake):
    code = f"scf-{type_id('Pothole')}"
    out = road_check(hub_client, BIRCH_COUNTY_ROAD, code)
    assert out["blocked"] is False and out["external_form"] is None
    r = hub_client.post(SUBMIT, json=report(BIRCH_COUNTY_ROAD, code))
    assert r.status_code == 201, r.text
    assert r.json()["handled_by"]["id"] == "lakemoor"
    sent = [json.loads(q.content) for q in fake.requests if q.url.path == "/api/open311/v2/requests.json"]
    assert [s["service_code"] for s in sent] == ["POTHOLE"]


def test_pinpoint_town_road_check_has_no_external_key(hub_client):
    r = hub_client.post("/api/road-check", json={"service_code": "POTHOLE", "lat": ALDER_CLEAR[0],
                                                 "long": ALDER_CLEAR[1]})
    assert "external_form" not in r.json()


def test_submit_is_refused_for_a_seeclickfix_category(hub_client, fake, scf):
    r = hub_client.post(SUBMIT, json=report(BIRCH_CLEAR, f"scf-{type_id('Pothole')}"))
    assert r.status_code == 409
    assert r.json()["detail"] == {"error": "external_form", "message": "Finish on Birchfield Borough's form."}
    assert not [q for q in fake.requests if q.method == "POST"]
    assert all(q.method == "GET" for q in scf.requests)


# ---------------------------------------------------------------- tracker
def scf_rows(c):
    r = c.get(PUBLIC)
    assert r.status_code == 200
    return [x for x in r.json() if x["service_request_id"].startswith("SCF-")]


def test_tracker_merges_the_members_requests_in_the_portal_shape(hub_client, scf):
    rows = scf_rows(hub_client)
    ids = {r["service_request_id"] for r in rows}
    assert "SCF-9000101" not in ids  # another organization's
    assert "SCF-9000102" not in ids  # this organization's, outside the member
    assert len(rows) == 11
    for r in rows:
        assert set(r) == LIST_KEYS
        assert r["agency_name"] == "Birchfield Borough" and r["service_code"].startswith("scf-")
        assert r["status"] in {"open", "in_progress", "closed"} and r["media_urls"] == []
        assert r["requested_datetime"].endswith("+00:00")
        assert r["external_url"].startswith("https://seeclickfix.com/issues/")
    by = {r["service_request_id"]: r for r in rows}
    assert by["SCF-9000005"]["status"] == "in_progress"   # Acknowledged
    assert by["SCF-9000103"]["status"] == "closed"        # Archived
    assert by["SCF-9000001"]["photo_count"] == 1 and by["SCF-9000003"]["photo_count"] == 0
    assert by["SCF-9000001"]["requested_datetime"] == "2026-11-25T12:47:14+00:00"
    text = json.dumps(rows)
    assert "J. Example" not in text and "Pat Example" not in text and "reporter" not in text

    call = scf.calls("/api/v2/issues")
    assert len(call) == 1
    assert dict(call[0].url.params) == {"min_lat": "40.1", "max_lat": "40.2", "min_lng": "-74.9",
                                        "max_lng": "-74.8", "per_page": "100", "sort": "created_at"}
    scf_rows(hub_client)
    assert len(scf.calls("/api/v2/issues")) == 1  # 10 minutes


def test_tracker_filters_apply_to_seeclickfix_rows(hub_client):
    r = hub_client.get(PUBLIC, params={"status": "in_progress"}).json()
    assert [x["service_request_id"] for x in r if x["service_request_id"].startswith("SCF-")] == ["SCF-9000005"]


def test_detail_comments_and_history(hub_client, scf):
    scf_rows(hub_client)
    d = hub_client.get(f"{PUBLIC}/SCF-9000001").json()
    assert set(d) == DETAIL_KEYS
    assert d["media_urls"] == ["/media/scf/9000001"]
    assert d["external_url"] == "https://seeclickfix.com/issues/9000001"
    assert d["assigned_to"] is None and d["assigned_department_name"] is None

    comments = hub_client.get(f"{PUBLIC}/SCF-9000001/comments").json()
    # Only the town's own words: no assignment notes, no residents' comments.
    assert [c["content"] for c in comments] == ["The issue that you submitted has been addressed. Thank you."]
    assert comments[0]["username"] == "Birchfield Borough" and comments[0]["author_type"] == "staff"
    assert set(comments[0]) == {"id", "author_type", "username", "content", "visibility", "created_at",
                                "updated_at"}

    log = hub_client.get(f"{PUBLIC}/SCF-9000001/audit-log").json()
    assert [(e["action"], e["old_value"], e["new_value"]) for e in log] == [
        ("submitted", None, "open"), ("status_change", "open", "closed"), ("status_change", "closed", "open")]
    assert log[1]["actor_type"] == "staff" and log[1]["actor_name"] is None
    # One issue fetch serves all three (5 minutes).
    assert len(scf.calls("/api/v2/issues/9000001")) == 1


def test_comment_posting_points_at_the_original(hub_client, scf):
    r = hub_client.post(f"{PUBLIC}/SCF-9000001/comments", json={"content": "Still there."})
    assert r.status_code == 409
    assert r.json()["detail"]["url"] == "https://seeclickfix.com/issues/9000001"
    assert all(q.method == "GET" for q in scf.requests)


def test_owner_of_an_unlisted_id_is_found_by_its_organization(hub_client, scf):
    # Not via the list: the issue itself is fetched and its organization matched.
    assert hub_client.get(f"{PUBLIC}/SCF-9000004").status_code == 200
    assert not scf.calls("/api/v2/issues")
    assert hub_client.get(f"{PUBLIC}/SCF-9000101").status_code == 404   # another organization
    assert hub_client.get(f"{PUBLIC}/SCF-9999999").status_code == 404   # none
    hub_client.get(f"{PUBLIC}/SCF-9999999")
    assert len(scf.calls("/api/v2/issues/9999999")) == 1  # a miss is remembered


def test_seeclickfix_ids_never_fan_out_to_the_pinpoints(hub_client, fake):
    hub_client.get(f"{PUBLIC}/SCF-9999999")
    assert not [c for c in fake.calls if "/tokens/" in c[2]]


# ---------------------------------------------------------------- caching and back-off
def test_429_serves_stale_and_backs_off(hub_client, scf):
    clock = [1000.0]
    prov = hub_client.prov
    prov.clock = lambda: clock[0]
    for cache in (prov.types_cache, prov.issues_cache, prov.detail_cache, prov.media_cache):
        cache.clock = prov.clock
    assert len(scf_rows(hub_client)) == 11
    clock[0] += 601  # the list is stale now
    scf.override = lambda r: httpx.Response(429, headers={"Retry-After": "120"})
    assert len(scf_rows(hub_client)) == 11  # the stale copy
    assert len(scf.calls("/api/v2/issues")) == 2
    clock[0] += 60
    scf_rows(hub_client)
    assert len(scf.calls("/api/v2/issues")) == 2  # still backing off: nothing asked
    scf.override = None
    clock[0] += 61
    scf_rows(hub_client)
    assert len(scf.calls("/api/v2/issues")) == 3


def test_5xx_without_retry_after_backs_off_the_default(hub_client, scf):
    prov = hub_client.prov
    scf.override = lambda r: httpx.Response(502)
    assert scf_rows(hub_client) == []  # nothing cached: left out, the rest still listed
    assert prov.backoff_until - prov.clock() == pytest.approx(BACKOFF_DEFAULT, abs=2)


# ---------------------------------------------------------------- photos
def test_photo_is_served_by_the_hub_after_the_redirect(hub_client, scf):
    scf_rows(hub_client)
    r = hub_client.get("/media/scf/9000001")
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    hub_client.get("/media/scf/9000001")
    assert len([q for q in scf.requests if q.url.host == "storage.example.net"]) == 1  # cached
    assert hub_client.get("/media/scf/9000003").status_code == 404   # no photo
    assert hub_client.get("/media/scf/9000101").status_code == 404   # not a member's
    assert hub_client.get("/media/other/9000001").status_code == 404
    assert hub_client.get("/media/scf/abc").status_code == 404


def test_photo_that_is_not_an_image_or_too_big_is_refused(hub_client, scf):
    scf_rows(hub_client)
    scf.override = lambda r: (httpx.Response(200, content=b"<html>")
                              if r.url.host == "storage.example.net" else None)
    assert hub_client.get("/media/scf/9000001").status_code == 404
    scf.override = lambda r: (httpx.Response(200, content=PNG + b"\0" * (3 * 1024 * 1024))
                              if r.url.host == "storage.example.net" else None)
    assert hub_client.get("/media/scf/9000002").status_code == 404


def test_photo_redirect_to_plain_http_is_not_followed(hub_client, scf):
    scf_rows(hub_client)
    scf.override = lambda r: (httpx.Response(302, headers={"location": "http://storage.example.net/p.jpg"})
                              if r.url.path.startswith("/files/") else None)
    assert hub_client.get("/media/scf/9000001").status_code == 404
    assert not [q for q in scf.requests if q.url.host == "storage.example.net"]


# ---------------------------------------------------------------- headers
def test_csp_frames_seeclickfix_only_when_a_member_uses_it(hub_client, client):
    csp = hub_client.get("/api/map-layers/").headers["content-security-policy"]
    assert "frame-src 'self' https://seeclickfix.com" in csp
    assert "frame-ancestors 'none'" in csp and "img-src 'self' data: blob: " in csp
    assert "seeclickfix" not in csp.split("frame-src")[0]
    plain = client.get("/api/map-layers/").headers["content-security-policy"]
    assert "frame-src" not in plain
    assert build_csp("esri") == build_csp("esri", None, [])


# ---------------------------------------------------------------- pinpoint-only parts skip it
def test_pinpoint_only_parts_skip_the_seeclickfix_member(hub_client, fake):
    hub = hub_client.hub
    import asyncio

    async def run():
        await hub.pinpoint.probe_all()
        assert (await hub.pinpoint.shared_requests("birchfield"))["state"] == "not_shared"
        assert (await hub.pinpoint.transfer_status("birchfield"))["state"] == "unavailable"
        assert await hub.pinpoint.probe_owner("REQ-20261110-NONE0001") is None

    asyncio.run(run())
    assert not [c for c in fake.calls if c[1] == "birchfield"]
    ov = hub_client.get("/api/overview").json()
    assert "birchfield" not in {m["id"] for m in ov["members"]}
    assert hub_client.get("/api/services/birchfield").status_code == 404


def test_health_names_the_provider(fake, scf, tmp_path, web_dir):
    cfg = make_cfg()
    app = create_app(cfg, keys={mid: "k" for mid in cfg.pinpoint_members()}, db_path=str(tmp_path / "h.db"),
                     transport=httpx.MockTransport(fake.handler),
                     provider_transport=httpx.MockTransport(scf.handler), web_dir=web_dir)
    with TestClient(app, client=("127.0.0.1", 5555)) as c:
        h = c.get("/health").json()
    from app import __version__
    assert h["version"] == __version__
    assert h["members"]["birchfield"]["provider"] == "seeclickfix"
    assert "key_configured" not in h["members"]["birchfield"]


def test_transfers_never_target_the_seeclickfix_member(fake, scf, tmp_path, web_dir):
    import hashlib
    cfg = make_cfg()
    cfg.members["alder"].link_token_hash = hashlib.sha256(b"lt_alder_token").hexdigest()
    fake.transfer_status.update({m: {"accepts_transfers": True} for m in cfg.members})
    app = create_app(cfg, keys={mid: "k" for mid in cfg.pinpoint_members()}, db_path=str(tmp_path / "h.db"),
                     transport=httpx.MockTransport(fake.handler),
                     provider_transport=httpx.MockTransport(scf.handler), web_dir=web_dir)
    auth = {"Authorization": "Bearer lt_alder_token"}
    with TestClient(app) as c:
        targets = {t["id"] for t in c.get("/api/transfer/targets", headers=auth).json()}
        assert targets == {"lakemoor", "dunmore"}
        assert c.get("/api/transfer/targets/birchfield/services", headers=auth).status_code == 404
        r = c.post("/api/transfer", headers=auth, json={
            "target": "birchfield", "service_code": "scf-1", "description": "Moved.", "from_request_id": "REQ-1"})
        assert r.status_code == 404
    assert not scf.requests


def test_console_answer_with_a_seeclickfix_member(tmp_path):
    from app.console_source import ConsoleSource
    from test_console_source import URL, TOKEN, answer

    body = answer()
    body["config"]["members"]["birchfield"] = scf_member()
    local = tmp_path / "config.json"
    local.write_text(json.dumps({"geodata": {
        "municipalities_path": str(HUB / "example" / "municipalities.geojson"),
        "roads_path": str(HUB / "example" / "roads.geojson")}}))
    src = ConsoleSource(URL, TOKEN, cache_path=str(tmp_path / "c.json"), local_path=str(local),
                        transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    snap = src.parse(copy.deepcopy(body))
    assert snap.cfg.members["birchfield"].provider == "seeclickfix"
    assert set(snap.keys) == {"lakemoor", "alder", "dunmore"}
