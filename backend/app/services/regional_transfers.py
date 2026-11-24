"""Transfers between members of a region: the parts both sides share.

A member (REGIONAL_ROLE=member) sends a report that belongs elsewhere through
its region's front door, which files it with the receiving member using the
front door's own key; members never hold each other's keys. Each side keeps a
request_transfers row so staff can follow the report across. See
docs/design/regional-transfers.md and app/api/regional_member.py.

The tables come from a migration that may not have run yet when this build
starts (expand-first, backend/MIN_DB_REVISION), so every read here asks
app/db/schema_features first and answers "transfers off" / "none" until they
exist.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import select

logger = logging.getLogger(__name__)

# The four optional fields a transfer adds to an Open311 POST requests.json.
INCOMING_FIELDS = ("transfer_from_name", "transfer_from_request_id", "transfer_from_url", "transfer_note")
FIELD_MAX = {"transfer_from_name": 200, "transfer_from_request_id": 100, "transfer_from_url": 500,
             "transfer_note": 1000}


def is_member() -> bool:
    from app.core.config import get_settings

    return get_settings().regional_role == "member"


async def read_partnership(db):
    """The one regional_partnership row, or None (none yet, or not migrated)."""
    from app.db import schema_features
    from app.models import RegionalPartnership

    if not await schema_features.has(db, "regional_partnership"):
        return None
    return (await db.execute(
        select(RegionalPartnership).order_by(RegionalPartnership.id).limit(1))).scalar_one_or_none()


async def accepts_transfers(db) -> bool:
    """Whether this town takes transfers now. Off on any failure: a read error
    must not open a path for reports the town did not agree to receive."""
    if not is_member():
        return False
    try:
        row = await read_partnership(db)
    except Exception as exc:
        logger.warning("could not read the regional partnership: %s", type(exc).__name__)
        return False
    return bool(row and row.accepts_transfers)


def tracking_url(origin: Optional[str], service_request_id: str) -> Optional[str]:
    """A request's public tracking link, as the resident portal builds it."""
    return f"{origin.rstrip('/')}/#track/{service_request_id}" if origin else None


async def record_incoming(db, request_pk: int, fields: Dict[str, str]) -> None:
    from app.models import RequestTransfer

    db.add(RequestTransfer(
        service_request_id=request_pk, direction="in",
        other_agency=fields.get("transfer_from_name") or "Another agency",
        other_request_id=fields.get("transfer_from_request_id"),
        other_tracking_url=fields.get("transfer_from_url"),
        note=fields.get("transfer_note")))
    await db.commit()


async def outgoing(db, request_pk: int):
    from app.models import RequestTransfer

    return (await db.execute(select(RequestTransfer).where(
        RequestTransfer.service_request_id == request_pk,
        RequestTransfer.direction == "out").limit(1))).scalar_one_or_none()


async def transfers_for(db, request_pk: int) -> List[Dict[str, Any]]:
    """The transfers on one request, oldest first, for the staff detail view.
    Never raises: the report is the point, the transfer line a nicety."""
    try:
        from app.db import schema_features
        from app.models import RequestTransfer

        if not await schema_features.has(db, "request_transfers"):
            return []
        rows = (await db.execute(select(RequestTransfer).where(
            RequestTransfer.service_request_id == request_pk).order_by(RequestTransfer.id))).scalars().all()
        # An outgoing row without a number is a send still in flight.
        rows = [r for r in rows if r.direction == "in" or r.other_request_id]
        return [{"direction": r.direction, "other_agency": r.other_agency, "other_request_id": r.other_request_id,
                 "other_tracking_url": r.other_tracking_url, "note": r.note, "created_at": r.created_at}
                for r in rows]
    except Exception as exc:
        logger.warning("Could not read transfers: %s", type(exc).__name__)
        return []
