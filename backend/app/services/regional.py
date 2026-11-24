"""Regional console: settings validation, the front door's config, member checks.

The console (REGIONAL_ROLE=host) is the one place a host agency edits its
region: who the members are, how to reach them, the service area and the
front door's switches. The front door (hub/) reads the result from
GET /api/regional/hub-config, built here in exactly the shape of the hub's
HubConfig (hub/app/config.py), so the two cannot drift without a test failing.

Nothing here names a place; every name and boundary is data.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _http_url(value: Optional[str], field: str) -> Optional[str]:
    if value is None or value == "":
        return None
    if not re.match(r"^https?://[^\s/]+", value):
        raise ValueError(f"{field} must be an http(s) URL")
    return value.rstrip("/")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Area(_Strict):
    name: str = Field("", max_length=200)
    short_name: str = Field("", max_length=100)
    bbox: Optional[Tuple[float, float, float, float]] = None  # minLng, minLat, maxLng, maxLat
    center: Optional[Tuple[float, float]] = None  # lat, lng
    zoom: int = Field(11, ge=3, le=19)
    languages: List[str] = ["en"]
    demo_banner: Optional[str] = Field(None, max_length=200)

    @model_validator(mode="after")
    def _geometry(self):
        if self.bbox:
            minx, miny, maxx, maxy = self.bbox
            if not (-180 <= minx < maxx <= 180 and -90 <= miny < maxy <= 90):
                raise ValueError("bbox must be [minLng, minLat, maxLng, maxLat]")
            if self.center:
                lat, lng = self.center
                if not (miny <= lat <= maxy and minx <= lng <= maxx):
                    raise ValueError("center ([lat, lng]) must be inside bbox")
        return self


class FrontDoor(_Strict):
    enabled: bool = False
    portal_member: Optional[str] = None
    map_provider: Optional[Literal["google", "esri", "azure", "apple"]] = None
    noindex: bool = False


class RoadOwner(_Strict):
    member: Optional[str] = None
    agency: Optional[str] = None
    category_map: Dict[str, str] = {}
    category_map_by_member: Dict[str, Dict[str, str]] = {}
    default_category: Optional[str] = None

    @model_validator(mode="after")
    def _one_owner(self):
        if bool(self.member) == bool(self.agency):
            raise ValueError("each road owner needs exactly one of member or agency")
        return self


class RegionalSettingsModel(_Strict):
    area: Area = Area()
    frontdoor: FrontDoor = FrontDoor()
    road_owners: Dict[str, RoadOwner] = {}
    category_aliases: Dict[str, str] = {}
    overview_days: int = Field(90, ge=1, le=366)


class MemberIn(_Strict):
    """Create or update a member. Fields that don't apply to a kind are cleared."""
    slug: Optional[str] = None
    kind: Optional[Literal["member", "non_member", "agency"]] = None
    display_name: Optional[str] = Field(None, min_length=1, max_length=200)
    municipality: Optional[str] = Field(None, max_length=200)
    is_host_agency: Optional[bool] = None
    base_url: Optional[str] = None
    public_url: Optional[str] = None
    color: Optional[str] = None
    phone: Optional[str] = Field(None, max_length=50)
    email: Optional[str] = Field(None, max_length=255)
    website: Optional[str] = None
    note: Optional[str] = Field(None, max_length=500)
    tool_name: Optional[str] = Field(None, max_length=200)
    tool_url: Optional[str] = None
    aliases: Optional[List[str]] = None
    road_categories: Optional[List[str]] = None
    seal_url: Optional[str] = Field(None, max_length=500)
    sort_order: Optional[int] = None

    @field_validator("slug")
    @classmethod
    def _slug(cls, v):
        if v is not None and not SLUG.match(v):
            raise ValueError("slug must be lowercase letters, digits, - or _ (up to 41)")
        return v

    @field_validator("color")
    @classmethod
    def _color(cls, v):
        if v is not None and not COLOR.match(v):
            raise ValueError("color must be #rrggbb")
        return v

    @field_validator("base_url", "public_url", "website", "tool_url")
    @classmethod
    def _urls(cls, v, info):
        return _http_url(v, info.field_name) if v is not None else v


MEMBER_FIELDS = ("slug", "kind", "display_name", "municipality", "is_host_agency", "base_url", "public_url",
                 "color", "phone", "email", "website", "note", "tool_name", "tool_url", "aliases", "road_categories", "seal_url",
                 "sort_order")


def link_token_hash(row) -> Optional[str]:
    """The member's link-token hash, if app/api/regional.py attached one.

    The column is not mapped (see models.RegionalMember), so it is read from
    the instance's own attributes, never from the class.
    """
    return vars(row).get("link_token_hash") or None


def describe_member(row) -> Dict[str, Any]:
    out = {f: getattr(row, f) for f in MEMBER_FIELDS}
    out["id"] = row.id
    out["aliases"] = list(row.aliases or [])
    out["road_categories"] = list(row.road_categories or [])
    out["has_api_key"] = bool(row.api_key_encrypted)
    out["has_link_token"] = bool(link_token_hash(row))
    out["created_at"] = row.created_at
    out["updated_at"] = row.updated_at
    return out


