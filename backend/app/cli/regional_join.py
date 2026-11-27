"""Join a newly set-up town to its region's host.

    python -m app.cli.regional_join --frontdoor-url URL [--key-name NAME]
                                    [--key-contact EMAIL] [--starter-services]

Run by the host operator inside a new town's backend container while it
provisions the town (docs/design/regional-operations.md, "Part 2: town
lifecycle"). In one transaction it:

1. creates an updater token for the host operator;
2. creates an Open311 API key named --key-name that can also read shared
   reports, and turns partner sharing on;
3. sets the regional partnership: the front door's URL, and "host may
   operate" on;
4. with --starter-services, and only if the town has no services yet, adds a
   small generic starter set the town edits later.

It prints one JSON line to stdout, {"updater_token": ..., "api_key": ...},
and nothing else there; errors go to stderr. Neither secret is logged or
audited. Audited in the town as regional_join.

Exit codes: 0 joined; 3 already joined (a live updater token, a live key of
that name, or a front door URL exists: stop, nothing created); 2 bad
arguments; 1 any other error, including a town that is not a regional member.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
from typing import List, Optional, Tuple

ALREADY = 3
USAGE = 2
DEFAULT_KEY_NAME = "Regional front door"

# Generic starter categories (code, name, icon), edited by the town later.
STARTER_SERVICES = (
    ("POTHOLE", "Pothole", "Circle"),
    ("STREETLIGHT", "Streetlight out", "Lightbulb"),
    ("STORM_DRAIN", "Storm drain", "Droplets"),
    ("GRAFFITI", "Graffiti", "Spray"),
    ("MISSED_TRASH", "Missed trash pickup", "Trash2"),
    ("SIGN", "Sign problem", "SignpostBig"),
    ("TREE", "Tree problem", "TreePine"),
    ("OTHER", "Other", "HelpCircle"),
)


class Refused(Exception):
    def __init__(self, code: int, line: str):
        super().__init__(line)
        self.code, self.line = code, line


def _args(argv: Optional[List[str]]):
    p = argparse.ArgumentParser(prog="python -m app.cli.regional_join", add_help=True)
    p.add_argument("--frontdoor-url", required=True)
    p.add_argument("--key-name", default=DEFAULT_KEY_NAME)
    p.add_argument("--key-contact", default=None)
    p.add_argument("--starter-services", action="store_true")
    return p.parse_args(argv)


async def run(frontdoor_url: str, key_name: str = DEFAULT_KEY_NAME, key_contact: Optional[str] = None,
              starter_services: bool = False) -> Tuple[int, dict]:
    """(exit code, the secrets on success or {"error": ...})."""
    from sqlalchemy import func, select

    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models import Open311ApiKey, Open311Settings, RegionalPartnership, ServiceDefinition, UpdaterToken
    from app.services import open311_keys, regional_transfers as T, upgrades as U
    from app.services.audit_service import AuditService
    from app.services.regional import _http_url

    try:
        frontdoor_url = _http_url((frontdoor_url or "").strip(), "frontdoor_url")
    except ValueError:
        frontdoor_url = None
    if not frontdoor_url or len(frontdoor_url) > 500:
        return USAGE, {"error": "--frontdoor-url must be an http(s) URL"}
    key_name = (key_name or "").strip()
    if not key_name or len(key_name) > 200:
        return USAGE, {"error": "--key-name must be 1 to 200 characters"}
    contact = (key_contact or get_settings().initial_admin_email or "").strip().lower()
    if "@" not in contact or len(contact) > 254:
        return USAGE, {"error": "--key-contact must be an email address"}
    if not T.is_member():
        return 1, {"error": "not a regional member (REGIONAL_ROLE=member)"}

    async with SessionLocal() as db:
        if not await T.grants_ready(db):
            return 1, {"error": "the database has not been migrated yet"}
        partnership = await T.read_partnership(db)
        found = []
        if (await db.execute(select(UpdaterToken.id).where(UpdaterToken.revoked_at.is_(None)).limit(1))).first():
            found.append("updater token")
        if (await db.execute(select(Open311ApiKey.id).where(
                Open311ApiKey.name == key_name, Open311ApiKey.revoked_at.is_(None)).limit(1))).first():
            found.append("API key")
        if partnership is not None and partnership.frontdoor_url:
            found.append("front door URL")
        if found:
            return ALREADY, {"error": f"already joined ({', '.join(found)}); nothing created"}

        token, token_prefix, token_digest = U.generate_token()
        db.add(UpdaterToken(label="Regional host operator", token_prefix=token_prefix, token_hash=token_digest,
                            created_by="system:regional_join", created_at=U.now_utc()))
        key, key_prefix, key_digest = open311_keys.generate_key()
        db.add(Open311ApiKey(name=key_name, contact_email=contact, key_prefix=key_prefix, key_hash=key_digest,
                             can_read_shared=True, created_by="system:regional_join"))
        sharing = (await db.execute(select(Open311Settings).order_by(Open311Settings.id).limit(1))).scalar_one_or_none()
        if sharing is None:
            sharing = Open311Settings(allow_anonymous_submissions=False, jurisdiction_id=None)
            db.add(sharing)
        sharing.share_with_partners = True
        sharing.updated_by = "system:regional_join"
        if partnership is None:
            partnership = RegionalPartnership(sends_transfers=False, accepts_transfers=False)
            db.add(partnership)
        partnership.frontdoor_url = frontdoor_url
        partnership.updated_by = "system:regional_join"
        added = 0
        if starter_services and not (await db.execute(select(func.count(ServiceDefinition.id)))).scalar():
            for order, (code, name, icon) in enumerate(STARTER_SERVICES):
                db.add(ServiceDefinition(service_code=code, service_name=name, icon=icon, is_active=True,
                                         display_order=order))
                added += 1
        await db.flush()
        await T.write_grants(db, partnership, host_operations=True)
        await db.commit()
        await AuditService.log_event(db, event_type="regional_join", success=True, username="system:regional_join",
                                     details={"frontdoor_url": frontdoor_url, "updater_token_prefix": token_prefix,
                                              "api_key_prefix": key_prefix, "api_key_name": key_name,
                                              "can_read_shared": True, "share_with_partners": True,
                                              "host_operations": True, "starter_services": added})
    return 0, {"updater_token": token, "api_key": key}


def main(argv: Optional[List[str]] = None) -> int:
    try:
        args = _args(argv)
    except SystemExit as exc:  # argparse already wrote the usage to stderr
        return USAGE if exc.code else 0
    stdout = sys.stdout
    try:
        # Only the one JSON line goes to stdout; anything else a library
        # prints while this runs goes to stderr.
        with contextlib.redirect_stdout(sys.stderr):
            code, out = asyncio.run(run(args.frontdoor_url, args.key_name, args.key_contact, args.starter_services))
    except Exception as exc:
        # The type only: a message could carry anything, a secret included.
        code, out = 1, {"error": type(exc).__name__}
    if code == 0:
        stdout.write(json.dumps(out) + "\n")
        stdout.flush()
    else:
        print(f"error: {out.get('error')}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
