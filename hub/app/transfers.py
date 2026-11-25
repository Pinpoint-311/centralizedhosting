"""Transfers between members (docs/design/regional-transfers.md, "Front door").

A member's staff send a report that belongs to another member. The sending
member proves who it is with the link token the console issued it (Bearer;
the hub holds only its SHA-256), and the hub files the report with the
target's own key through the same `submit` a resident's report takes, so no
member ever holds another's key.

These routes are for members' servers, not residents: they work while the
resident front door is closed (console `enabled: false`), are rate-limited
per sending member, and never log the token.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationError, field_validator, model_validator

from .media import MediaError, validate_photos
from .pinpoint import UpstreamError

log = logging.getLogger("hub.transfers")

TRANSFER = "/api/transfer"
PHOTO_BYTES = 12 * 1024 * 1024  # as for the portal's reports: the town's own cap
HEAVY_WAIT = 15.0


def _err(status: int, error: str, message: str, headers: Optional[dict] = None, **extra) -> JSONResponse:
    return JSONResponse({"error": error, "message": message, **extra}, status_code=status, headers=headers)


class TransferIn(BaseModel):
    """What a member sends. Unknown fields are ignored rather than refused."""
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    target: str = Field(min_length=1, max_length=41)
    service_code: str = Field(min_length=1, max_length=50)
    description: str = Field(min_length=1, max_length=4000)
    address: Optional[str] = Field(None, max_length=500)
    lat: Optional[float] = Field(None, ge=-90, le=90)
    long: Optional[float] = Field(None, ge=-180, le=180)
    media_url: List[str] = Field(default_factory=list, max_length=3)
    preferred_language: Optional[str] = Field(None, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
    from_request_id: str = Field(min_length=1, max_length=100)
    from_tracking_url: Optional[str] = Field(None, max_length=1000)
    note: Optional[str] = Field(None, max_length=500)
    first_name: Optional[str] = Field(None, max_length=100)
    last_name: Optional[str] = Field(None, max_length=100)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, max_length=40, pattern=r"^[0-9+()\-.\s xX]*$")

    @field_validator("email", "first_name", "last_name", "phone", "address", "note",
                     "from_tracking_url", "preferred_language", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("from_tracking_url")
    @classmethod
    def _url(cls, v):
        if v is not None and not re.match(r"^https?://[^\s/]+\S*$", v):
            raise ValueError("must be an http(s) URL")
        return v

    @model_validator(mode="after")
    def _point(self):
        if (self.lat is None) != (self.long is None):
            raise ValueError("lat and long go together")
        return self


def token_member(cfg, authorization: Optional[str]) -> Optional[str]:
    """The member whose link token this is, else None. Constant-time compare."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization[7:].strip()
    if not token or len(token) > 512:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    found = None
    for mid, m in cfg.members.items():
        # Only a Pinpoint sends transfers (the config refuses a token for any other).
        if m.is_pinpoint and m.link_token_hash and hmac.compare_digest(digest, m.link_token_hash):
            found = mid
    return found


