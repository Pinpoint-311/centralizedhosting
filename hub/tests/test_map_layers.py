"""The pin's town's resident-visible map layers on the front door's report form.

Only once a pin has resolved to a member town and a category is chosen; only
that town's layers for that category; polygon outlines per viewport at
parcel zoom; a picked asset travels to the filing town as its own ids.
"""
import json

import httpx
import pytest

from conftest import ALDER_CLEAR, BIRCH_STATE_ROAD, CEDAR_CLEAR, OUTSIDE_TOWNS, fixture
from test_portal_api import BROWSER, SUBMIT, filed, portal, report  # noqa: F401  (fixture)

from app import layers as L
from app.ratelimit import bucket_for

TOWN_CODE = fixture("town_services.json")[0]["service_code"]
ALDER_SLOT, BIRCH_SLOT = 2, 3  # config order: lakemoor, alder, birchfield, dunmore


def hid(slot, lid):
    return slot * L.ID_BASE + lid


def point_layer(lid, name, codes=(), features=None, **kw):
    return {"id": lid, "name": name, "description": None, "layer_type": "point",
            "fill_color": "#f59e0b", "stroke_color": "#b45309", "fill_opacity": 0.3, "stroke_width": 2,
            "show_on_resident_portal": True, "visible_on_map": True, "routing_mode": "log",
            "service_codes": list(codes), "resident_service_codes": [], "routing_config": None,
            "feature_storage": "inline", "is_active": True, "created_at": None, "updated_at": None,
            "geojson": {"type": "FeatureCollection", "features": features or []}, **kw}


def pt(asset_id, lat, lng, **props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lng, lat]},
            "properties": {"asset_id": asset_id, "asset_type": "streetlight", **props}}


def table_layer(lid, name, resident_codes=(), **kw):
    return {**point_layer(lid, name, layer_type="polygon"), "feature_storage": "table",
            "resident_service_codes": list(resident_codes), **kw}


ALDER_LIGHTS = point_layer(5, "Streetlights", features=[
    pt("SL-1", ALDER_CLEAR[0], ALDER_CLEAR[1], pole="wood"),
    pt("SL-2", ALDER_CLEAR[0] + 0.01, ALDER_CLEAR[1]),  # ~1.1 km away
    {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
     "properties": {"asset_id": "poly"}},
])
ALDER_PARCELS = table_layer(7, "Parcels", staff_properties=["OWNER"], feature_count=12000,
                            geojson={"type": "FeatureCollection", "features": [{"type": "Feature"}]})


def alder_layers():
    return [
        ALDER_LIGHTS,
        point_layer(6, "Hydrants", codes=["SOMETHING_ELSE"], features=[pt("H-1", *ALDER_CLEAR)]),
        ALDER_PARCELS,
        table_layer(8, "Flood zones", resident_codes=["SOMETHING_ELSE"]),
        point_layer(9, "Staff only", show_on_resident_portal=False, features=[pt("X", *ALDER_CLEAR)]),
        point_layer(10, "Hidden on map", visible_on_map=False, features=[pt("Y", *ALDER_CLEAR)]),
    ]


@pytest.fixture
def towns(fake):
    fake.map_layers["alder"] = alder_layers()
    fake.map_layers["birchfield"] = [point_layer(5, "Streetlights", features=[pt("SL-1", *ALDER_CLEAR)])]
    return fake


def layer_calls(fake, host=None):
    return [c for c in fake.calls if c[2].startswith("/api/map-layers/") and (host is None or c[1] == host)]


def get_layers(client, point, code=TOWN_CODE):
    r = client.get("/api/map-layers/", params={"lat": point[0], "lng": point[1], "service_code": code})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- the list
def test_nothing_before_the_town_and_category_are_known(portal, towns):
    assert portal.get("/api/map-layers/").json() == []
    assert portal.get("/api/map-layers/", params={"lat": ALDER_CLEAR[0], "lng": ALDER_CLEAR[1]}).json() == []
    assert layer_calls(towns) == []


