"""Towns a regional host runs: set up, suspend, resume, decommission.

The console records each request; a second admin approves; the host operator
(pinpoint-updater) does the work over /api/internal/regional/* and reports.
The console never touches Docker. See docs/design/regional-operations.md,
"Part 2: town lifecycle".

A member's hosting is one JSON value in regional_members.hosting:

    {"state": "pending|provisioning|active|suspended|decommissioned|failed",
     "hostname": "...", "since": "<iso8601>",
     "archive": {"ref": "...", "kept_until": "<date>"}}

Null: not hosted by this host (every member before this feature). The column
and regional_operations.payload come from a later migration and are not
mapped by the ORM, so everything here asks app/db/schema_features first and
reads and writes them through the table.

Nothing here names a place.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional

from sqlalchemy import select, update

from app.services.upgrades import now_utc

PENDING, PROVISIONING, ACTIVE = "pending", "provisioning", "active"
SUSPENDED, DECOMMISSIONED, FAILED = "suspended", "decommissioned", "failed"
STATES = (PENDING, PROVISIONING, ACTIVE, SUSPENDED, DECOMMISSIONED, FAILED)

LIFECYCLE_KINDS = ("provision", "suspend", "resume", "decommission")
# The state each lifecycle operation (other than provision) starts from.
NEEDS = {"suspend": ACTIVE, "resume": SUSPENDED, "decommission": SUSPENDED}
# Where a finished operation leaves the town: (on success, on failure).
AFTER = {"provision": (ACTIVE, FAILED), "suspend": (SUSPENDED, ACTIVE),
         "resume": (ACTIVE, SUSPENDED), "decommission": (DECOMMISSIONED, SUSPENDED)}
# Operations on a running instance: only on an active town (or one not hosted here).
NEED_ACTIVE = ("upgrade", "rollback", "restart", "recovery_link")

SUSPENDED_NOTE = "Temporarily unavailable."

# A town's slug becomes a hostname label, a directory and a compose project:
# the member slug rules without "_" (not valid in a hostname).
TOWN_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,39}[a-z0-9])?$")
_HOSTNAME = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
PAYLOAD_FIELDS = ("display_name", "slug", "municipality", "color", "phone", "admin_email", "from_member_id",
                  "hostname")


def validate_template(value: Optional[str]) -> Optional[str]:
    """The host setting town_hostname_template: a hostname with {slug} in it,
    no scheme, port or path. Stored lower-case; "" clears it."""
    if value is None:
        return None
    value = value.strip().lower()
    if not value:
        return None
    if len(value) > 200:
        raise ValueError("town_hostname_template is longer than 200 characters")
    if "{slug}" not in value:
        raise ValueError("town_hostname_template must contain {slug}")
    if not _HOSTNAME.match(value.replace("{slug}", "town")):
        raise ValueError("town_hostname_template must be a host name only, e.g. {slug}.example.org")
    return value


def hostname_for(template: Optional[str], slug: str) -> Optional[str]:
    return template.replace("{slug}", slug) if template else None


# ---------------------------------------------------------------------------
# The hosting value on a member row
# ---------------------------------------------------------------------------

def member_hosting(row) -> Optional[Dict[str, Any]]:
    """The member's hosting, if attached (see attach); None: not hosted here."""
    value = vars(row).get("hosting")
    return value if isinstance(value, dict) and value.get("state") in STATES else None


def state(row) -> Optional[str]:
    h = member_hosting(row)
    return h["state"] if h else None


def on_front_door(row) -> bool:
    """A member the front door may file with: not hosted here, or active."""
    return state(row) in (None, ACTIVE)


async def ready(db) -> bool:
    """Both columns of the lifecycle migration exist."""
    from app.db import schema_features

    return (await schema_features.has(db, "regional_members", "hosting")
            and await schema_features.has(db, "regional_operations", "payload"))


