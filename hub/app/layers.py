"""The resident-visible map layers of the town a pin falls in.

Only on the report form: once the pin has resolved to a member town and a
category is chosen, the portal asks for
`GET /api/map-layers/?lat=&lng=&service_code=` and gets that one town's
layers for that category, from the ones its own portal shows residents (the
town's public `GET /api/map-layers/`, which lists only active layers with
"show on resident portal" on). No other member's, no county-wide union.

- Point (asset) layers come inline, as on the town's portal, so "Select this
  ..." works; only Point features are kept, and a layer past MAX_POINTS is
  sent without features rather than as an arbitrary subset.
- Table-backed polygon layers (parcels, zones) come without features; the
  portal asks `GET /api/map-layers/{id}/public-outlines?bbox=&zoom=` per
  viewport, relayed to the owning town only at zoom >= MIN_ZOOM and for a
  bbox no larger than MAX_SPAN_DEG that touches the town.

Layer ids are re-numbered `slot * ID_BASE + town id` (slot: the member's
place in the config), so the portal still sees opaque integers and a feature
request names its town without any state. Every call goes to a configured
Pinpoint member's base_url only, with a short timeout, a byte cap, a short
cache, and no cookie, Authorization or key from anyone.
"""
from __future__ import annotations

import json
import logging
import math
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .pinpoint import USER_AGENT, TTLCache, UpstreamError

log = logging.getLogger("hub.layers")

MIN_ZOOM = 15  # the town's own minimum for viewport outlines (gis_layers.MIN_BBOX_ZOOM)
ID_BASE = 10_000_000
# About a 4K-wide screen at zoom 15 plus the quarter-screen margin the
# portal asks for; anything wider is a zoomed-out map.
MAX_SPAN_DEG = 0.25
LIST_TTL = 120.0
OUTLINE_TTL = 60.0
LIST_MAX_BYTES = 4 * 1024 * 1024
OUTLINE_MAX_BYTES = 1024 * 1024
MAX_LAYERS = 50
MAX_POINTS = 5000
MAX_OUTLINES = 1500  # the town's per-request cap (gis_layers.MAX_BBOX_FEATURES)
TIMEOUT = httpx.Timeout(6.0, connect=3.0)

# The public layer fields the portal reads; anything else the town sends is dropped.
_FIELDS = ("name", "description", "layer_type", "fill_color", "stroke_color", "fill_opacity",
           "stroke_width", "visible_on_map", "service_codes", "resident_service_codes")
_POLYGONS = {"Polygon", "MultiPolygon"}


class _NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):  # never keep a town's cookie, so none is ever sent
        return False


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _point(geom) -> bool:
    c = geom.get("coordinates") if isinstance(geom, dict) else None
    return (isinstance(geom, dict) and geom.get("type") == "Point" and isinstance(c, list) and len(c) >= 2
            and _num(c[0]) and _num(c[1]) and -180 <= c[0] <= 180 and -90 <= c[1] <= 90)


def _str_list(v) -> List[str]:
    return [str(x)[:50] for x in v[:200] if isinstance(x, str)] if isinstance(v, list) else []


def asset_id_of(feature: Dict[str, Any]) -> str:
    """The id the portal sends for a picked asset (asset_id, else id), as the town reads it."""
    props = feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
    value = props.get("asset_id") or props.get("id") or feature.get("id")
    return str(value).strip() if value not in (None, "") else ""


def parse_bbox(raw: str) -> Optional[Tuple[float, float, float, float]]:
    try:
        w, s, e, n = (float(v) for v in str(raw).split(","))
    except ValueError:
        return None
    if not all(math.isfinite(v) for v in (w, s, e, n)):
        return None
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        return None
    return w, s, e, n