def test_only_the_pins_towns_layers_for_the_category(portal, towns):
    got = get_layers(portal, ALDER_CLEAR)
    assert [(lay["id"], lay["name"]) for lay in got] == [(hid(ALDER_SLOT, 5), "Streetlights"),
                                                          (hid(ALDER_SLOT, 7), "Parcels")]
    assert {lay["agency_name"] for lay in got} == {"Alder Township"}
    assert {lay["agency_id"] for lay in got} == {"alder"}
    # Only the pin's town was asked; no other member's layers.
    assert {c[1] for c in layer_calls(towns)} == {"alder"}


def test_category_filter_mirrors_the_towns_portal(portal, towns):
    got = get_layers(portal, ALDER_CLEAR, code="SOMETHING_ELSE")
    names = sorted(lay["name"] for lay in got)
    # Hydrants (service_codes) and flood zones (resident_service_codes) are
    # attached to it; the unscoped streetlights and parcels apply everywhere.
    assert names == ["Flood zones", "Hydrants", "Parcels", "Streetlights"]


def test_visibility_and_fields(portal, towns):
    got = {lay["name"]: lay for lay in get_layers(portal, ALDER_CLEAR)}
    assert "Staff only" not in got and "Hidden on map" not in got
    lights, parcels = got["Streetlights"], got["Parcels"]
    # Point features only; nothing past what the town's public list carries.
    assert [f["properties"]["asset_id"] for f in lights["geojson"]["features"]] == ["SL-1", "SL-2"]
    assert parcels["geojson"] == {"type": "FeatureCollection", "features": []}
    for lay in got.values():
        assert "staff_properties" not in lay and "feature_count" not in lay and "routing_config" not in lay
        assert set(lay) <= set(L._FIELDS) | {"id", "is_active", "show_on_resident_portal", "feature_storage",
                                             "geojson", "agency_id", "agency_name"}


@pytest.mark.parametrize("point", [CEDAR_CLEAR, OUTSIDE_TOWNS])
def test_non_member_and_outside_get_nothing(portal, towns, point):
    assert get_layers(portal, point) == []
    assert layer_calls(towns) == []


def test_a_town_on_another_system_contributes_nothing(cfg, portal, towns):
    cfg.members["alder"].provider = "seeclickfix"  # read per request
    assert get_layers(portal, ALDER_CLEAR) == []
    assert layer_calls(towns) == []


def test_town_down_or_odd_answers_give_no_layers(portal, towns):
    towns.map_layers["alder"] = lambda req: httpx.Response(500)
    assert get_layers(portal, ALDER_CLEAR) == []
    portal.hub.layers.lists.clear()
    towns.map_layers["alder"] = lambda req: httpx.Response(200, text="<html>", headers={"content-type": "text/html"})
    assert get_layers(portal, ALDER_CLEAR) == []


def test_oversized_point_layer_is_sent_empty_not_cut(portal, towns):
    many = [pt(f"A{i}", ALDER_CLEAR[0], ALDER_CLEAR[1]) for i in range(L.MAX_POINTS + 1)]
    towns.map_layers["alder"] = [point_layer(5, "Streetlights", features=many)]
    [lay] = get_layers(portal, ALDER_CLEAR)
    assert lay["geojson"]["features"] == []


def test_list_is_cached(portal, towns):
    get_layers(portal, ALDER_CLEAR)
    get_layers(portal, ALDER_CLEAR, code="SOMETHING_ELSE")
    assert len(layer_calls(towns, "alder")) == 1


# ---------------------------------------------------------------- outlines
ALDER_BOX = "-74.985000,40.175000,-74.975000,40.185000"


def outlines(client, layer_id, bbox=ALDER_BOX, zoom=16, **headers):
    return client.get(f"/api/map-layers/{layer_id}/public-outlines", params={"bbox": bbox, "zoom": zoom},
                      headers=headers)


def square(x, y, d=0.001):
    return {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}


