"""The regional console's API: /api/regional/*.

Live only on the console (REGIONAL_ROLE=host); every route answers 404 on any
other instance, so a standalone town exposes nothing new. Admin only, except
GET /hub-config, which the front door calls with its own token and which is
refused when the request came through a reverse proxy (the same fence as
/api/internal/updater): the front door talks to the console over the host's
internal network, never from the internet.

Every change is written to the admin audit trail. Keys and documents never
appear in an answer or a log line, except the hub token's plaintext once, at
creation. See docs/design/regional-console.md.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import (APIRouter, BackgroundTasks, Depends, File, Header, HTTPException, Request, Response, UploadFile,
                     status)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_admin
from app.db.session import get_db
from app.services import regional as R
from app.services import regional_hosting as RH
from app.services import regional_operations as O
from app.services.admin_audit import record_admin_action

logger = logging.getLogger(__name__)

_PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "via", "x-forwarded-host", "x-forwarded-proto")
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


def require_host() -> None:
    from app.core.config import get_settings

    if get_settings().regional_role != "host":
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(dependencies=[Depends(require_host)])


def _decrypt_or_none(ciphertext: Optional[str]) -> Optional[str]:
    """A stored key, or None when it cannot be decrypted (never the ciphertext)."""
    from app.core.encryption import decrypt

    if not ciphertext:
        return None
    try:
        return decrypt(ciphertext) or None
    except Exception:
        logger.error("a stored member key could not be decrypted")
        return None


def _actor_name(admin) -> Optional[str]:
    return getattr(admin, "username", None)


async def _audit(db, admin, event_type: str, details: dict) -> None:
    await record_admin_action(db, event_type=event_type, actor=admin, details=details)


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------

def _external_refused(row, what: str) -> HTTPException:
    system = R.member_system(row) or {}
    return HTTPException(status_code=409, detail={
        "error": "external_system", "provider": system.get("provider"),
        "message": f"{row.display_name} runs another system: no {what}"})


CLEARABLE = ("municipality", "base_url", "public_url", "phone", "email", "website", "note",
             "tool_name", "tool_url", "seal_url")


def _apply(row, body: R.MemberIn) -> Optional[dict]:
    """Copy the body onto the row; return the member's system afterwards
    (None: Pinpoint). The system column is not mapped, so the caller writes
    it with _write_extras."""
    previous = R.member_system(row)
    for field in R.MEMBER_FIELDS:
        value = getattr(body, field)
        # An optional field sent as null is cleared; one left out is kept.
        if value is not None or (field in CLEARABLE and field in body.model_fields_set):
            setattr(row, field, value)
    system = body.system if "system" in body.model_fields_set else previous
    if row.kind != "member":
        # Only members have a Pinpoint instance to reach.
        row.base_url = row.public_url = None
        row.is_host_agency = False
        row.api_key_encrypted = None
        system = None
    if row.kind == "agency":
        row.municipality = None
    if system is not None:
        # Another system: nothing of a Pinpoint instance applies.
        row.base_url = None
        row.api_key_encrypted = None
        row.is_host_agency = False
        old_default = R.default_public_url(previous) if previous else None
        if body.public_url is None and (not row.public_url or previous is None or row.public_url == old_default):
            row.public_url = R.default_public_url(system)
    elif previous is not None and body.public_url is None and row.public_url == R.default_public_url(previous):
        # Back to Pinpoint: the other system's page is not this member's portal.
        row.public_url = None
    return system


async def _one_host_agency(db, row) -> None:
    from app.models import RegionalMember

    if row.is_host_agency:
        others = (await db.execute(select(RegionalMember).where(
            RegionalMember.is_host_agency.is_(True), RegionalMember.id != (row.id or 0)))).scalars().all()
        if others:
            raise HTTPException(status_code=409, detail="Another member is already the host agency")


async def _with_link_tokens(db, rows):
    """Attach each member's link-token hash and prefix and its other system
    (plain attributes; the columns are not mapped, see models.RegionalMember)
    once the migrations that add them have run. Before them, members simply
    have none and are all Pinpoint."""
    from app.db import schema_features
    from app.models import RegionalMember

    if rows and await schema_features.has(db, "regional_members", "link_token_hash"):
        t = RegionalMember.__table__
        found = {r.id: (r.link_token_prefix, r.link_token_hash) for r in (await db.execute(
            select(t.c.id, t.c.link_token_prefix, t.c.link_token_hash).where(
                t.c.id.in_([m.id for m in rows])))).all()}
        for m in rows:
            vars(m)["link_token_prefix"], vars(m)["link_token_hash"] = found.get(m.id, (None, None))
    if rows and await schema_features.has(db, "regional_members", "system"):
        t = RegionalMember.__table__
        found = dict((await db.execute(select(t.c.id, t.c.system).where(
            t.c.id.in_([m.id for m in rows])))).all())
        for m in rows:
            vars(m)["system"] = found.get(m.id)
    await RH.attach(db, rows)
    return rows


async def _require_system_column(db, system: Optional[dict]) -> None:
    """Storing another system needs the column; Pinpoint (None) never does."""
    from app.db import schema_features

    if system is not None and not await schema_features.has(db, "regional_members", "system"):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")


async def _write_extras(db, row, system: Optional[dict]) -> None:
    """Write the unmapped system column (no commit), and drop the link token
    of a member on another system. Only where the columns exist."""
    from sqlalchemy import update

    from app.db import schema_features
    from app.models import RegionalMember

    t = RegionalMember.__table__
    if await schema_features.has(db, "regional_members", "system"):
        await db.execute(update(t).where(t.c.id == row.id).values(system=system))
        vars(row)["system"] = system
    if system is not None and R.link_token_hash(row):
        await db.execute(update(t).where(t.c.id == row.id).values(link_token_prefix=None, link_token_hash=None))
        vars(row)["link_token_prefix"] = vars(row)["link_token_hash"] = None


async def _no_open_operation(db, row) -> None:
    """A member cannot move to another system with an operation open on its
    Pinpoint instance (the operator would act on an instance it no longer is)."""
    from app.db import schema_features
    from app.models import RegionalOperation

    if row.id and await schema_features.has(db, "regional_operations"):
        if (await db.execute(select(RegionalOperation.id).where(
                RegionalOperation.member_id == row.id, RegionalOperation.status.in_(O.OPEN)))).first():
            raise HTTPException(status_code=409, detail={
                "error": "operation_open", "message": "This member has an open operation. Wait for it or cancel it."})


async def _set_link_token(db, row, prefix: Optional[str], digest: Optional[str]) -> None:
    from sqlalchemy import update

    from app.models import RegionalMember

    t = RegionalMember.__table__
    await db.execute(update(t).where(t.c.id == row.id).values(link_token_prefix=prefix, link_token_hash=digest))
    await db.commit()
    vars(row)["link_token_prefix"], vars(row)["link_token_hash"] = prefix, digest


# A town this host runs or is setting up: its slug, kind and address follow
# the lifecycle, not the member form.
_HOSTED = (RH.PENDING, RH.PROVISIONING, RH.ACTIVE, RH.SUSPENDED)


def _hosted(row) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "error": "hosted", "message": f"{row.display_name} is hosted here. Use its town actions."})


async def _member(db, member_id: int):
    from app.models import RegionalMember

    row = (await db.execute(select(RegionalMember).where(RegionalMember.id == member_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Member not found")
    return (await _with_link_tokens(db, [row]))[0]


@router.get("/members")
async def list_members(db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.models import RegionalMember

    rows = (await db.execute(select(RegionalMember).order_by(
        RegionalMember.sort_order, RegionalMember.display_name))).scalars().all()
    await _with_link_tokens(db, rows)
    return [R.describe_member(r) for r in rows]


@router.post("/members", status_code=status.HTTP_201_CREATED)
async def create_member(body: R.MemberIn, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.models import RegionalMember

    if not body.slug or not body.display_name:
        raise HTTPException(status_code=422, detail="slug and display_name are required")
    if (await db.execute(select(RegionalMember).where(RegionalMember.slug == body.slug))).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="A member with this slug exists")
    row = RegionalMember(kind=body.kind or "member", aliases=[], road_categories=[], color="#6366f1", sort_order=0)
    system = _apply(row, body)
    await _require_system_column(db, system)
    await _one_host_agency(db, row)
    db.add(row)
    await db.flush()
    await _write_extras(db, row, system)
    await db.commit()
    await db.refresh(row)
    details = {"member_id": row.id, "slug": row.slug, "kind": row.kind}
    if system:
        details["system"] = system["provider"]
    await _audit(db, admin, "regional_member_created", details)
    return R.describe_member(row)


@router.put("/members/{member_id}")
async def update_member(member_id: int, body: R.MemberIn, db: AsyncSession = Depends(get_db),
                        admin=Depends(get_current_admin)):
    from app.models import RegionalMember

    row = await _member(db, member_id)
    if RH.state(row) in _HOSTED and any(
            f in body.model_fields_set and getattr(body, f) not in (None, getattr(row, f))
            for f in ("slug", "kind", "base_url", "system")):
        raise _hosted(row)
    if body.slug and body.slug != row.slug:
        if (await db.execute(select(RegionalMember).where(RegionalMember.slug == body.slug))).scalar_one_or_none():
            raise HTTPException(status_code=409, detail="A member with this slug exists")
    before = R.describe_member(row)
    had_key, had_token = bool(row.api_key_encrypted), bool(R.link_token_hash(row))
    system = _apply(row, body)
    await _require_system_column(db, system)
    if system is not None and before["system"] is None:
        await _no_open_operation(db, row)
    await _one_host_agency(db, row)
    await _write_extras(db, row, system)
    await db.commit()
    await db.refresh(row)
    after = R.describe_member(row)
    changed = sorted(k for k in R.MEMBER_FIELDS + ("system",) if before.get(k) != after.get(k))
    details = {"member_id": row.id, "slug": row.slug, "changed": changed}
    if "system" in changed:
        details["system"] = system["provider"] if system else None
    if had_key and not row.api_key_encrypted:
        details["key_cleared"] = True
    if had_token and not R.link_token_hash(row):
        details["link_cleared"] = True
    await _audit(db, admin, "regional_member_updated", details)
    return after


@router.delete("/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_member(member_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await _member(db, member_id)
    if RH.state(row) in _HOSTED:
        raise _hosted(row)
    slug = row.slug
    await db.delete(row)
    await db.commit()
    await _audit(db, admin, "regional_member_deleted", {"member_id": member_id, "slug": slug})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ApiKeyIn(BaseModel):
    api_key: str = Field(..., min_length=16, max_length=128)


@router.put("/members/{member_id}/api-key")
async def set_member_key(member_id: int, body: ApiKeyIn, db: AsyncSession = Depends(get_db),
                         admin=Depends(get_current_admin)):
    from app.core.encryption import encrypt

    row = await _member(db, member_id)
    if row.kind != "member":
        raise HTTPException(status_code=422, detail="Only members have a front door key")
    if R.is_external(row):
        raise _external_refused(row, "front door key")
    row.api_key_encrypted = encrypt(body.api_key.strip())
    await db.commit()
    await db.refresh(row)
    await _audit(db, admin, "regional_member_key_set", {"member_id": row.id, "slug": row.slug})
    return R.describe_member(row)


@router.delete("/members/{member_id}/api-key")
async def clear_member_key(member_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await _member(db, member_id)
    if row.api_key_encrypted:
        row.api_key_encrypted = None
        await db.commit()
        await db.refresh(row)
        await _audit(db, admin, "regional_member_key_cleared", {"member_id": row.id, "slug": row.slug})
    return R.describe_member(row)


@router.post("/members/{member_id}/link-token", status_code=status.HTTP_201_CREATED)
async def issue_link_token(member_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """A new link token for a member (transfers): answered once, only its hash
    kept, replacing any previous one. The member's admin pastes it into their
    own Pinpoint; the front door matches it against the hash in /hub-config."""
    from app.db import schema_features
    from app.services import open311_keys

    row = await _member(db, member_id)
    if row.kind != "member":
        raise HTTPException(status_code=422, detail="Only members have a link token")
    if R.is_external(row):
        raise _external_refused(row, "link token")
    if not await schema_features.has(db, "regional_members", "link_token_hash"):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")
    plaintext, prefix, digest = open311_keys.generate_key()
    await _set_link_token(db, row, prefix, digest)
    await _audit(db, admin, "regional_member_link_token_issued",
                 {"member_id": row.id, "slug": row.slug, "token_prefix": prefix})
    return {"token": plaintext}


@router.delete("/members/{member_id}/link-token")
async def revoke_link_token(member_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await _member(db, member_id)
    if R.link_token_hash(row):
        prefix = vars(row).get("link_token_prefix")
        await _set_link_token(db, row, None, None)
        await _audit(db, admin, "regional_member_link_token_revoked",
                     {"member_id": row.id, "slug": row.slug, "token_prefix": prefix})
    return R.describe_member(row)


@router.post("/members/{member_id}/check")
async def check_member(member_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await _member(db, member_id)
    if R.is_external(row):
        # Nothing to call: the console has no access to another system.
        return {"state": "external", "provider": R.member_system(row)["provider"], "reachable": None,
                "version": None, "key": None, "sharing": None,
                "checked_at": datetime.now(timezone.utc).isoformat()}
    if row.kind != "member" or not row.base_url:
        raise HTTPException(status_code=422, detail="Only members with an address can be checked")
    return await R.check_member(row.base_url, _decrypt_or_none(row.api_key_encrypted))


# ---------------------------------------------------------------------------
# Agreements
# ---------------------------------------------------------------------------

class AgreementIn(BaseModel):
    member_id: Optional[int] = None
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    status: Optional[Literal["draft", "active", "expired", "ended"]] = None
    signed_on: Optional[datetime] = None
    renews_on: Optional[datetime] = None
    notes: Optional[str] = Field(None, max_length=5000)


async def _agreement(db, agreement_id: int):
    from app.models import RegionalAgreement

    row = (await db.execute(select(RegionalAgreement).where(
        RegionalAgreement.id == agreement_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Agreement not found")
    return row


async def _names(db) -> dict:
    from app.models import RegionalMember

    return dict((await db.execute(select(RegionalMember.id, RegionalMember.display_name))).all())


@router.get("/agreements")
async def list_agreements(member_id: Optional[int] = None, db: AsyncSession = Depends(get_db),
                          admin=Depends(get_current_admin)):
    from app.models import RegionalAgreement

    q = select(RegionalAgreement).order_by(RegionalAgreement.renews_on.is_(None), RegionalAgreement.renews_on,
                                           RegionalAgreement.id)
    if member_id is not None:
        q = q.where(RegionalAgreement.member_id == member_id)
    names = await _names(db)
    return [R.describe_agreement(r, names.get(r.member_id)) for r in (await db.execute(q)).scalars().all()]


@router.post("/agreements", status_code=status.HTTP_201_CREATED)
async def create_agreement(body: AgreementIn, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.models import RegionalAgreement

    if body.member_id is None or not body.title:
        raise HTTPException(status_code=422, detail="member_id and title are required")
    await _member(db, body.member_id)
    row = RegionalAgreement(member_id=body.member_id, title=body.title, status=body.status or "draft",
                            signed_on=body.signed_on, renews_on=body.renews_on, notes=body.notes,
                            updated_by=_actor_name(admin))
    db.add(row)
    await db.commit()
    await db.refresh(row)
    await _audit(db, admin, "regional_agreement_created",
                 {"agreement_id": row.id, "member_id": row.member_id, "status": row.status})
    return R.describe_agreement(row, (await _names(db)).get(row.member_id))


@router.put("/agreements/{agreement_id}")
async def update_agreement(agreement_id: int, body: AgreementIn, db: AsyncSession = Depends(get_db),
                           admin=Depends(get_current_admin)):
    row = await _agreement(db, agreement_id)
    if body.member_id is not None:
        await _member(db, body.member_id)
    changed = []
    for field in ("member_id", "title", "status", "signed_on", "renews_on", "notes"):
        value = getattr(body, field)
        if field in body.model_fields_set and (value is not None or field in ("signed_on", "renews_on", "notes")):
            if getattr(row, field) != value:
                setattr(row, field, value)
                changed.append(field)
    row.updated_by = _actor_name(admin)
    await db.commit()
    await db.refresh(row)
    await _audit(db, admin, "regional_agreement_updated", {"agreement_id": row.id, "changed": changed})
    return R.describe_agreement(row, (await _names(db)).get(row.member_id))


@router.delete("/agreements/{agreement_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agreement(agreement_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await _agreement(db, agreement_id)
    await db.delete(row)
    await db.commit()
    await _audit(db, admin, "regional_agreement_deleted", {"agreement_id": agreement_id})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/agreements/{agreement_id}/document")
async def upload_agreement_document(agreement_id: int, file: UploadFile = File(...),
                                    db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    row = await _agreement(db, agreement_id)
    content = await file.read(MAX_DOCUMENT_BYTES + 1)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=413, detail="The document is larger than 10 MB")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Upload a PDF")
    name = (file.filename or "agreement.pdf").replace("/", "_").replace("\\", "_")[:255]
    row.document, row.document_name, row.updated_by = content, name, _actor_name(admin)
    await db.commit()
    await db.refresh(row)
    await _audit(db, admin, "regional_agreement_document_uploaded", {
        "agreement_id": row.id, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()})
    return R.describe_agreement(row, (await _names(db)).get(row.member_id))


@router.get("/agreements/{agreement_id}/document")
async def download_agreement_document(agreement_id: int, db: AsyncSession = Depends(get_db),
                                      admin=Depends(get_current_admin)):
    row = await _agreement(db, agreement_id)
    if row.document is None:
        raise HTTPException(status_code=404, detail="No document")
    safe = "".join(c for c in (row.document_name or "agreement.pdf") if c.isalnum() or c in "._- ") or "agreement.pdf"
    return Response(content=row.document, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff"})


@router.delete("/agreements/{agreement_id}/document")
async def delete_agreement_document(agreement_id: int, db: AsyncSession = Depends(get_db),
                                    admin=Depends(get_current_admin)):
    row = await _agreement(db, agreement_id)
    if row.document is not None:
        row.document, row.document_name, row.updated_by = None, None, _actor_name(admin)
        await db.commit()
        await db.refresh(row)
        await _audit(db, admin, "regional_agreement_document_removed", {"agreement_id": row.id})
    return R.describe_agreement(row, (await _names(db)).get(row.member_id))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

async def _settings_row(db):
    from app.models import RegionalSettings

    return (await db.execute(select(RegionalSettings).order_by(RegionalSettings.id).limit(1))).scalar_one_or_none()


async def read_settings(db) -> R.RegionalSettingsModel:
    row = await _settings_row(db)
    try:
        return R.RegionalSettingsModel.model_validate((row.data if row else None) or {})
    except ValueError:
        logger.error("stored regional settings do not validate; using defaults")
        return R.RegionalSettingsModel()


@router.get("/settings")
async def get_settings_(db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    return (await read_settings(db)).model_dump()


async def _no_external_roles(db, body: R.RegionalSettingsModel) -> None:
    """The portal and road owners are Pinpoint instances the front door files
    with; a member on another system cannot be named as either."""
    from app.models import RegionalMember

    named = {body.frontdoor.portal_member} | {o.member for o in body.road_owners.values()}
    named.discard(None)
    if not named:
        return
    rows = await _with_link_tokens(db, (await db.execute(select(RegionalMember).where(
        RegionalMember.slug.in_(named)))).scalars().all())
    external = sorted(r.slug for r in rows if R.is_external(r))
    if external:
        raise HTTPException(status_code=422, detail={
            "error": "external_system", "members": external,
            "message": "A member on another system cannot be the portal or a road owner"})


@router.put("/settings")
async def put_settings(body: R.RegionalSettingsModel, db: AsyncSession = Depends(get_db),
                       admin=Depends(get_current_admin)):
    from app.models import RegionalSettings

    await _no_external_roles(db, body)
    before = (await read_settings(db)).model_dump()
    after = body.model_dump()
    row = await _settings_row(db)
    if row is None:
        row = RegionalSettings(data=after, updated_by=_actor_name(admin))
        db.add(row)
    else:
        row.data, row.updated_by = after, _actor_name(admin)
    await db.commit()
    changed = sorted(k for k in after if before.get(k) != after.get(k))
    details = {"changed": changed}
    if before["frontdoor"]["enabled"] != after["frontdoor"]["enabled"]:
        details["frontdoor_enabled"] = after["frontdoor"]["enabled"]
    await _audit(db, admin, "regional_settings_updated", details)
    return after


# ---------------------------------------------------------------------------
# Front door tokens and config
# ---------------------------------------------------------------------------

class HubTokenIn(BaseModel):
    label: Optional[str] = Field(None, max_length=100)


def _describe_token(t) -> dict:
    return {"id": t.id, "label": t.label, "token_prefix": t.token_prefix, "created_by": t.created_by,
            "created_at": t.created_at, "last_used_at": t.last_used_at, "revoked_at": t.revoked_at,
            "status": "revoked" if t.revoked_at else "active"}


@router.get("/hub-tokens")
async def list_hub_tokens(db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.models import RegionalHubToken

    rows = (await db.execute(select(RegionalHubToken).order_by(RegionalHubToken.id.desc()))).scalars().all()
    return [_describe_token(t) for t in rows]


@router.post("/hub-tokens", status_code=status.HTTP_201_CREATED)
async def create_hub_token(body: HubTokenIn, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.models import RegionalHubToken
    from app.services import open311_keys

    plaintext, prefix, digest = open311_keys.generate_key()
    row = RegionalHubToken(label=body.label, token_prefix=prefix, token_hash=digest, created_by=_actor_name(admin))
    db.add(row)
    await db.commit()
    await db.refresh(row)
    await _audit(db, admin, "regional_hub_token_created", {"token_id": row.id, "token_prefix": prefix})
    return {**_describe_token(row), "token": plaintext}


@router.post("/hub-tokens/{token_id}/revoke")
async def revoke_hub_token(token_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from app.models import RegionalHubToken

    row = (await db.execute(select(RegionalHubToken).where(RegionalHubToken.id == token_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Token not found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(row)
        await _audit(db, admin, "regional_hub_token_revoked", {"token_id": row.id, "token_prefix": row.token_prefix})
    return _describe_token(row)


async def require_hub_token(request: Request, authorization: str = Header(default=""),
                            db: AsyncSession = Depends(get_db)):
    """Bearer front-door token on a direct (unproxied) request, or 404/401."""
    from app.models import RegionalHubToken
    from app.services import open311_keys

    if any(h in request.headers for h in _PROXY_HEADERS):
        raise HTTPException(status_code=404, detail="Not Found")
    scheme, _, presented = authorization.partition(" ")
    presented = presented.strip()
    if scheme.lower() != "bearer" or not presented or len(presented) > 128:
        raise HTTPException(status_code=401, detail="Token required")
    wanted = open311_keys.hash_key(presented)
    rows = (await db.execute(select(RegionalHubToken).where(
        RegionalHubToken.token_prefix == presented[:open311_keys.PREFIX_LENGTH]))).scalars().all()
    match = None
    for row in rows:
        if hmac.compare_digest(str(row.token_hash or ""), wanted) and match is None:
            match = row
    if match is None or match.revoked_at is not None:
        raise HTTPException(status_code=401, detail="Invalid token")
    match.last_used_at = datetime.now(timezone.utc)
    await db.commit()
    return match


@router.get("/hub-config")
async def hub_config(db: AsyncSession = Depends(get_db), token=Depends(require_hub_token)):
    from app.models import RegionalMember

    settings = await read_settings(db)
    members = await _with_link_tokens(db, (await db.execute(select(RegionalMember))).scalars().all())
    body = R.build_hub_config(settings, members, _decrypt_or_none)
    return Response(content=json.dumps(body, default=str), media_type="application/json",
                    headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Hosting operations (docs/design/regional-operations.md)
# ---------------------------------------------------------------------------

class OperationIn(BaseModel):
    member_id: int
    kind: Literal["upgrade", "rollback", "restart", "recovery_link", "provision", "suspend", "resume", "decommission"]
    tag: Optional[str] = Field(None, max_length=128, pattern=r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
    reason: Optional[str] = Field(None, max_length=500)
    # decommission only: the member's display name, typed.
    confirm: Optional[str] = Field(None, max_length=200)


async def _operations_ready(db) -> None:
    from app.db import schema_features

    if not await schema_features.has(db, "regional_operations"):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")


async def _lifecycle_ready(db) -> None:
    if not await RH.ready(db):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")


async def _operation(db, operation_id: int):
    from app.models import RegionalOperation

    await _operations_ready(db)
    await O.expire_stale(db, operation_id=operation_id)
    row = await db.get(RegionalOperation, operation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Operation not found")
    return row


async def _describe_operations(db, rows):
    from app.models import RegionalMember, RegionalOperationStep

    ids = [r.id for r in rows]
    steps = {}
    if ids:
        for s in (await db.execute(select(RegionalOperationStep).where(
                RegionalOperationStep.operation_id.in_(ids)).order_by(RegionalOperationStep.id))).scalars().all():
            steps.setdefault(s.operation_id, []).append(s)
    members = {m.id: m for m in (await db.execute(select(RegionalMember).where(
        RegionalMember.id.in_({r.member_id for r in rows})))).scalars().all()} if rows else {}
    payloads = await RH.read_payloads(db, ids)
    return [O.describe(r, members.get(r.member_id), steps.get(r.id, []), payloads.get(r.id)) for r in rows]


def _conflict(error: str, message: str) -> HTTPException:
    return HTTPException(status_code=409, detail={"error": error, "message": message})


def _open_conflict() -> HTTPException:
    return _conflict("operation_open", "This member already has an open operation. Wait for it or cancel it.")


def _same_name(typed: Optional[str], name: str) -> bool:
    def norm(v):
        return " ".join((v or "").split()).casefold()

    return bool(norm(typed)) and norm(typed) == norm(name)


async def _has_open_operation(db, member_id: int) -> bool:
    from app.models import RegionalOperation

    return bool((await db.execute(select(RegionalOperation.id).where(
        RegionalOperation.member_id == member_id, RegionalOperation.status.in_(O.OPEN)))).first())


async def _last_provision_payload(db, member_id: int) -> Optional[dict]:
    from app.models import RegionalOperation

    last = (await db.execute(select(RegionalOperation.id).where(
        RegionalOperation.member_id == member_id, RegionalOperation.kind == "provision")
        .order_by(RegionalOperation.id.desc()).limit(1))).scalar_one_or_none()
    return (await RH.read_payloads(db, [last])).get(last) if last else None


async def _requested(db, admin, background, row, member, **extra) -> None:
    details = {"operation_id": row.id, "member_id": member.id, "slug": member.slug, "kind": row.kind,
               "tag": row.tag, **extra}
    await _audit(db, admin, "regional_operation_requested", details)
    background.add_task(O.notify_admins, "requested", row.id)


@router.get("/operations")
async def list_operations(member_id: Optional[int] = None, db: AsyncSession = Depends(get_db),
                          admin=Depends(get_current_admin)):
    from app.models import RegionalOperation

    await _operations_ready(db)
    await O.expire_stale(db)
    q = select(RegionalOperation).order_by(RegionalOperation.id.desc()).limit(200)
    if member_id is not None:
        q = q.where(RegionalOperation.member_id == member_id)
    return await _describe_operations(db, (await db.execute(q)).scalars().all())


@router.post("/operations", status_code=status.HTTP_201_CREATED)
async def create_operation(body: OperationIn, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                           admin=Depends(get_current_admin)):
    """Ask the host operator to act on one member. Runs only after a second
    admin approves; upgrade, rollback and restart only where the member
    allows it. Suspend, resume and decommission act on a town this host runs;
    provision here retries a town whose setup failed (new towns: POST /towns)."""
    from sqlalchemy.exc import IntegrityError

    from app.models import RegionalOperation
    from app.services.upgrades import actor_name

    await _operations_ready(db)
    member = await _member(db, body.member_id)
    current = RH.state(member)
    payload = None
    if body.kind in RH.LIFECYCLE_KINDS:
        await _lifecycle_ready(db)
        if body.kind == "provision":
            if current != RH.FAILED:
                raise _conflict("wrong_state", "Only a town whose setup failed can be set up again")
            payload = await _last_provision_payload(db, member.id)
            if not payload:
                raise _conflict("wrong_state", "Set up new towns with New town")
        elif current != RH.NEEDS[body.kind]:
            raise _conflict("wrong_state", f"{member.display_name} is {current or 'not hosted here'}")
        if body.kind == "decommission" and not _same_name(body.confirm, member.display_name):
            raise HTTPException(status_code=422, detail={"error": "confirm_mismatch",
                                                         "message": "Type the town's name to confirm"})
    else:
        if member.kind != "member":
            raise HTTPException(status_code=422, detail="Only members have an instance to operate")
        if R.is_external(member):
            raise _conflict("external_system", f"{member.display_name} runs another system: nothing to operate")
        if current is not None and current != RH.ACTIVE and body.kind in RH.NEED_ACTIVE:
            raise _conflict("not_active", f"{member.display_name} is {current}")
        if body.kind == "upgrade" and not body.tag:
            raise HTTPException(status_code=422, detail="Name the release to upgrade to")
    await O.expire_stale(db)
    if await _has_open_operation(db, member.id):
        raise _open_conflict()
    row = RegionalOperation(member_id=member.id, kind=body.kind, tag=body.tag if body.kind == "upgrade" else None,
                            reason=(body.reason or "").strip() or None, status=O.PENDING_APPROVAL,
                            requested_by=actor_name(admin))
    db.add(row)
    try:
        await db.flush()
        if payload is not None:
            await RH.write_payload(db, row.id, payload)
            await RH.move(db, member, RH.PENDING, before=current)
        await db.commit()
    except IntegrityError:  # another admin filed one at the same moment
        await db.rollback()
        raise _open_conflict()
    await db.refresh(row)
    await _requested(db, admin, background, row, member)
    return O.describe(row, member, [], payload)


class TownIn(BaseModel):
    model_config = {"extra": "forbid"}

    display_name: Optional[str] = Field(None, min_length=1, max_length=200)
    slug: Optional[str] = None
    municipality: Optional[str] = Field(None, max_length=200)
    color: Optional[str] = None
    phone: Optional[str] = Field(None, max_length=50)
    admin_email: Optional[str] = Field(None, max_length=255)
    from_member_id: Optional[int] = None
    reason: Optional[str] = Field(None, max_length=500)

    @field_validator("slug")
    @classmethod
    def _slug(cls, v):
        if v is not None and not RH.TOWN_SLUG.match(v):
            raise ValueError("slug must be lowercase letters, digits or - (up to 41)")
        return v

    @field_validator("color")
    @classmethod
    def _color(cls, v):
        if v is not None and not R.COLOR.match(v):
            raise ValueError("color must be #rrggbb")
        return v

    @field_validator("admin_email")
    @classmethod
    def _email(cls, v):
        if v is None or not v.strip():
            return None
        v = v.strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v):
            raise ValueError("admin_email must be an email address")
        return v


@router.post("/towns", status_code=status.HTTP_201_CREATED)
async def request_town(body: TownIn, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                       admin=Depends(get_current_admin)):
    """Ask the host operator to set up a town: a new member row, or an existing
    non-participating row converted (its contacts kept). Waits for a second
    admin like any operation."""
    from sqlalchemy.exc import IntegrityError

    from app.models import RegionalMember, RegionalOperation
    from app.services.upgrades import actor_name

    await _operations_ready(db)
    await _lifecycle_ready(db)
    template = (await read_settings(db)).town_hostname_template
    if not template:
        raise _conflict("no_hostname_template", "Set the new town address in Settings first")
    if body.from_member_id is not None:
        row = await _member(db, body.from_member_id)
        if row.kind != "non_member":
            raise _conflict("not_convertible", f"{row.display_name} already takes part")
        if RH.state(row) not in (None, RH.DECOMMISSIONED):
            raise _hosted(row)
        if await _has_open_operation(db, row.id):
            raise _open_conflict()
        slug = body.slug or row.slug
        if not RH.TOWN_SLUG.match(slug):
            raise HTTPException(status_code=422, detail="Choose an ID of lowercase letters, digits or -")
    else:
        if not body.slug or not body.display_name:
            raise HTTPException(status_code=422, detail="slug and display_name are required")
        row, slug = None, body.slug
    if (await db.execute(select(RegionalMember.id).where(
            RegionalMember.slug == slug, RegionalMember.id != (row.id if row else 0)))).first():
        raise _conflict("slug_taken", "A member with this ID exists")
    if row is None:
        row = RegionalMember(kind="member", slug=slug, display_name=body.display_name, aliases=[],
                             road_categories=[], color="#6366f1", sort_order=0)
        db.add(row)
    row.slug = slug
    for field in ("display_name", "municipality", "color", "phone"):
        if getattr(body, field) is not None:
            setattr(row, field, getattr(body, field))
    before = RH.state(row) if row is not None else None
    hostname = RH.hostname_for(template, slug)
    payload = {"display_name": row.display_name, "slug": slug, "municipality": row.municipality,
               "color": row.color, "phone": row.phone, "admin_email": body.admin_email,
               "from_member_id": body.from_member_id, "hostname": hostname}
    op = RegionalOperation(member_id=None, kind="provision", reason=(body.reason or "").strip() or None,
                           status=O.PENDING_APPROVAL, requested_by=actor_name(admin))
    try:
        await db.flush()
        op.member_id = row.id
        db.add(op)
        await db.flush()
        await RH.write_payload(db, op.id, payload)
        await RH.move(db, row, RH.PENDING, hostname=hostname, before=before)
        await db.commit()
    except IntegrityError:  # the same ID or an operation filed at the same moment
        await db.rollback()
        raise _conflict("slug_taken", "A member with this ID exists, or this town has an open operation")
    await db.refresh(row)
    await db.refresh(op)
    await _with_link_tokens(db, [row])
    await _requested(db, admin, background, op, row, hostname=hostname, from_member_id=body.from_member_id)
    return {"member": R.describe_member(row), "operation": O.describe(op, row, [], payload)}


@router.post("/operations/{operation_id}/approve")
async def approve_operation(operation_id: int, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                            admin=Depends(get_current_admin)):
    """A second admin's yes. Never the requester's own (409 same_person)."""
    from sqlalchemy import update

    from app.models import RegionalOperation
    from app.services.upgrades import actor_name

    row = await _operation(db, operation_id)
    if row.status != O.PENDING_APPROVAL:
        raise _conflict("not_pending", f"This operation is {row.status.replace('_', ' ')}, not waiting for approval")
    member = await _member(db, row.member_id)
    if R.is_external(member):
        raise _conflict("external_system", f"{member.display_name} runs another system: nothing to operate")
    who = actor_name(admin)
    if who == row.requested_by:
        await _audit(db, admin, "regional_operation_approval_refused", {"operation_id": row.id, "reason": "same_person"})
        raise _conflict("same_person", "You asked for this. A different admin must approve it.")
    result = await db.execute(update(RegionalOperation).where(
        RegionalOperation.id == row.id, RegionalOperation.status == O.PENDING_APPROVAL).values(
        status=O.APPROVED, approved_by=who).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        await db.rollback()
        raise _conflict("not_pending", "This operation changed while you were deciding. Refresh.")
    await db.commit()
    await db.refresh(row)
    await _audit(db, admin, "regional_operation_approved", {
        "operation_id": row.id, "member_id": row.member_id, "kind": row.kind, "tag": row.tag,
        "requested_by": row.requested_by})
    background.add_task(O.notify_admins, "approved", row.id)
    return (await _describe_operations(db, [row]))[0]


async def _undo_provision_request(db, row, member) -> Optional[str]:
    """A provision cancelled before it was claimed leaves the row as it was:
    a retry goes back to failed, a converted row to what it was (not hosted,
    or retired), a new row is deleted. Returns what happened (no commit)."""
    from sqlalchemy import delete

    from app.models import RegionalOperation

    hosting = RH.member_hosting(member) or {}
    before = hosting.get("before")
    payload = (await RH.read_payloads(db, [row.id])).get(row.id) or {}
    if before in (RH.FAILED, RH.DECOMMISSIONED):
        await RH.move(db, member, before)
        return before
    if payload.get("from_member_id"):
        await RH.write(db, member, None)
        return "not_hosted"
    await db.execute(delete(RegionalOperation).where(RegionalOperation.member_id == member.id))
    await db.delete(member)
    return "deleted"


@router.post("/operations/{operation_id}/cancel")
async def cancel_operation(operation_id: int, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Before the operator claims it. Stopping never needs a second person."""
    from sqlalchemy import update

    from app.models import RegionalOperation

    row = await _operation(db, operation_id)
    result = await db.execute(update(RegionalOperation).where(
        RegionalOperation.id == row.id, RegionalOperation.status.in_(O.CANCELLABLE)).values(
        status=O.CANCELLED, finished_at=O.now_utc()).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        await db.rollback()
        await db.refresh(row)
        raise _conflict("not_cancellable", f"This operation is {row.status.replace('_', ' ')}; "
                                           "only one the operator has not started can be cancelled")
    await db.refresh(row)
    described = (await _describe_operations(db, [row]))[0]
    details = {"operation_id": row.id, "member_id": row.member_id, "kind": row.kind}
    if row.kind == "provision" and await RH.ready(db):
        member = await _member(db, row.member_id)
        details["town"] = await _undo_provision_request(db, row, member)
    await db.commit()
    await _audit(db, admin, "regional_operation_cancelled", details)
    return described