class MemberLayers:
    def __init__(self, cfg, geo, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.cfg = cfg
        self.geo = geo
        self.slots = {mid: i + 1 for i, mid in enumerate(cfg.members)}
        self.by_slot = {i: mid for mid, i in self.slots.items()}
        self.client = httpx.AsyncClient(
            timeout=TIMEOUT, transport=transport, follow_redirects=False,
            cookies=CookieJar(policy=_NoCookies()),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        self.lists = TTLCache(LIST_TTL, size=64)
        self.outline_cache = TTLCache(OUTLINE_TTL, size=512)

    async def aclose(self) -> None:
        await self.client.aclose()

    # -- ids ---------------------------------------------------------------
    def encode(self, mid: str, layer_id: int) -> int:
        return self.slots[mid] * ID_BASE + layer_id

    def decode(self, hub_id: int) -> Optional[Tuple[str, int]]:
        if not isinstance(hub_id, int) or isinstance(hub_id, bool) or hub_id <= 0:
            return None
        mid = self.by_slot.get(hub_id // ID_BASE)
        lid = hub_id % ID_BASE
        if mid is None or lid <= 0 or not self.cfg.members[mid].is_pinpoint:
            return None
        return mid, lid

    # -- upstream ----------------------------------------------------------
    async def _get_json(self, mid: str, path: str, cap: int, params: Optional[dict] = None,
                        client_ip: Optional[str] = None) -> Any:
        """A public GET on a configured Pinpoint member, read up to `cap` bytes."""
        m = self.cfg.members.get(mid)
        if m is None or not m.is_pinpoint or not m.base_url:
            raise UpstreamError("unavailable")
        headers = {"X-Forwarded-For": client_ip} if client_ip else None
        try:
            async with self.client.stream("GET", m.base_url + path, params=params, headers=headers) as resp:
                if resp.status_code == 404:
                    raise UpstreamError("not_found", 404)
                if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("application/json"):
                    raise UpstreamError("bad_response", resp.status_code)
                declared = resp.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > cap:
                    raise UpstreamError("bad_response", 413)
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf += chunk
                    if len(buf) > cap:
                        log.warning("layer answer over the size cap", extra={"member": mid, "path": path})
                        raise UpstreamError("bad_response", 413)
        except httpx.HTTPError as exc:
            log.warning("member layers unreachable", extra={"member": mid, "error": type(exc).__name__})
            raise UpstreamError("unavailable")
        try:
            return json.loads(bytes(buf))
        except ValueError:
            raise UpstreamError("bad_response")

    # -- the list ----------------------------------------------------------
    def _clean(self, raw: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        lid = raw.get("id")
        if not isinstance(lid, int) or isinstance(lid, bool) or not 0 < lid < ID_BASE:
            return None
        # The town's public list already holds only these; re-checked all the same.
        if raw.get("is_active") is False or raw.get("show_on_resident_portal") is not True:
            return None
        if not isinstance(raw.get("name"), str) or not raw["name"].strip():
            return None
        out: Dict[str, Any] = {"id": lid, "is_active": True, "show_on_resident_portal": True}
        for k in _FIELDS:
            v = raw.get(k)
            if k in ("service_codes", "resident_service_codes"):
                out[k] = _str_list(v)
            elif k in ("fill_opacity", "stroke_width"):
                out[k] = v if _num(v) else None
            elif k == "visible_on_map":
                out[k] = v is not False
            else:
                out[k] = str(v)[:300] if isinstance(v, str) else None
        out["name"] = raw["name"].strip()[:100]
        table = raw.get("feature_storage") == "table"
        out["feature_storage"] = "table" if table else "inline"
        features: List[Dict[str, Any]] = []
        gj = raw.get("geojson") if isinstance(raw.get("geojson"), dict) else {}
        if not table and isinstance(gj.get("features"), list):
            for f in gj["features"]:
                if isinstance(f, dict) and _point(f.get("geometry")):
                    props = f.get("properties") if isinstance(f.get("properties"), dict) else {}
                    feat = {"type": "Feature", "geometry": {"type": "Point", "coordinates": f["geometry"]["coordinates"][:2]},
                            "properties": props}
                    if f.get("id") is not None:
                        feat["id"] = f["id"]
                    features.append(feat)
            if len(features) > MAX_POINTS:
                log.warning("point layer too large for the front door", extra={"layer": lid})
                features = []
        out["geojson"] = {"type": "FeatureCollection", "features": features}
        return out

    async def town_layers(self, mid: str) -> List[Dict[str, Any]]:
        """The member's resident-visible layers (town ids), cached; [] when it has none or is down."""
        m = self.cfg.members.get(mid)
        if m is None or not m.is_pinpoint:
            return []

        async def fetch():
            body = await self._get_json(mid, "/api/map-layers/", LIST_MAX_BYTES)
            if not isinstance(body, list):
                raise UpstreamError("bad_response")
            return [c for c in (self._clean(r) for r in body[:MAX_LAYERS]) if c is not None]

        try:
            return await self.lists.get(mid, fetch)
        except UpstreamError:
            stale = self.lists.stale(mid)
            return stale if stale is not None else []

    async def for_member(self, mid: str, service_code: str) -> List[Dict[str, Any]]:
        """The member's layers for one category as the portal gets them: hub
        ids, labelled with the town. Filtered as the town's own portal does:
        point layers by service_codes (the form's asset pucks), table-backed
        polygon layers by resident_service_codes (the outlines); empty means
        every category; a layer hidden from the map is never drawn."""
        name = self.cfg.members[mid].display_name
        out = []
        for layer in await self.town_layers(mid):
            if not layer["visible_on_map"]:
                continue
            codes = layer["resident_service_codes" if layer["feature_storage"] == "table" else "service_codes"]
            if codes and service_code not in codes:
                continue
            out.append({**layer, "id": self.encode(mid, layer["id"]), "agency_id": mid, "agency_name": name})
        return out

    # -- viewport outlines -------------------------------------------------
    def _touches_town(self, mid: str, box: Tuple[float, float, float, float]) -> bool:
        minx, miny, maxx, maxy = self.cfg.county.bbox
        w, s, e, n = box
        if e < minx or w > maxx or n < miny or s > maxy:
            return False
        area = self.geo.area_of(self.cfg.members[mid].municipality)
        if area is None:  # the county member, or a town missing from the geodata
            return True
        from shapely.geometry import box as shp_box
        return bool(area.intersects(shp_box(w, s, e, n)))

    async def outlines(self, hub_id: int, bbox: str, zoom: float,
                       client_ip: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
        """(status, body): geometry-only shapes, as the town's public-outlines answers."""
        empty = {"type": "FeatureCollection", "features": [], "zoom_in": False, "limit": MAX_OUTLINES}
        found = self.decode(hub_id)
        if found is None:
            return 404, {"detail": "Layer not found"}
        mid, lid = found
        if not any(layer["id"] == lid and layer["feature_storage"] == "table"
                   for layer in await self.town_layers(mid)):
            return 404, {"detail": "Layer not found"}
        box = parse_bbox(bbox)
        if box is None:
            return 400, {"detail": "bbox must be west,south,east,north in degrees."}
        w, s, e, n = box
        if zoom < MIN_ZOOM or e - w > MAX_SPAN_DEG or n - s > MAX_SPAN_DEG:
            return 200, {**empty, "zoom_in": True}
        if not self._touches_town(mid, box):
            return 200, empty
        z = int(math.floor(zoom))
        key_box = ",".join(f"{v:.6f}" for v in box)

        async def fetch():
            body = await self._get_json(mid, f"/api/map-layers/{lid}/public-outlines", OUTLINE_MAX_BYTES,
                                        params={"bbox": key_box, "zoom": str(z)}, client_ip=client_ip)
            if not isinstance(body, dict) or not isinstance(body.get("features"), list):
                raise UpstreamError("bad_response")
            feats = []
            for f in body["features"][:MAX_OUTLINES]:
                g = f.get("geometry") if isinstance(f, dict) else None
                if isinstance(g, dict) and g.get("type") in _POLYGONS and isinstance(g.get("coordinates"), list):
                    feats.append({"type": "Feature", "properties": {},
                                  "geometry": {"type": g["type"], "coordinates": g["coordinates"]}})
            return {**empty, "features": feats, "zoom_in": body.get("zoom_in") is True}

        try:
            return 200, await self.outline_cache.get((mid, lid, key_box, z), fetch)
        except UpstreamError as exc:
            if exc.kind == "not_found":
                return 404, {"detail": "Layer not found"}
            return 502, {"detail": f"{self.cfg.members[mid].display_name} is not responding. Please try again in a few minutes."}

    # -- a picked asset ----------------------------------------------------
    async def verify_asset(self, mid: str, claimed: Any, lat: float, lng: float,
                           max_m: float = 250.0) -> Optional[Dict[str, Any]]:
        """The town's own layer id and asset id for a resident's pick, or None.

        Only an asset in one of `mid`'s resident-visible point layers, near the
        report's spot. The portal names the layer (it sends layer_id 0); a hub
        id, when sent, must decode to `mid`.
        """
        if not isinstance(claimed, dict):
            return None
        asset_id = str(claimed.get("asset_id") or "").strip()
        if not asset_id or len(asset_id) > 200:
            return None
        want_lid = None
        hid = claimed.get("layer_id")
        if isinstance(hid, int) and not isinstance(hid, bool) and hid > 0:
            found = self.decode(hid)
            if found is None or found[0] != mid:
                return None
            want_lid = found[1]
        name = claimed.get("layer_name").strip() if isinstance(claimed.get("layer_name"), str) else ""
        if want_lid is None and not name:
            return None
        for layer in await self.town_layers(mid):
            if want_lid is not None and layer["id"] != want_lid:
                continue
            if want_lid is None and layer["name"] != name[:100]:
                continue
            for f in layer["geojson"]["features"]:
                if asset_id_of(f) != asset_id:
                    continue
                x, y = f["geometry"]["coordinates"][:2]
                if _metres(lat, lng, y, x) > max_m:
                    return None
                return {"layer_id": layer["id"], "layer_name": layer["name"], "asset_id": asset_id}
        return None


def _metres(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))