def install(app: FastAPI, hub) -> None:
    cfg = hub.cfg
    pp = hub.pinpoint

    def authorize(request: Request):
        """(member id, None) or (None, the response to return)."""
        mid = token_member(cfg, request.headers.get("authorization"))
        if mid is None:
            return None, _err(401, "unauthorized", "A valid link token is required.",
                              headers={"WWW-Authenticate": "Bearer"})
        wait = hub.limiter.check("transfer", f"member:{mid}")
        if wait is not None:
            return None, _err(429, "rate_limited", "Too many transfers. Please wait a moment.",
                              headers={"Retry-After": str(wait)}, retry_after=wait)
        return mid, None

    @app.get(TRANSFER + "/targets")
    async def targets(request: Request):
        caller, bad = authorize(request)
        if bad:
            return bad
        # Transfers are between Pinpoints: a member on another provider is never a target.
        others = [mid for mid in cfg.pinpoint_members() if mid != caller]
        states = await asyncio.gather(*(pp.transfer_status(mid) for mid in others))
        return [{"id": mid, "name": cfg.members[mid].display_name}
                for mid, st in zip(others, states) if st["state"] == "ok" and st["accepts_transfers"]]

    @app.get(TRANSFER + "/targets/{target}/services")
    async def target_services(target: str, request: Request):
        caller, bad = authorize(request)
        if bad:
            return bad
        if target not in cfg.members or target == caller or not cfg.members[target].is_pinpoint:
            return _err(404, "unknown_target", "Unknown agency.")
        try:
            items = await pp.services(target)
        except UpstreamError:
            return _err(502, "unavailable", f"{cfg.members[target].display_name} is not responding.")
        return [{"service_code": s["service_code"], "service_name": s["service_name"]} for s in items]

    @app.post(TRANSFER)
    async def transfer(request: Request):
        caller, bad = authorize(request)
        if bad:
            return bad
        # Bodies carry photos: share the portal's turns for heavy requests.
        try:
            await asyncio.wait_for(hub.heavy_slots.acquire(), timeout=HEAVY_WAIT)
        except asyncio.TimeoutError:
            return _err(503, "busy", "The front door is busy. Please try again in a few minutes.",
                        headers={"Retry-After": "30"})
        try:
            return await file_transfer(caller, request)
        finally:
            hub.heavy_slots.release()

    async def file_transfer(caller: str, request: Request):
        try:
            body = TransferIn.model_validate(await request.json())
        except ValidationError as exc:
            fields = [{"field": ".".join(str(p) for p in e.get("loc", ())) or "request",
                       "message": e.get("msg", "invalid")} for e in exc.errors()]
            return _err(422, "invalid", "Please check the fields.", fields=fields[:20])
        except ValueError:
            return _err(400, "bad_request", "Invalid request.")
        target = body.target
        if target == caller:
            return _err(403, "own_agency", "A report cannot be transferred to its own agency.")
        if target not in cfg.members or not cfg.members[target].is_pinpoint:
            return _err(404, "unknown_target", "Unknown agency.")
        m = cfg.members[target]

        # The cached list may be a minute old: ask again before filing.
        st = await pp.transfer_status(target, fresh=True)
        if st["state"] != "ok":
            return _err(502, "unavailable", f"{m.display_name} is not responding. The report was not sent.")
        if not st["accepts_transfers"]:
            return _err(409, "transfers_off", f"{m.display_name} does not accept transfers.")

        inline = [u for u in body.media_url if u.startswith("data:")]
        hosted = [u for u in body.media_url if not u.startswith("data:")]
        if any(not re.match(r"^https?://\S+$", u) or len(u) > 2000 for u in hosted):
            return _err(422, "invalid", "Photos must be images or http(s) links.",
                        fields=[{"field": "media_url", "message": "invalid"}])
        try:
            checked = iter(validate_photos(inline, max_bytes=PHOTO_BYTES))
        except MediaError as exc:
            return _err(422, "invalid", str(exc), fields=[{"field": "media_url", "message": str(exc)}])
        media = [next(checked) if u.startswith("data:") else u for u in body.media_url]

        payload: Dict[str, Any] = {
            "service_code": body.service_code,
            "description": body.description,
            "preferred_language": body.preferred_language or "en",
            "transfer_from_name": cfg.members[caller].display_name,
            "transfer_from_request_id": body.from_request_id,
        }
        for k, v in (("lat", body.lat), ("long", body.long), ("address_string", body.address),
                     ("transfer_from_url", body.from_tracking_url), ("transfer_note", body.note),
                     ("first_name", body.first_name), ("last_name", body.last_name),
                     ("email", str(body.email) if body.email else None), ("phone", body.phone)):
            if v is not None:
                payload[k] = v
        if media:
            payload["media_url"] = media

        res = await pp.submit(target, payload)
        outcome = res["outcome"]
        if outcome == "filed":
            srid = res["service_request_id"]
            try:
                hub.index.add(srid, target)
            except Exception:  # filed; a lost index row only affects the tracker's lookup
                log.exception("index write failed", extra={"member": target})
            log.info("transfer filed", extra={"member": target, "from": caller})
            return JSONResponse({"service_request_id": srid, "agency": m.display_name,
                                 "tracking_url": hub.track_url(target, srid)}, status_code=201)
        log.info("transfer not filed", extra={"member": target, "from": caller, "outcome": outcome})
        if outcome == "transfers_off":
            return _err(409, "transfers_off", f"{m.display_name} does not accept transfers.")
        if outcome == "rejected":
            msgs = res.get("messages") or []
            return _err(422, "rejected", " ".join(msgs) or f"{m.display_name} did not accept this report.",
                        messages=msgs)
        if outcome == "redirected":
            return _err(409, "redirected", res.get("message") or f"{m.display_name} redirects this report.",
                        jurisdiction=res.get("jurisdiction"), road=res.get("road"),
                        contacts=res.get("contacts") or [])
        if outcome == "busy":
            return _err(503, "busy", f"{m.display_name} is busy. The report was not sent.",
                        headers={"Retry-After": "60"})
        if outcome == "config_error":
            return _err(502, "config_error", f"The front door could not send this to {m.display_name}.")
        maybe = bool(res.get("maybe_filed"))
        return _err(502, "unavailable",
                    f"{m.display_name} is not responding. "
                    + ("The report may have been received." if maybe else "The report was not sent."),
                    maybe_filed=maybe)
