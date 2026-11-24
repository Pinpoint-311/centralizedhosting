"""Beat entry: deactivate accounts whose end date has passed (users.expires_at).

Daily. Such an account is already refused at sign-in and on every request
(app/core/auth.account_available); this makes the user list say so and
records it in the audit log. The logic lives in
app.services.account_expiry.deactivate_expired.
"""

from __future__ import annotations

import logging

from app.core.celery_app import celery_app
from app.core.sanitize import sanitize_for_log

logger = logging.getLogger(__name__)


async def run_expiry_sweep() -> list:
    from app.db.session import SessionLocal
    from app.services import account_expiry

    async with SessionLocal() as db:
        return await account_expiry.deactivate_expired(db)


@celery_app.task(name="app.tasks.accounts.deactivate_expired_accounts")
def deactivate_expired_accounts():
    """Never raises, so a bad sweep cannot stop the beat."""
    import asyncio

    try:
        return {"deactivated": asyncio.run(run_expiry_sweep())}
    except Exception as exc:
        logger.error("[Accounts] expiry sweep could not run: %s", sanitize_for_log(str(exc)[:300]))
        return {"deactivated": [], "error": True}