async def attach(db, rows: Iterable) -> None:
    """Put each member's hosting on the row as a plain attribute."""
    from app.db import schema_features
    from app.models import RegionalMember

    rows = list(rows)
    if not rows or not await schema_features.has(db, "regional_members", "hosting"):
        return
    t = RegionalMember.__table__
    found = dict((await db.execute(select(t.c.id, t.c.hosting).where(t.c.id.in_([m.id for m in rows])))).all())
    for m in rows:
        vars(m)["hosting"] = found.get(m.id)


async def write(db, row, hosting: Optional[Dict[str, Any]]) -> None:
    """Store the member's hosting (no commit)."""
    from app.models import RegionalMember

    t = RegionalMember.__table__
    await db.execute(update(t).where(t.c.id == row.id).values(hosting=hosting))
    vars(row)["hosting"] = hosting


async def move(db, row, new_state: str, **extra) -> Dict[str, Any]:
    """Set the member's state (and since); keep hostname and archive.
    `before` (the state a pending provision came from, for cancel) lasts only
    while pending."""
    h = dict(member_hosting(row) or {})
    h.pop("before", None)
    h.update({"state": new_state, "since": now_utc().isoformat()}, **extra)
    await write(db, row, h)
    return h


# ---------------------------------------------------------------------------
# An operation's payload
# ---------------------------------------------------------------------------

async def read_payloads(db, ids: Iterable[int]) -> Dict[int, Optional[dict]]:
    from app.db import schema_features
    from app.models import RegionalOperation

    ids = list(ids)
    if not ids or not await schema_features.has(db, "regional_operations", "payload"):
        return {}
    t = RegionalOperation.__table__
    return dict((await db.execute(select(t.c.id, t.c.payload).where(t.c.id.in_(ids)))).all())


async def write_payload(db, operation_id: int, payload: Optional[dict]) -> None:
    from app.models import RegionalOperation

    t = RegionalOperation.__table__
    await db.execute(update(t).where(t.c.id == operation_id).values(payload=payload))


# ---------------------------------------------------------------------------
# Transitions the operator's reports cause
# ---------------------------------------------------------------------------

async def on_claim(db, op) -> None:
    """A claimed provision is provisioning (no commit)."""
    if op.kind != "provision" or not await ready(db):
        return
    from app.models import RegionalMember

    member = await db.get(RegionalMember, op.member_id)
    if member is not None:
        await attach(db, [member])
        await move(db, member, PROVISIONING)


async def on_finish(db, op, succeeded: bool, archive: Optional[dict] = None) -> Optional[str]:
    """Move the town per the state table once a lifecycle operation ended
    (no commit). Returns the new state, or None if nothing moved."""
    if op.kind not in LIFECYCLE_KINDS or not await ready(db):
        return None
    from app.models import RegionalMember

    member = await db.get(RegionalMember, op.member_id)
    if member is None:
        return None
    await attach(db, [member])
    to = AFTER[op.kind][0 if succeeded else 1]
    extra = {"archive": archive} if archive else {}
    if op.kind == "provision" and not succeeded:
        # The operator undid what it set up: nothing left to reach.
        member.api_key_encrypted = member.base_url = member.public_url = None
        payload = (await read_payloads(db, [op.id])).get(op.id) or {}
        if payload.get("from_member_id"):
            member.kind = "non_member"
    if op.kind == "decommission" and succeeded:
        # Contacts stay; nothing of the instance does.
        member.kind = "non_member"
        member.api_key_encrypted = member.base_url = member.public_url = None
        member.is_host_agency = False
        await _clear_link_token(db, member)
    await move(db, member, to, **extra)
    return to


async def _clear_link_token(db, member) -> None:
    from app.db import schema_features
    from app.models import RegionalMember

    if await schema_features.has(db, "regional_members", "link_token_hash"):
        t = RegionalMember.__table__
        await db.execute(update(t).where(t.c.id == member.id).values(link_token_prefix=None, link_token_hash=None))
        vars(member)["link_token_prefix"] = vars(member)["link_token_hash"] = None
