"""Accounts with an end date (users.expires_at): support accounts and the like.

An account whose end date has passed is refused exactly as an inactive one,
at sign-in and on every authenticated request (app/core/auth.account_available),
and a daily task deactivates it and records that in the audit log.

The column comes from a migration that may not have run yet when this build
starts (expand-first, backend/MIN_DB_REVISION) and the users row is read
everywhere, so the ORM does not map it (models.User). Everything here asks
app/db/schema_features first and behaves as if no account had an end date
until the column exists.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

from sqlalchemy import select, update

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def has_passed(value, now: Optional[datetime] = None) -> bool:
    return isinstance(value, datetime) and _aware(value) <= (now or _now())


async def ready(db) -> bool:
    from app.db import schema_features

    return await schema_features.has(db, "users", "expires_at")


def _table():
    from app.models import User

    return User.__table__


async def read(db, user_ids: Iterable[int]) -> Dict[int, Optional[datetime]]:
    ids = [i for i in user_ids if i is not None]
    if not ids or not await ready(db):
        return {}
    c = _table().c
    return {uid: value for uid, value in (await db.execute(select(c.id, c.expires_at).where(c.id.in_(ids)))).all()}


async def attach(db, users):
    """Set each user's `expires_at` as a plain attribute (for responses)."""
    found = await read(db, [u.id for u in users])
    for u in users:
        vars(u)["expires_at"] = found.get(u.id)
    return users


async def write(db, user_id: int, value: Optional[datetime]) -> None:
    """Set or clear an end date (caller commits). Callers check ready() first."""
    t = _table()
    await db.execute(update(t).where(t.c.id == user_id).values(expires_at=value))


async def expired(db, user) -> bool:
    """Whether this account's end date has passed. False before the migration."""
    uid = getattr(user, "id", None)
    if uid is None:
        return False
    value = (await read(db, [uid])).get(uid)
    return has_passed(value)


async def deactivate_expired(db, now: Optional[datetime] = None) -> List[str]:
    """Deactivate every active account whose end date has passed, end its
    sessions and audit each. Returns the usernames."""
    from app.core.auth import revoke_user_sessions
    from app.models import User
    from app.services.audit_service import AuditService

    if not await ready(db):
        return []
    now = now or _now()
    c = _table().c
    ids = [uid for uid, value in (await db.execute(select(c.id, c.expires_at).where(
        c.expires_at.is_not(None), c.is_active.is_(True)))).all() if has_passed(value, now)]
    done: List[str] = []
    for uid in ids:
        user = await db.get(User, uid)
        if user is None or not user.is_active:
            continue
        user.is_active = False
        revoke_user_sessions(user)
        await db.commit()
        done.append(user.username)
        try:
            await AuditService.log_event(db, event_type="user_expired_deactivated", success=True,
                                         username="system:account-expiry", user_id=uid,
                                         details={"target_username": user.username})
        except Exception as exc:
            logger.warning("[Accounts] could not audit the expiry of %s: %s", uid, type(exc).__name__)
    return done
