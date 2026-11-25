"""Members whose town takes reports in SeeClickFix, read from its public API v2.

Read-only. The hub shows the town's categories at a spot and its public
requests in the portal's own shapes; the resident files on SeeClickFix's own
form, embedded as the last step (guest filing there needs a reCAPTCHA only
their page can produce, so the hub never files).

- categories at a point: GET /issues/new?lat=&lng=, the member's organizations
  only; cached 24 h per (member, point rounded to 2 decimals). The query is
  made at that rounded point (inside the member's outline), never the pin.
- public requests: one GET /issues bounding-box query per member (its outline's
  box, newest 100), kept when the organization is the member's and the point is
  inside its outline; cached 10 minutes.
- one request (with comments): GET /issues/{id}?details=true, cached 5 minutes.
- photos: fetched once through the hub (/media/scf/<id>), size-capped and
  type-checked, so the page's CSP admits images from the hub only.

Everything is fetched on demand: nothing polls. A 429 or 5xx answer starts a
back-off (Retry-After when given) during which stale copies are served and
nothing is asked. Requests carry the configured product User-Agent and no
cookies, keys or resident data; logs carry paths and statuses only.
"""
from __future__ import annotations

import http.cookiejar
import logging
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from shapely.geometry import Point

from .config import HubConfig
from .icons import suggest_icon
from .media import sniff
from .pinpoint import TTLCache
from .providers import Provider, ProviderError

log = logging.getLogger("hub.seeclickfix")

API = "https://seeclickfix.com/api/v2"
ORIGIN = "https://seeclickfix.com"
TIMEOUT = httpx.Timeout(10.0)
TYPES_TTL = 24 * 3600.0
ISSUES_TTL = 600.0
DETAIL_TTL = 300.0
MEDIA_TTL = 3600.0
NOT_FOUND_TTL = 60.0
PER_PAGE = 100
MEDIA_MAX = int(2.5 * 1024 * 1024)
MEDIA_ITEMS = 100
MEDIA_REDIRECTS = 3
BACKOFF_DEFAULT = 60.0
BACKOFF_MAX = 3600.0
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
_SRID = re.compile(r"^SCF-(\d{1,12})$", re.I)
_CODE = re.compile(r"^scf-(\d{1,12})$")
STATUS = {"Open": "open", "Acknowledged": "in_progress", "Closed": "closed", "Archived": "closed"}
OFFICIAL = "Verified Official"
_MISSING = {"_missing": True}


def issue_id(srid: str) -> Optional[int]:
    m = _SRID.match(srid or "")
    return int(m.group(1)) if m else None


def _s(value: Any, n: int = 4000) -> Optional[str]:
    if value is None or value == "":
        return None
    return str(value)[:n]


def _f(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) <= 180 else None