@pytest.fixture
def alder_outlines(towns):
    seen = []

    def answer(request, lid):
        seen.append((lid, dict(request.url.params)))
        return httpx.Response(200, json={"type": "FeatureCollection", "zoom_in": False, "limit": 1500, "features": [
            {"type": "Feature", "properties": {"PIN": "1-2-3", "OWNER": "x"}, "id": 99,
             "geometry": square(-74.98, 40.18)},
            {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [0, 0]}},
        ]})

    towns.outlines["alder"] = answer
    return seen


def test_outlines_relayed_to_the_owning_town_geometry_only(portal, towns, alder_outlines):
    r = outlines(portal, hid(ALDER_SLOT, 7))
    assert r.status_code == 200
    body = r.json()
    assert body["zoom_in"] is False
    assert body["features"] == [{"type": "Feature", "properties": {}, "geometry": square(-74.98, 40.18)}]
    assert alder_outlines == [(7, {"bbox": ALDER_BOX, "zoom": "16"})]
    # Short cache: the same view is not asked again.
    outlines(portal, hid(ALDER_SLOT, 7))
    assert len(alder_outlines) == 1


def test_zoomed_out_or_wide_views_are_never_relayed(portal, towns, alder_outlines):
    assert outlines(portal, hid(ALDER_SLOT, 7), zoom=14).json()["zoom_in"] is True
    wide = "-75.000000,40.100000,-74.700000,40.300000"
    assert outlines(portal, hid(ALDER_SLOT, 7), bbox=wide, zoom=16).json()["zoom_in"] is True
    assert alder_outlines == []


def test_bbox_validation(portal, towns, alder_outlines):
    for bad in ("1,2,3", "a,b,c,d", "-74.97,40.18,-74.98,40.19", "nan,40,-74,41", "-200,40,-74,41"):
        assert outlines(portal, hid(ALDER_SLOT, 7), bbox=bad).status_code == 400, bad
    # A view that does not touch the layer's town: nothing, and no call.
    birch_box = "-74.860000,40.170000,-74.850000,40.180000"
    r = outlines(portal, hid(ALDER_SLOT, 7), bbox=birch_box)
    assert r.status_code == 200 and r.json()["features"] == []
    assert alder_outlines == []


def test_unknown_or_non_table_layers_are_404(portal, towns, alder_outlines):
    for layer_id in (7, hid(ALDER_SLOT, 5), hid(ALDER_SLOT, 9), hid(ALDER_SLOT, 404), hid(42, 7), 0):
        assert outlines(portal, layer_id).status_code == 404, layer_id
    assert alder_outlines == []


def test_outline_relay_sends_no_browser_credentials_and_keeps_no_cookies(portal, towns, alder_outlines):
    towns.map_layers["alder"] = lambda req: httpx.Response(
        200, json=alder_layers(), headers={"set-cookie": "session=town; Path=/"})
    outlines(portal, hid(ALDER_SLOT, 7), **BROWSER)
    reqs = [q for q in towns.requests if q.url.path.startswith("/api/map-layers/")]
    assert len(reqs) == 2
    for q in reqs:
        names = {k.lower() for k in q.headers}
        assert "cookie" not in names and "authorization" not in names and "x-api-key" not in names
        assert "key-alder" not in str(q.url)
    # The resident's address, once, for the town's per-caller limit.
    assert reqs[1].headers["x-forwarded-for"] == "203.0.113.9"


