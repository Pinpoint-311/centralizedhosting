"""The host operator's channel on the regional console: /api/internal/regional/*.

The operator (the existing pinpoint-updater, on the host) takes approved
hosting operations from here, runs them against the member's instance after
asking the member's own channel (GET /api/internal/updater/grants) whether it
may, and reports steps and the outcome. See docs/design/regional-operations.md.

Same fences as /api/internal/updater (app/api/updater_internal.py), whose
require_updater_token this reuses: a live updater token of the console, 404
for any request that came through a reverse proxy, 404 in managed mode. And
404 anywhere but the console (REGIONAL_ROLE=host).

None of these routes can start anything: an operation exists only because two
console admins asked for it, and the member refuses what it did not allow.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.regional import require_host
from app.api.updater_internal import require_updater_token
from app.db.session import get_db
from app.services import regional_operations as O
from app.services.upgrades import clip

router = APIRouter(dependencies=[Depends(require_host)])


def _actor(token) -> str:
    return f"updater:{token.token_prefix}"


async def _ready(db) -> None:
    from app.db import schema_features

    if not await schema_features.has(db, "regional_operations"):
        raise HTTPException(status_code=503, detail="The database has not been migrated yet")


@router.get("/operations")
async def operator_operations(db: AsyncSession = Depends(get_db), token=Depends(require_updater_token)):
    """Approved operations not yet claimed, oldest first."""
    from app.models import RegionalMember, RegionalOperation

    await _ready(db)
    await O.expire_stale(db)
    rows = (await db.execute(
        select(RegionalOperation, RegionalMember.slug).join(RegionalMember, RegionalMember.id == RegionalOperation.member_id)
        .where(RegionalOperation.status == O.APPROVED).order_by(RegionalOperation.id))).all()
    return [{"id": op.id, "member": slug, "kind": op.kind, "tag": op.tag, "reason": op.reason,
             "requested_by": op.requested_by, "approved_by": op.approved_by} for op, slug in rows]


async def _get(db, operation_id: int):
    from app.models import RegionalOperation

    await _ready(db)
    await O.expire_stale(db, operation_id=operation_id)
    op = await db.get(RegionalOperation, operation_id)
    if op is None:
        raise HTTPException(status_code=404, detail="No such operation")
    return op


async def _running(db, operation_id: int, **values):
    """Renew the lease of an operation still running (one conditional
    UPDATE), with any other values; 409 if it is not running, including one
    whose lease already ran out (a late report is never applied)."""
    from app.models import RegionalOperation

    op = await _get(db, operation_id)
    seen = op.status
    result = await db.execute(update(RegionalOperation).where(
        RegionalOperation.id == op.id, RegionalOperation.status == O.RUNNING).values(
        lease_expires_at=O.lease_until(), **values).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"Operation {operation_id} is {seen}, not running")
    return op


@router.post("/operations/{operation_id}/claim")
async def operator_claim(operation_id: int, db: AsyncSession = Depends(get_db), token=Depends(require_updater_token)):
    """Exactly one claim wins (one conditional UPDATE); the others get 409."""
    from app.models import RegionalOperation

    op = await _get(db, operation_id)
    now = O.now_utc()
    result = await db.execute(update(RegionalOperation).where(
        RegionalOperation.id == op.id, RegionalOperation.status == O.APPROVED).values(
        status=O.RUNNING, claimed_at=now, lease_expires_at=O.lease_until(now))
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        await db.rollback()
        await db.refresh(op)
        raise HTTPException(status_code=409, detail=f"Operation {operation_id} is {op.status}, not claimable")
    await db.commit()
    await O.audit(db, "regional_operation_claimed", _actor(token),
                  details={"operation_id": op.id, "member_id": op.member_id, "kind": op.kind})
    return {"claimed": True, "id": op.id, "lease_minutes": O.LEASE_MINUTES}


@router.post("/operations/{operation_id}/heartbeat")
async def operator_heartbeat(operation_id: int, db: AsyncSession = Depends(get_db), token=Depends(require_updater_token)):
    await _running(db, operation_id)
    await db.commit()
    return {"ok": True}


class StepIn(BaseModel):
    # `name` too: the shape the updater reports for upgrade requests.
    step: str = Field(..., min_length=1, max_length=50, validation_alias=AliasChoices("step", "name"))
    status: Literal["ok", "failed", "info"]
    detail: Optional[str] = None


@router.post("/operations/{operation_id}/steps")
async def operator_step(operation_id: int, body: StepIn, db: AsyncSession = Depends(get_db),
                      token=Depends(require_updater_token)):
    from app.models import RegionalOperationStep

    op = await _running(db, operation_id)
    db.add(RegionalOperationStep(operation_id=op.id, step=body.step, status=body.status,
                                 detail=clip(body.detail, 1000), at=O.now_utc()))
    await db.commit()
    return {"ok": True}


class OutcomeIn(BaseModel):
    status: Literal["succeeded", "failed", "refused"]
    outcome: str = Field(..., pattern=O.OUTCOME_PATTERN)
    message: Optional[str] = None


@router.post("/operations/{operation_id}/outcome")
async def operator_outcome(operation_id: int, body: OutcomeIn, db: AsyncSession = Depends(get_db),
                         token=Depends(require_updater_token)):
    """How it ended. A running operation takes any final status; an approved
    one the operator refuses without claiming (an unknown member) takes
    `refused` only."""
    from app.models import RegionalOperation

    op = await _get(db, operation_id)
    allowed = (O.RUNNING, O.APPROVED) if body.status == O.REFUSED else (O.RUNNING,)
    result = await db.execute(update(RegionalOperation).where(
        RegionalOperation.id == op.id, RegionalOperation.status.in_(allowed)).values(
        status=body.status, outcome=body.outcome, message=clip(body.message, 1000), finished_at=O.now_utc(),
        lease_expires_at=None).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        await db.rollback()
        await db.refresh(op)
        raise HTTPException(status_code=409, detail=f"Operation {operation_id} is {op.status}; "
                                                    "this report was not applied")
    await db.commit()
    await db.refresh(op)
    await O.audit(db, "regional_operation_finished", _actor(token), success=op.status == O.SUCCEEDED,
                  failure_reason=None if op.status == O.SUCCEEDED else (op.message or op.outcome)[:255],
                  details={"operation_id": op.id, "member_id": op.member_id, "kind": op.kind,
                           "status": op.status, "outcome": op.outcome})
    return {"ok": True, "status": op.status}