def _utc(value: Any) -> Optional[str]:
    """ISO 8601 in UTC, so the merged tracker sorts across towns."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _https_on(url: Any, host: str) -> Optional[str]:
    if not isinstance(url, str):
        return None
    p = urlparse(url)
    return url if p.scheme == "https" and p.hostname == host else None


class SeeClickFixClient(Provider):
    name = "seeclickfix"
    srid_prefix = "SCF-"
    frame_origins = (ORIGIN,)

    def __init__(self, cfg: HubConfig, geo, transport: Optional[httpx.AsyncBaseTransport] = None,
                 clock=time.monotonic):
        self.cfg = cfg
        self.geo = geo
        self.clock = clock
        self.mids = [mid for mid, m in cfg.members.items() if m.provider == "seeclickfix"]
        # A jar that accepts nothing: no cookie is ever kept or sent back.
        jar = http.cookiejar.CookieJar(policy=http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
        self.client = httpx.AsyncClient(timeout=TIMEOUT, transport=transport, follow_redirects=False,
                                        cookies=jar,
                                        headers={"User-Agent": cfg.outbound_user_agent,
                                                 "Accept": "application/json"})
        self.types_cache = TTLCache(TYPES_TTL, clock=clock, size=512)
        self.issues_cache = TTLCache(ISSUES_TTL, clock=clock, size=64)
        self.detail_cache = TTLCache(DETAIL_TTL, clock=clock, size=512)
        self.media_cache = TTLCache(MEDIA_TTL, clock=clock, size=MEDIA_ITEMS)
        self.backoff_until = 0.0
        # SCF-<id> -> member, learnt from lists and lookups.
        self.index: "OrderedDict[str, str]" = OrderedDict()
        # issue id -> its photo URL, learnt the same way (for /media/scf/<id>).
        self.images: "OrderedDict[int, str]" = OrderedDict()
        self.not_found: "OrderedDict[int, float]" = OrderedDict()
        self.state: Tuple[Optional[str], str] = (None, "unknown")

    async def aclose(self) -> None:
        await self.client.aclose()

    def health(self) -> Dict[str, Tuple[Optional[str], str]]:
        return {mid: self.state for mid in self.mids}

    # ------------------------------------------------------------ http
    def _mark(self, state: str) -> None:
        self.state = (datetime.now(timezone.utc).isoformat(timespec="seconds"), state)

    def _back_off(self, resp: httpx.Response) -> None:
        wait = BACKOFF_DEFAULT
        raw = resp.headers.get("retry-after")
        if raw and raw.strip().isdigit():
            wait = float(raw.strip())
        wait = min(max(wait, 1.0), BACKOFF_MAX)
        self.backoff_until = max(self.backoff_until, self.clock() + wait)
        log.warning("seeclickfix backing off", extra={"status": resp.status_code, "seconds": int(wait)})

    async def _request(self, url: str, params: Optional[dict] = None,
                       accept: Optional[str] = None) -> httpx.Response:
        if self.clock() < self.backoff_until:
            raise ProviderError("busy")
        headers = {"Accept": accept} if accept else None
        try:
            resp = await self.client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            self._mark("unreachable")
            log.warning("seeclickfix unreachable", extra={"path": urlparse(url).path[:80],
                                                         "error": type(exc).__name__})
            raise ProviderError("unavailable")
        if resp.status_code == 429 or resp.status_code >= 500:
            self._mark(f"error {resp.status_code}")
            self._back_off(resp)
            raise ProviderError("unavailable")
        self._mark("ok")
        return resp

    async def _json(self, path: str, params: Optional[dict] = None) -> Any:
        resp = await self._request(API + path, params=params)
        if resp.status_code == 404:
            raise ProviderError("not_found")
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code != 200 or not isinstance(body, dict):
            log.warning("seeclickfix unexpected answer", extra={"path": path.split("?")[0][:80],
                                                                "status": resp.status_code})
            raise ProviderError("unavailable")
        return body

    @staticmethod
    async def _cached(cache: TTLCache, key, fetch):
        try:
            return await cache.get(key, fetch)
        except ProviderError as exc:
            if exc.kind == "not_found":
                raise
            stale = cache.stale(key)
            if stale is not None:
                return stale
            raise

    # ------------------------------------------------------------ places
    def _area(self, mid: str):
        return self.geo.area_of(self.cfg.members[mid].municipality)

    def _inside(self, mid: str, lat: Optional[float], lng: Optional[float]) -> bool:
        if lat is None or lng is None:
            return False
        m = self.cfg.members[mid]
        if m.municipality:
            return self.geo.municipality_at(lat, lng) == m.municipality
        return self.cfg.county.contains(lat, lng)

    def _query_point(self, mid: str, lat: float, lng: float) -> Tuple[float, float]:
        """The rounded point, moved inside the member's outline when rounding left it."""
        qlat, qlng = round(lat, 2), round(lng, 2)
        area = self._area(mid)
        if area is not None and not area.contains(Point(qlng, qlat)):
            p = area.representative_point()
            qlat, qlng = round(p.y, 4), round(p.x, 4)
        return qlat, qlng

    def _bbox(self, mid: str) -> Tuple[float, float, float, float]:
        area = self._area(mid)
        if area is not None:
            minx, miny, maxx, maxy = area.bounds
        else:
            minx, miny, maxx, maxy = self.cfg.county.bbox
        return (round(minx, 4), round(miny, 4), round(maxx, 4), round(maxy, 4))

    def _orgs(self, mid: str) -> set:
        sc = self.cfg.members[mid].seeclickfix
        return set(sc.organizations) if sc else set()

    def _remember(self, mid: str, issue: Dict[str, Any]) -> None:
        try:
            iid = int(issue["id"])
        except (KeyError, TypeError, ValueError):
            return
        k = f"SCF-{iid}"
        self.index[k] = mid
        self.index.move_to_end(k)
        while len(self.index) > 20000:
            self.index.popitem(last=False)
        url = self._image_url(issue)
        if url:
            self.images[iid] = url
            self.images.move_to_end(iid)
            while len(self.images) > 5000:
                self.images.popitem(last=False)

    @staticmethod
    def _image_url(issue: Dict[str, Any]) -> Optional[str]:
        media = issue.get("media") if isinstance(issue.get("media"), dict) else {}
        for k in ("image_full", "representative_image_url"):
            url = _https_on(media.get(k), "seeclickfix.com")
            if url:
                return url
        return None

    # ------------------------------------------------------------ categories
    def external_form(self, mid: str, code: str) -> Optional[Dict[str, str]]:
        m = self.cfg.members.get(mid)
        match = _CODE.match(code or "")
        if not m or not m.seeclickfix or not match:
            return None
        base = f"{m.seeclickfix.portal_url}/report/category/{match.group(1)}/location/{{lat}},{{lng}}"
        # Not SeeClickFix's embed mode: on a narrow screen that shows only a
        # "Launch the Portal" button, while the plain page works in a frame.
        return {"url_template": base, "open_url_template": base, "provider_name": "SeeClickFix"}

    async def request_types(self, mid: str, lat: float, lng: float) -> List[Dict[str, Any]]:
        key = (mid, round(lat, 2), round(lng, 2))
        orgs = self._orgs(mid)

        async def fetch():
            qlat, qlng = self._query_point(mid, lat, lng)
            body = await self._json("/issues/new", {"lat": qlat, "lng": qlng})
            out = []
            for t in body.get("request_types") or []:
                if not isinstance(t, dict) or t.get("organization") not in orgs:
                    continue
                try:
                    tid = int(t["id"])
                except (KeyError, TypeError, ValueError):
                    continue
                title = _s(t.get("title"), 200)
                if not title:
                    continue
                out.append({"id": tid, "title": title, "block_submission": t.get("block_submission") is True})
            return out

        return await self._cached(self.types_cache, key, fetch)

    async def services(self, mid: str, lat: float, lng: float) -> List[Dict[str, Any]]:
        m = self.cfg.members[mid]
        out = []
        for t in await self.request_types(mid, lat, lng):
            code = f"scf-{t['id']}"
            item: Dict[str, Any] = {"service_code": code, "service_name": t["title"], "description": None,
                                    "icon": suggest_icon(t["title"])}
            if t["block_submission"]:
                # Not taken online: shown as the town shows it, with its number.
                item["routing_mode"] = "third_party"
                item["routing_config"] = {
                    "message": f"Call {m.display_name}." if m.phone else f"Contact {m.display_name}.",
                    "third_party_name": m.display_name,
                    "contacts": [{"name": m.display_name, "phone": m.phone, "url": m.public_url, "email": None}],
                }
            else:
                item["routing_mode"] = "external_form"
                item["routing_config"] = {"external_form": self.external_form(mid, code)}
            out.append(item)
        return out

    # ------------------------------------------------------------ requests
    async def _issues(self, mid: str) -> List[Dict[str, Any]]:
        orgs = self._orgs(mid)

        async def fetch():
            minx, miny, maxx, maxy = self._bbox(mid)
            body = await self._json("/issues", {"min_lat": miny, "max_lat": maxy, "min_lng": minx,
                                                "max_lng": maxx, "per_page": PER_PAGE, "sort": "created_at"})
            out = []
            for i in body.get("issues") or []:
                if not isinstance(i, dict) or i.get("private_visibility") is True:
                    continue
                rt = i.get("request_type") if isinstance(i.get("request_type"), dict) else {}
                if rt.get("organization") not in orgs:
                    continue
                if not self._inside(mid, _f(i.get("lat")), _f(i.get("lng"))):
                    continue
                out.append(i)
            return out

        issues = await self._cached(self.issues_cache, mid, fetch)
        for i in issues:
            self._remember(mid, i)
        return issues

    async def public_requests(self, mid: str) -> Optional[List[Dict[str, Any]]]:
        try:
            issues = await self._issues(mid)
        except ProviderError:
            return None
        return [r for r in (self._row(i) for i in issues) if r]

    def _row(self, i: Dict[str, Any], detail: bool = False) -> Optional[Dict[str, Any]]:
        try:
            iid = int(i["id"])
        except (KeyError, TypeError, ValueError):
            return None
        rt = i.get("request_type") if isinstance(i.get("request_type"), dict) else {}
        has_image = bool(self._image_url(i))
        row: Dict[str, Any] = {
            "service_request_id": f"SCF-{iid}",
            "service_code": f"scf-{rt['id']}" if isinstance(rt.get("id"), int) else "scf-other",
            "service_name": _s(rt.get("title"), 200) or _s(i.get("summary"), 200) or "Request",
            "description": _s(i.get("description")) or _s(i.get("summary"), 200) or "",
            "status": STATUS.get(i.get("status"), "open"),
            "address": _s(i.get("address"), 300),
            "lat": _f(i.get("lat")),
            "long": _f(i.get("lng")),
            "requested_datetime": _utc(i.get("created_at")),
            "updated_datetime": _utc(i.get("updated_at")),
            "closed_substatus": None,
            "media_urls": [f"/media/scf/{iid}"] if (detail and has_image) else [],
            "completion_message": None,
            "completion_photo_url": None,
            "external_url": _https_on(i.get("html_url"), "seeclickfix.com"),
        }
        if detail:
            row.update({"photos_pending_review": 0, "assigned_department_name": None, "assigned_to": None})
        else:
            row.update({"photo_count": 1 if has_image else 0, "has_completion_photo": False})
        return row

    async def _issue(self, iid: int) -> Dict[str, Any]:
        """The issue with its comments; ProviderError("not_found") when there is none."""
        at = self.not_found.get(iid)
        if at is not None and self.clock() - at < NOT_FOUND_TTL:
            raise ProviderError("not_found")

        async def fetch():
            try:
                body = await self._json(f"/issues/{iid}", {"details": "true"})
            except ProviderError as exc:
                if exc.kind == "not_found":
                    return _MISSING
                raise
            # The single-issue answer is the issue itself (some versions wrap it).
            issue = body.get("issue") if isinstance(body.get("issue"), dict) else body
            return issue if issue.get("id") is not None else _MISSING

        issue = await self._cached(self.detail_cache, iid, fetch)
        if issue is _MISSING or issue.get("_missing"):
            self.not_found[iid] = self.clock()
            self.not_found.move_to_end(iid)
            while len(self.not_found) > 5000:
                self.not_found.popitem(last=False)
            raise ProviderError("not_found")
        return issue

    def _member_for_issue(self, issue: Dict[str, Any]) -> Optional[str]:
        rt = issue.get("request_type") if isinstance(issue.get("request_type"), dict) else {}
        org = rt.get("organization")
        hits = [mid for mid in self.mids if org in self._orgs(mid)]
        if len(hits) > 1:
            hits = [mid for mid in hits if self._inside(mid, _f(issue.get("lat")), _f(issue.get("lng")))]
        return hits[0] if len(hits) == 1 else None

    async def owner(self, srid: str) -> Optional[str]:
        iid = issue_id(srid)
        if iid is None:
            return None
        mid = self.index.get(f"SCF-{iid}")
        if mid in self.mids:
            return mid
        try:
            issue = await self._issue(iid)
        except ProviderError:
            return None
        mid = self._member_for_issue(issue)
        if mid and issue.get("private_visibility") is not True:
            self._remember(mid, issue)
            return mid
        return None

    async def _owned(self, mid: str, srid: str) -> Optional[Dict[str, Any]]:
        iid = issue_id(srid)
        if iid is None:
            return None
        try:
            issue = await self._issue(iid)
        except ProviderError as exc:
            if exc.kind == "not_found":
                return None
            raise
        if self._member_for_issue(issue) != mid or issue.get("private_visibility") is True:
            return None
        self._remember(mid, issue)
        return issue

    async def detail(self, mid: str, srid: str) -> Optional[Dict[str, Any]]:
        issue = await self._owned(mid, srid)
        return self._row(issue, detail=True) if issue else None

    async def comments(self, mid: str, srid: str) -> Optional[List[Dict[str, Any]]]:
        issue = await self._owned(mid, srid)
        if issue is None:
            return None
        raw = issue.get("comments")
        if not isinstance(raw, list):
            iid = int(issue["id"])

            async def fetch():
                body = await self._json(f"/issues/{iid}/comments")
                return body.get("comments") if isinstance(body.get("comments"), list) else []

            raw = await self._cached(self.detail_cache, ("comments", iid), fetch)
        name = self.cfg.members[mid].display_name
        out = []
        for c in raw:
            if not isinstance(c, dict):
                continue
            who = c.get("commenter") if isinstance(c.get("commenter"), dict) else {}
            text = _s(c.get("comment"), 4000)
            # The town's own words only. Assignment notes name staff, which the
            # tracker never shows (it shows no assignee either).
            if who.get("role") != OFFICIAL or not text or "assigned this issue to" in text:
                continue
            out.append({"id": len(out) + 1, "author_type": "staff", "username": name, "content": text,
                        "visibility": "external", "created_at": _utc(c.get("created_at")),
                        "updated_at": _utc(c.get("updated_at") or c.get("created_at"))})
        return out

    async def audit_log(self, mid: str, srid: str) -> Optional[List[Dict[str, Any]]]:
        issue = await self._owned(mid, srid)
        if issue is None:
            return None
        events: List[Tuple[str, str, Optional[str], Optional[str], str]] = []
        created = _utc(issue.get("created_at"))
        if created:
            events.append((created, "submitted", None, "open", "resident"))
        marks = [(_utc(issue.get("acknowledged_at")), "in_progress"), (_utc(issue.get("closed_at")), "closed"),
                 (_utc(issue.get("reopened_at")), "open")]
        state = "open"
        for when, new in sorted((m for m in marks if m[0]), key=lambda m: m[0]):
            events.append((when, "status_change", state, new, "staff"))
            state = new
        events.sort(key=lambda e: e[0])
        return [{"id": n + 1, "action": action, "old_value": old, "new_value": new, "actor_type": actor,
                 "actor_name": "Resident" if actor == "resident" else None, "created_at": when, "extra_data": None}
                for n, (when, action, old, new, actor) in enumerate(events)]

    # ------------------------------------------------------------ photos
    async def media(self, key: str) -> Optional[Tuple[bytes, str]]:
        if not key.isdigit() or len(key) > 12:
            return None
        iid = int(key)
        url = self.images.get(iid)
        if url is None:
            # Only a request of a member's: never a general proxy for any issue.
            if await self.owner(f"SCF-{iid}") is None:
                return None
            url = self.images.get(iid)
            if url is None:
                return None

        async def fetch():
            return await self._fetch_image(url)

        try:
            got = await self.media_cache.get(iid, fetch)
        except ProviderError:
            return self.media_cache.stale(iid)
        return got if got and got[0] else None

    async def _fetch_image(self, url: str) -> Tuple[bytes, str]:
        """The image, following up to 3 https redirects (SeeClickFix hands photos
        to its storage host), capped at MEDIA_MAX. An empty result is cached as a
        miss rather than re-fetched on every view."""
        if not _photo_origin_ok(url):
            return (b"", "")
        for _ in range(MEDIA_REDIRECTS + 1):
            if self.clock() < self.backoff_until:
                raise ProviderError("busy")
            try:
                async with self.client.stream("GET", url, headers={"Accept": "image/*"}) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        nxt = urljoin(url, resp.headers.get("location") or "")
                        if not _redirect_ok(nxt):
                            return (b"", "")
                        url = nxt
                        continue
                    if resp.status_code == 429 or resp.status_code >= 500:
                        self._back_off(resp)
                        raise ProviderError("unavailable")
                    if resp.status_code != 200:
                        return (b"", "")
                    body = b""
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) > MEDIA_MAX:
                            log.warning("seeclickfix photo over the cap")
                            return (b"", "")
            except httpx.HTTPError as exc:
                log.warning("seeclickfix photo unreachable", extra={"error": type(exc).__name__})
                raise ProviderError("unavailable")
            kind = sniff(body[:16])
            return (body, kind) if kind in _IMAGE_TYPES else (b"", "")
        return (b"", "")


def _photo_origin_ok(url: str) -> bool:
    """A photo link from the API must point at SeeClickFix itself, over https."""
    u = urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host == "seeclickfix.com" or host.endswith(".seeclickfix.com"))


def _redirect_ok(url: str) -> bool:
    """Storage hosts vary, but never a bare address or a local name."""
    import ipaddress
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or "." not in host or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return u.port in (None, 443)
