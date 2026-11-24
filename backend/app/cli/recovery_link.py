"""Lockout recovery for a regional member: email a one-time admin sign-in link.

    python -m app.cli.recovery_link

Run by the host operator inside the member's backend container, after two
console admins asked for it and the member's own channel said a recovery
contact is set (docs/design/regional-operations.md). It:

1. refuses unless this is a regional member with a recovery contact
   (regional_partnership.recovery_email, set by the town's own admins);
2. finds or creates an admin account for that address and mints a one-time
   sign-in link valid for four hours (the onboarding link of the provisioning
   API: single purpose, single use);
3. emails the link to that address only;
4. records recovery_link_sent in the audit log and emails every active admin
   that it happened;
5. prints only "sent to r***@example.org". The link is never printed or logged.

Exit codes: 0 sent; 3 no recovery contact, or not a regional member; 1 error.
"""
from __future__ import annotations

import asyncio
import sys

LINK_HOURS = 4
NO_CONTACT = 3


async def run() -> tuple:
    """(exit code, the one line to print)."""
    from app.api.provisioning import find_or_create_admin, make_onboarding_link
    from app.api.system import public_origin
    from app.db.session import SessionLocal
    from app.services import account_expiry, regional_transfers as T
    from app.services.audit_service import AuditService
    from app.services.upgrades import email_admins

    if not T.is_member():
        return NO_CONTACT, "not a regional member"
    async with SessionLocal() as db:
        row = await T.read_partnership(db)
        address = (getattr(row, "recovery_email", None) or "").strip().lower() if row else ""
        if not address:
            return NO_CONTACT, "no recovery contact"
        masked = T.mask_email(address)
        origin = await public_origin(db)
        if not origin:
            return 1, "error: this instance has no public address to link to"
        user, created = await find_or_create_admin(db, address, full_name="Recovery administrator")
        await db.flush()
        if await account_expiry.ready(db):
            await account_expiry.write(db, user.id, None)  # an end date would refuse the link
        await db.commit()
        link = make_onboarding_link(origin, user, LINK_HOURS)
        user_id, username = user.id, user.username
        # Recorded now, before anything can fail: the account was just created
        # or reopened as an admin, and that must be in the audit log whether or
        # not the email goes out.
        await AuditService.log_event(db, event_type="recovery_account_prepared", success=True,
                                     username="system:recovery", user_id=user_id,
                                     details={"recipient": masked, "target_username": username,
                                              "account_created": created})

    async def link_email(db, town, L):
        return (f"{town}: your sign-in link", [
            L.lede("You are the recovery contact for this town's Pinpoint 311. Use this link to sign in "
                   "as an administrator."),
            L.button("Sign in", link),
            L.note(f"The link works once and expires in {LINK_HOURS} hours. If you did not expect it, "
                   "tell your administrators."),
        ])

    if await email_admins(link_email, to=[address], what="a recovery link") is not True:
        async with SessionLocal() as db:
            await AuditService.log_event(db, event_type="recovery_link_failed", success=False,
                                         username="system:recovery", user_id=user_id,
                                         details={"recipient": masked, "reason": "email not sent"})
        return 1, f"error: the email to {masked} could not be sent"

    async with SessionLocal() as db:
        await AuditService.log_event(db, event_type="recovery_link_sent", success=True,
                                     username="system:recovery", user_id=user_id,
                                     details={"recipient": masked, "target_username": username,
                                              "account_created": created, "expires_hours": LINK_HOURS})

    async def admin_notice(db, town, L):
        return (f"{town}: a recovery sign-in link was sent", [
            L.lede(f"At the regional host's request, a one-time administrator sign-in link was emailed to "
                   f"this town's recovery contact ({masked}). It expires in {LINK_HOURS} hours."),
            L.note("If you did not expect this, review the audit log and the recovery contact in the "
                   "admin console."),
        ])

    await email_admins(admin_notice, what="the recovery notice")
    return 0, f"sent to {masked}"


def main() -> int:
    try:
        code, line = asyncio.run(run())
    except Exception as exc:
        # The type only: a message could carry anything, the link included.
        code, line = 1, f"error: {type(exc).__name__}"
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