def describe_agreement(row, member_name: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": row.id, "member_id": row.member_id, "member_name": member_name, "title": row.title,
        "status": row.status, "signed_on": row.signed_on, "renews_on": row.renews_on, "notes": row.notes,
        "has_document": row.document is not None, "document_name": row.document_name,
        "updated_by": row.updated_by, "updated_at": row.updated_at,
    }


def key_env(slug: str) -> str:
    return "REGIONAL_KEY_" + re.sub(r"[^A-Z0-9]", "_", slug.upper())


def build_hub_config(settings: RegionalSettingsModel, members: List[Any],
                     decrypt) -> Dict[str, Any]:
    """The front door's config: hub/app/config.py's HubConfig without the parts
    that stay with the front door's own deployment (geodata, proxy ranges,
    strings), plus the keys it presents to each member. A member without a
    stored key is left out and named in `skipped`: the front door could not
    file with it."""
    area = settings.area
    out_members: Dict[str, Any] = {}
    non_members: Dict[str, Any] = {}
    agencies: Dict[str, Any] = {}
    api_keys: Dict[str, str] = {}
    skipped: List[str] = []
    for m in sorted(members, key=lambda r: (r.sort_order or 0, r.display_name)):
        if m.kind == "member":
            key = decrypt(m.api_key_encrypted) if m.api_key_encrypted else None
            if not key or not m.base_url or not m.public_url:
                skipped.append(m.slug)
                continue
            env = key_env(m.slug)
            api_keys[env] = key
            out_members[m.slug] = {
                "display_name": m.display_name, "municipality": m.municipality or None,
                "base_url": m.base_url, "public_url": m.public_url, "api_key_env": env,
                "color": m.color, "phone": m.phone, "road_categories": list(m.road_categories or []),
                "is_county": bool(m.is_host_agency), "aliases": list(m.aliases or []),
                "seal_url": m.seal_url,
            }
            if link_token_hash(m):
                # How the front door knows which member is asking to transfer.
                out_members[m.slug]["link_token_hash"] = link_token_hash(m)
        elif m.kind == "non_member":
            non_members[m.municipality or m.display_name] = {
                "display_name": m.display_name, "phone": m.phone, "website": m.website,
                "email": m.email, "note": m.note, "tool_name": m.tool_name, "tool_url": m.tool_url,
            }
        else:
            agencies[m.slug] = {"name": m.display_name, "phone": m.phone, "url": m.website, "note": m.note}
    road_owners = {code: owner.model_dump(exclude_none=True) for code, owner in settings.road_owners.items()
                   if (owner.member in out_members) or (owner.agency in agencies)}
    portal = settings.frontdoor.portal_member if settings.frontdoor.portal_member in out_members else None
    config = {
        "county": {
            "name": area.name, "short_name": area.short_name or area.name,
            "bbox": list(area.bbox) if area.bbox else None, "center": list(area.center) if area.center else None,
            "zoom": area.zoom, "languages": area.languages, "demo_banner": area.demo_banner,
        },
        "members": out_members, "non_members": non_members, "agencies": agencies,
        "road_owners": road_owners, "category_aliases": dict(settings.category_aliases),
        "frontdoor": {"member": portal, "map_provider": settings.frontdoor.map_provider},
        "noindex": settings.frontdoor.noindex, "overview_days": settings.overview_days,
    }
    body = {"enabled": settings.frontdoor.enabled, "config": config, "api_keys": api_keys}
    revision = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    return {"revision": revision, **body, "skipped": skipped}


async def check_member(base_url: str, api_key: Optional[str], *, transport=None) -> Dict[str, Any]:
    """Is the member up, which version, does the front door's key work, is
    sharing on? Uses only the member's public health check and its
    partner-sharing endpoint, so it needs nothing the member hasn't granted."""
    result: Dict[str, Any] = {"reachable": False, "version": None, "key": "missing" if not api_key else None,
                              "sharing": None, "checked_at": datetime.now(timezone.utc).isoformat()}
    async with httpx.AsyncClient(base_url=base_url, timeout=8.0, transport=transport,
                                 follow_redirects=False) as client:
        try:
            r = await client.get("/api/health/quick")
            result["reachable"] = r.status_code == 200
            if r.status_code == 200:
                result["version"] = (r.json() or {}).get("version")
        except (httpx.HTTPError, ValueError):
            return result
        if not api_key:
            return result
        try:
            r = await client.get("/api/open311/v2/partner/requests", params={"limit": 1},
                                 headers={"X-API-Key": api_key})
        except httpx.HTTPError:
            return result
        error = None
        try:
            detail = (r.json() or {}).get("detail")
            error = detail.get("error") if isinstance(detail, dict) else None
        except ValueError:
            pass
        if r.status_code == 200:
            result["key"], result["sharing"] = "ok", True
        elif r.status_code == 403 and error == "not_shared":
            result["key"], result["sharing"] = "ok", False
        elif r.status_code == 403 and error == "read_not_permitted":
            # Files reports, but wasn't issued for reading shared reports.
            result["key"], result["sharing"] = "ok", False
        elif r.status_code == 401:
            result["key"] = "invalid"
        elif r.status_code == 429:
            result["key"] = "ok"
    return result