def test_outline_relay_timeouts_and_size_cap(portal, towns):
    t = portal.hub.layers.client.timeout
    assert t.connect <= 3.0 and t.read <= 6.0

    def slow(request, lid):
        raise httpx.ReadTimeout("slow", request=request)

    towns.outlines["alder"] = slow
    assert outlines(portal, hid(ALDER_SLOT, 7)).status_code == 502

    big = b'{"type":"FeatureCollection","features":[' + b" " * (L.OUTLINE_MAX_BYTES + 10) + b"]}"
    towns.outlines["alder"] = lambda request, lid: httpx.Response(
        200, content=big, headers={"content-type": "application/json"})
    assert outlines(portal, hid(ALDER_SLOT, 7)).status_code == 502

    async def chunks():  # no Content-Length: the cap is counted while reading
        yield b'{"type":"FeatureCollection","features":['
        for _ in range(20):
            yield b" " * (L.OUTLINE_MAX_BYTES // 10)
        yield b"]}"

    towns.outlines["alder"] = lambda request, lid: httpx.Response(
        200, content=chunks(), headers={"content-type": "application/json"})
    assert outlines(portal, hid(ALDER_SLOT, 7), bbox="-74.986000,40.175000,-74.975000,40.185000").status_code == 502


def test_list_size_cap(portal, towns):
    pad = "x" * (L.LIST_MAX_BYTES + 1)
    towns.map_layers["alder"] = [point_layer(5, "Streetlights", description=pad)]
    assert get_layers(portal, ALDER_CLEAR) == []


def test_layer_routes_have_their_own_rate_bucket():
    assert bucket_for("GET", "/api/map-layers/20000007/public-outlines") == "layers"
    assert bucket_for("GET", "/api/map-layers/") == "layers"


# ---------------------------------------------------------------- matched_asset
def picked(asset_id="SL-1", layer_name="Streetlights", layer_id=0, **kw):
    return {"layer_name": layer_name, "layer_id": layer_id, "asset_id": asset_id,
            "asset_type": "streetlight", "properties": {"asset_id": asset_id, "note": "browser copy"},
            "distance_meters": 0, **kw}


def filed_payload(portal, towns, **body):
    r = portal.post(SUBMIT, json=report(ALDER_CLEAR, TOWN_CODE, **body))
    assert r.status_code == 201, r.text
    [(host, payload)] = filed(towns)
    assert host == "alder"
    return payload


def test_picked_asset_goes_to_the_town_as_its_own_ids(portal, towns):
    payload = filed_payload(portal, towns, matched_asset=picked())
    assert payload["matched_asset_layer_id"] == "5"
    assert payload["matched_asset_id"] == "SL-1"
    # Plain GeoReport fields only: the browser's copy of the asset never travels.
    assert "matched_asset" not in payload and "browser copy" not in json.dumps(payload)


def test_hub_layer_id_is_unwrapped(portal, towns):
    payload = filed_payload(portal, towns, matched_asset=picked(layer_id=hid(ALDER_SLOT, 5), layer_name=None))
    assert payload["matched_asset_layer_id"] == "5"


@pytest.mark.parametrize("asset", [
    picked(layer_id=hid(BIRCH_SLOT, 5)),       # another member's layer
    picked(asset_id="SL-2"),                   # the town's, but ~1 km from the spot
    picked(asset_id="nope"),                   # not in the layer
    picked(layer_name="Staff only", asset_id="X"),  # not shown to residents
    picked(layer_name="Elsewhere"),
    picked(asset_id=""),
    "SL-1",
    {"asset_id": "SL-1"},
])
def test_asset_not_the_filing_towns_is_dropped_report_still_filed(portal, towns, asset):
    payload = filed_payload(portal, towns, matched_asset=asset)
    assert "matched_asset_layer_id" not in payload and "matched_asset_id" not in payload


def test_asset_dropped_when_the_category_collects_no_location(portal, towns):
    town = fixture("town_services.json")
    town[0] = {**town[0], "location_mode": "hidden"}
    towns.portal_services["alder"] = town
    payload = filed_payload(portal, towns, matched_asset=picked())
    assert "matched_asset_id" not in payload


def test_asset_dropped_when_the_report_goes_to_another_member(portal, towns):
    """A state-road spot in another town: the alder layer's asset is not that town's."""
    towns.map_layers["birchfield"] = []
    r = portal.post(SUBMIT, json=report(BIRCH_STATE_ROAD, TOWN_CODE, matched_asset=picked()))
    for host, payload in filed(towns):
        assert "matched_asset_id" not in payload, host
    assert r.status_code in (201, 409)
