"""A member's side of its region: /api/regional/partnership* and /transfer*.

Live only on a member (REGIONAL_ROLE=member); every route answers 404 on any
other instance, like the console's routes (app/api/regional.py) do off the
console. Mounted at the same prefix; the two routers share no path.

The admin sets the front door's address, pastes the link token the console
issued (stored encrypted, never answered) and turns sending and accepting on
separately. Staff then send a report that belongs to another member through
the front door, which files it there with its own key; this town closes its
copy as referred, with the new number and link, only once the front door has
confirmed the new request. See docs/design/regional-transfers.md.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.scoping import scoped_request
from app.core.auth import get_current_admin, get_current_staff
from app.db.session import get_db
from app.services import regional_transfers as T
from app.services.admin_audit import record_admin_action

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15.0
# Tests replace this with an httpx.MockTransport; None is the network.
_transport = None


def require_member() -> None:
    if not T.is_member():
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(dependencies=[Depends(require_member)])


def _http_url(value: Optional[str]) -> Optional[str]:
    from app.services.regional import _http_url as check

    return check(value, "frontdoor_url")


# ---------------------------------------------------------------------------
# Partnership settings (admin) and status (front door)
# ---------------------------------------------------------------------------

class PartnershipIn(BaseModel):
    frontdoor_url: Optional[str] = Field(None, max_length=500)
    sends_transfers: Optional[bool] = None
    accepts_transfers: Optional[bool] = None
    # "Host may operate" and the lockout-recovery contact
    # (docs/design/regional-operations.md). Null or "" clears the contact.
    host_operations: Optional[bool] = None
    recovery_email: Optional[EmailStr] = None

    @field_validator("frontdoor_url")
    @classmethod
    def _url(cls, v):
        return _http_url(v) if v is not None else v

    @field_validator("recovery_email", mode="before")
    @classmethod
    def _email(cls, v):
        return (v.strip().lower() or None) if isinstance(v, str) else v


class LinkTokenIn(BaseModel):
    token: str = Field(..., min_length=16, max_length=128)


def _describe(row) -> dict:
    return {"frontdoor_url": row.frontdoor_url if row else None,
            "has_link_token": bool(row and row.link_token_encrypted),
            "sends_transfers": bool(row and row.sends_transfers),
            "accepts_transfers": bool(row and row.accepts_transfers),
            "host_operations": bool(row and getattr(row, "host_operations", False)),
            "recovery_email": getattr(row, "recovery_email", None) if row else None}


async def _partnership_row(db):
    """The row, created on first write. 503 before the migration has run."""
    from app.db import schema_features
    from app.models import RegionalPartnership

    if not await schema_features.has(db, "regional_partnership"):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")
    row = await T.read_partnership(db)
    if row is None:
        row = RegionalPartnership(sends_transfers=False, accepts_transfers=False)
        db.add(row)
    return row


async def _audit(db, actor, event_type: str, details: dict) -> None:
    await record_admin_action(db, event_type=event_type, actor=actor, details=details)


@router.get("/partnership")
async def get_partnership(db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    return _describe(await T.read_partnership(db))


@router.put("/partnership")
async def put_partnership(body: PartnershipIn, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                          admin=Depends(get_current_admin)):
    grants = {f: getattr(body, f) for f in T.GRANT_FIELDS if f in body.model_fields_set
              and (f == "recovery_email" or getattr(body, f) is not None)}
    if grants and not await T.grants_ready(db):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")
    row = await _partnership_row(db)
    before = _describe(row)
    for field in ("frontdoor_url", "sends_transfers", "accepts_transfers"):
        if field in body.model_fields_set and (field == "frontdoor_url" or getattr(body, field) is not None):
            setattr(row, field, getattr(body, field))
    row.updated_by = getattr(admin, "username", None)
    if grants:
        await db.flush()
        await T.write_grants(db, row, **grants)
    await db.commit()
    after = _describe(row)
    changed = sorted(k for k in after if before[k] != after[k])
    await _audit(db, admin, "regional_partnership_updated",
                 {"changed": changed, **{k: after[k] for k in ("sends_transfers", "accepts_transfers",
                                                                "host_operations")},
                  "recovery_email": T.mask_email(after["recovery_email"])})
    granted = [k for k in T.GRANT_FIELDS if k in changed]
    if granted:
        background.add_task(_email_grants_changed, getattr(admin, "username", None) or "An admin", after, granted)
    return after


async def _email_grants_changed(actor: str, after: dict, changed: list) -> None:
    """Tell every admin of this town that what the host may do, or where a
    recovery link goes, changed. Never raises."""
    from app.services.upgrades import email_admins

    async def compose(db, town, L):
        rows = []
        if "host_operations" in changed:
            rows.append(("Host may operate", "On: the host may upgrade, roll back and restart this instance"
                         if after["host_operations"] else "Off"))
        if "recovery_email" in changed:
            rows.append(("Recovery contact", T.mask_email(after["recovery_email"]) or "None"))
        return (f"{town}: regional hosting settings changed",
                [L.lede(f"{actor} changed what the regional host may do for this town."), L.fields(rows),
                 L.note("If you did not expect this, change it back in the admin console and review the audit log.")])

    await email_admins(compose, what="regional hosting settings")


@router.put("/partnership/link-token")
async def set_link_token(body: LinkTokenIn, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.core.encryption import encrypt

    row = await _partnership_row(db)
    row.link_token_encrypted = encrypt(body.token.strip())
    row.updated_by = getattr(admin, "username", None)
    await db.commit()
    await _audit(db, admin, "regional_link_token_set", {"token_prefix": body.token.strip()[:8]})
    return _describe(row)


@router.delete("/partnership/link-token")
async def clear_link_token(db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await T.read_partnership(db)
    if row is not None and row.link_token_encrypted:
        row.link_token_encrypted = None
        row.updated_by = getattr(admin, "username", None)
        await db.commit()
        await _audit(db, admin, "regional_link_token_cleared", {})
    return _describe(row)


@router.get("/partnership/status")
async def partnership_status(x_api_key: str = Header(default=""), db: AsyncSession = Depends(get_db)):
    """What the front door asks before offering this town as a target. Any
    live Open311 key of this town (the front door holds one) is enough: the
    answer is two switches, nothing about any report."""
    from app.services import open311_keys

    if await open311_keys.authenticate(db, x_api_key) is None:
        raise HTTPException(status_code=401, detail="A valid X-API-Key is required")
    row = await T.read_partnership(db)
    return {"accepts_transfers": bool(row and row.accepts_transfers),
            "sends_transfers": _link(row) is not None}


# ---------------------------------------------------------------------------
# Sending (staff)
# ---------------------------------------------------------------------------

def _link(row):
    """(front door URL, link token) when this town may send, else None."""
    from app.api.regional import _decrypt_or_none

    if not (row and row.sends_transfers and row.frontdoor_url and row.link_token_encrypted):
        return None
    token = _decrypt_or_none(row.link_token_encrypted)
    return (row.frontdoor_url, token) if token else None


async def _require_link(db):
    link = _link(await T.read_partnership(db))
    if link is None:
        raise HTTPException(status_code=409, detail={"error": "transfers_off",
                                                     "message": "Transfers are not set up for this town"})
    return link


def _frontdoor_error(message: str) -> HTTPException:
    return HTTPException(status_code=502, detail={"error": "frontdoor_error", "message": message})


async def _relay(link, method: str, path: str, json: Optional[dict] = None):
    """One call to the front door with the link token. The token never reaches
    a log line or an error message; front-door failures become a short 502."""
    base, token = link
    try:
        async with httpx.AsyncClient(base_url=base, timeout=TIMEOUT_SECONDS, transport=_transport,
                                     follow_redirects=False) as client:
            resp = await client.request(method, path, json=json, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        logger.warning("front door unreachable: %s %s (%s)", method, path, type(exc).__name__)
        raise _frontdoor_error("The regional front door could not be reached")
    try:
        data = resp.json()
    except ValueError:
        data = None
    if resp.status_code >= 400:
        logger.warning("front door answered %s to %s %s", resp.status_code, method, path)
        message = None
        if isinstance(data, dict):
            detail = data.get("detail", data)
            message = detail if isinstance(detail, str) else (
                detail.get("message") or detail.get("error") if isinstance(detail, dict) else None)
        raise _frontdoor_error(str(message or f"The regional front door answered {resp.status_code}")[:300])
    return data


_TARGET = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


@router.get("/transfer/targets")
async def transfer_targets(db: AsyncSession = Depends(get_db), staff=Depends(get_current_staff)):
    data = await _relay(await _require_link(db), "GET", "/api/transfer/targets")
    return [{"id": str(t["id"]), "name": str(t.get("name") or t["id"])}
            for t in (data if isinstance(data, list) else []) if isinstance(t, dict) and t.get("id")]


@router.get("/transfer/targets/{target}/services")
async def transfer_target_services(target: str, db: AsyncSession = Depends(get_db),
                                   staff=Depends(get_current_staff)):
    if not _TARGET.match(target):
        raise HTTPException(status_code=404, detail="Unknown agency")
    data = await _relay(await _require_link(db), "GET", f"/api/transfer/targets/{target}/services")
    return [{"service_code": str(s["service_code"]), "service_name": str(s.get("service_name") or s["service_code"])}
            for s in (data if isinstance(data, list) else []) if isinstance(s, dict) and s.get("service_code")]


class TransferIn(BaseModel):
    target: str = Field(..., pattern=_TARGET.pattern)
    service_code: str = Field(..., min_length=1, max_length=50)
    note: Optional[str] = Field(None, max_length=1000)
    include_contact: bool = True


def _closing_message(agency: str, new_id: str, url: Optional[str], note: Optional[str]) -> str:
    text = f"Transferred to {agency}. New request {new_id}" + (f": {url}" if url else ".")
    return f"{text}\n\n{note}" if note else text


@router.post("/transfer/{request_id}")
async def transfer_request(request_id: str, body: TransferIn, db: AsyncSession = Depends(get_db),
                           staff=Depends(get_current_staff)):
    """File this report with another member and close it here as referred.

    Nothing is closed unless the front door confirmed the new request. The
    original is closed through the normal staff status change, so the
    resident gets the usual email, connected systems hear of it and the
    request's own history records who closed it.
    """
    from app.api import open311
    from app.api.system import public_origin
    from app.models import RequestTransfer
    from app.schemas import ClosedSubstatus, RequestStatus, ServiceRequestUpdate

    link = await _require_link(db)
    request = await scoped_request(db, staff, service_request_id=request_id)
    if request is None:
        raise HTTPException(status_code=404, detail="Request not found")
    if request.status == "closed":
        raise HTTPException(status_code=409, detail={"error": "already_closed",
                                                     "message": "This request is already closed"})
    # Reserve the transfer before anything leaves: the unique index allows one
    # outgoing row per request, so a second Send pressed at the same moment
    # fails here instead of filing the report twice. A reservation left behind
    # by a crash mid-send (no number after ten minutes) is cleared.
    existing = await T.outgoing(db, request.id)
    if existing is not None and not existing.other_request_id and existing.created_at is not None \
            and existing.created_at.replace(tzinfo=existing.created_at.tzinfo or timezone.utc) \
            < datetime.now(timezone.utc) - timedelta(minutes=10):
        await db.delete(existing)
        await db.commit()
        existing = None
    if existing is not None:
        raise HTTPException(status_code=409, detail={"error": "already_transferred",
                                                     "message": "This request was already transferred"})
    reservation = RequestTransfer(service_request_id=request.id, direction="out", other_agency=body.target[:200],
                                  created_by=getattr(staff, "username", None))
    db.add(reservation)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail={"error": "already_transferred",
                                                     "message": "This request was already transferred"})
    note = (body.note or "").strip() or None
    payload = {
        "target": body.target, "service_code": body.service_code, "description": request.description,
        "address": request.address, "lat": request.lat, "long": request.long,
        "media_url": [m for m in (request.media_urls or []) if isinstance(m, str)][:3],
        "preferred_language": request.preferred_language or "en",
        "from_request_id": request.service_request_id,
        "from_tracking_url": T.tracking_url(await public_origin(db), request.service_request_id),
        "note": note,
    }
    if body.include_contact:
        email = request.email
        payload.update({"first_name": request.first_name, "last_name": request.last_name,
                        # The placeholder a report without an email carries is no address.
                        "email": None if (email or "").endswith(".local") else email,
                        "phone": request.phone})
    try:
        answer = await _relay(link, "POST", "/api/transfer", json=payload)
        new_id = str((answer or {}).get("service_request_id") or "")[:100] if isinstance(answer, dict) else ""
        if not new_id:
            raise _frontdoor_error("The regional front door did not confirm a new request")
    except Exception:
        # Nothing was filed (or nothing we can point to): release the reservation.
        await db.delete(reservation)
        await db.commit()
        raise
    agency = str(answer.get("agency") or body.target)[:200]
    url = answer.get("tracking_url")
    url = str(url)[:500] if isinstance(url, str) and re.match(r"^https?://", url) else None

    # Recorded before closing: if closing fails below, the transfer still
    # stands and a second attempt is refused as already transferred.
    reservation.other_agency, reservation.other_request_id = agency, new_id
    reservation.other_tracking_url, reservation.note = url, note
    await db.commit()
    await open311.update_request_status(
        request.service_request_id,
        ServiceRequestUpdate(status=RequestStatus.closed, closed_substatus=ClosedSubstatus.third_party,
                             completion_message=_closing_message(agency, new_id, url, note)),
        db=db, current_user=staff)
    await _audit(db, staff, "request_transferred", {
        "service_request_id": request.service_request_id, "target": body.target, "agency": agency,
        "new_request_id": new_id, "include_contact": body.include_contact})
    return {"service_request_id": new_id, "agency": agency, "tracking_url": url}
