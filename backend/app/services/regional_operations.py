"""Hosting operations the regional console's host asks for (REGIONAL_ROLE=host).

One console admin asks for an upgrade, rollback, restart or lockout-recovery
link for one member; a different admin approves; the host operator (the
existing pinpoint-updater) claims it over /api/internal/regional/*, asks the
member's own channel whether it is allowed, runs it and reports steps and the
outcome. See docs/design/regional-operations.md.

Rules shared by the admin routes (app/api/regional.py), the operator channel
(app/api/regional_operator.py) and the tests live here:

* one open operation (pending, approved or running) per member, enforced by
  a partial unique index as well as checked up front;
* the approver must differ from the requester;
* claims are a single conditional UPDATE, so exactly one claim wins;
* a running operation whose lease ran out becomes failed (lost_track) when
  next read, so a revived operator's late report is refused.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import select, update

from app.services.upgrades import aware, iso, now_utc

logger = logging.getLogger(__name__)

KINDS = ("upgrade", "rollback", "restart", "recovery_link", "provision", "suspend", "resume", "decommission")
PENDING_APPROVAL, APPROVED, RUNNING = "pending_approval", "approved", "running"
SUCCEEDED, FAILED, REFUSED, CANCELLED = "succeeded", "failed", "refused", "cancelled"
OPEN = (PENDING_APPROVAL, APPROVED, RUNNING)
CANCELLABLE = (PENDING_APPROVAL, APPROVED)
FINAL = (SUCCEEDED, FAILED, REFUSED)
STEP_STATUSES = ("ok", "failed", "info")
LEASE_MINUTES = 10
LOST_TRACK = "lost_track"
LOST_TRACK_MESSAGE = "The host operator stopped reporting; check the server"
TAG_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$"
OUTCOME_PATTERN = r"^[a-z0-9_]{1,32}$"


def lease_until(now: Optional[datetime] = None) -> datetime:
    return (now or now_utc()) + timedelta(minutes=LEASE_MINUTES)


def describe(op, member=None, steps: Optional[Iterable] = None, payload: Optional[dict] = None) -> Dict[str, Any]:
    d = {"id": op.id, "member_id": op.member_id, "member": getattr(member, "slug", None),
         "member_name": getattr(member, "display_name", None), "kind": op.kind, "tag": op.tag,
         "reason": op.reason, "status": op.status, "requested_by": op.requested_by,
         "approved_by": op.approved_by, "claimed_at": iso(op.claimed_at),
         "lease_expires_at": iso(op.lease_expires_at), "finished_at": iso(op.finished_at),
         "outcome": op.outcome, "message": op.message, "created_at": iso(op.created_at),
         "updated_at": iso(op.updated_at), "payload": payload}
    if steps is not None:
        d["steps"] = [{"at": iso(s.at), "step": s.step, "status": s.status, "detail": s.detail} for s in steps]
    return d


def what(op, member=None) -> str:
    """An operation as a person reads it: "Upgrade Alder Township to v1.9.0"."""
    name = getattr(member, "display_name", None) or getattr(member, "slug", None) or f"member {op.member_id}"
    return {"upgrade": f"Upgrade {name} to {op.tag}", "rollback": f"Roll back {name}",
            "restart": f"Restart {name}", "recovery_link": f"Send {name} a lockout-recovery link",
            "provision": f"Set up {name}", "suspend": f"Suspend {name}", "resume": f"Resume {name}",
            "decommission": f"Decommission {name}"}.get(op.kind, op.kind)


async def expire_stale(db, *, operation_id: Optional[int] = None, now: Optional[datetime] = None) -> List[int]:
    """Fail every running operation whose lease ran out; audit each. Each is
    one conditional UPDATE (still running, same lease), so a report that just
    renewed the lease wins."""
    from app.models import RegionalOperation

    now = now or now_utc()
    q = select(RegionalOperation).where(RegionalOperation.status == RUNNING)
    if operation_id is not None:
        q = q.where(RegionalOperation.id == operation_id)
    expired: List[int] = []
    for op in (await db.execute(q)).scalars().all():
        lease = aware(op.lease_expires_at)
        if lease is not None and lease > now:
            continue
        cond = [RegionalOperation.id == op.id, RegionalOperation.status == RUNNING,
                RegionalOperation.lease_expires_at.is_(None) if op.lease_expires_at is None
                else RegionalOperation.lease_expires_at == op.lease_expires_at]
        result = await db.execute(update(RegionalOperation).where(*cond).values(
            status=FAILED, outcome=LOST_TRACK, message=LOST_TRACK_MESSAGE, finished_at=now)
            .execution_options(synchronize_session=False))
        if result.rowcount == 1:
            expired.append(op.id)
            from app.services import regional_hosting

            await regional_hosting.on_finish(db, op, succeeded=False)
    if expired:
        await db.commit()
        for oid in expired:
            logger.warning("[Regional] operation %s: the host operator stopped reporting; marked failed", oid)
            await audit(db, "regional_operation_finished", "system:lease", success=False,
                        failure_reason=LOST_TRACK_MESSAGE,
                        details={"operation_id": oid, "status": FAILED, "outcome": LOST_TRACK})
    return expired


async def audit(db, event_type: str, username: str, *, success: bool = True, details: Optional[dict] = None,
                failure_reason: Optional[str] = None) -> None:
    """For the operator channel and the lease (no admin account to name)."""
    try:
        from app.services.audit_service import AuditService

        await AuditService.log_event(db, event_type=event_type, success=success, username=username,
                                     failure_reason=failure_reason, details=details or {})
    except Exception as exc:  # never fail a report over the audit write
        logger.warning("[Regional] could not audit %s: %s", event_type, type(exc).__name__)


async def notify_admins(kind: str, operation_id: int) -> None:
    """Email every console admin that an operation was requested or approved
    (kind: requested | approved). Never raises. Same sender, layout and one
    message per admin as the upgrade-request email."""
    from app.models import RegionalMember, RegionalOperation
    from app.services import upgrades as U

    async def compose(db, town, L):
        op = await db.get(RegionalOperation, operation_id)
        if op is None:
            return None
        member = await db.get(RegionalMember, op.member_id)
        title = what(op, member)
        rows = [("Operation", f"#{op.id}: {title}"), ("Requested by", op.requested_by), ("Reason", op.reason or "")]
        if kind == "approved":
            rows.append(("Approved by", op.approved_by))
            subject = f"{town}: {title} approved"
            lead = (f"{op.approved_by} approved this. The host operator runs it on its next pass"
                    + ("." if op.kind in ("provision", "suspend", "resume", "decommission")
                       else ", and only if the member allows it."))
        else:
            subject = f"{town}: {title} needs a second admin's approval"
            lead = (f"{op.requested_by} asked for this. It runs only after a different admin approves it "
                    "in the regional console.")
        return subject, [L.lede(lead), L.fields(rows),
                         L.note("If you did not expect this, cancel it in the regional console and review "
                                "the audit log.")]

    await U.email_admins(compose, what=f"regional operation {kind} {operation_id}")
