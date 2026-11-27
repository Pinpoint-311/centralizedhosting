"""The host operator: operations a regional console (REGIONAL_ROLE=host) asks
the host to carry out for its members (docs/design/regional-operations.md).

``RegionalOperationSource`` is ``HttpRequestSource`` pointed at the console's
operator channel (``/api/internal/regional/*``, the console's own updater
token): the same bounded client, redaction, retries, 409 handling and
heartbeat thread. Per operation:

1. ``GET /operations`` (approved, unclaimed, oldest first);
2. ``POST /operations/{id}/claim`` (one claim wins);
3. ask the MEMBER's own channel ``GET /api/internal/updater/grants`` with that
   instance's existing updater token. The member decides, not the host;
4. run it through the engine like a console request, reporting each step
   (``{step, status, detail}``) and the outcome
   (``{status, outcome, message}``) back to the console.

The console enforced two-person approval; the updater re-checks it
(``TwoPersonApproval`` over ``[requested_by, approved_by]``) and records both.

Part 2 (town lifecycle) adds ``provision``, ``suspend``, ``resume`` and
``decommission`` (pinpoint_updater/lifecycle.py). They never ask the member's
grants. A provision row carries ``payload`` (validated here; a bad one is
answered ``invalid_request`` before anything is created), and its result goes
back once through ``POST /operations/{id}/provisioned``. A decommission
outcome carries ``archive: {ref, kept_until}``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import httpx

from pinpoint_updater import __version__
from pinpoint_updater.config import ConfigError, MEMBER_SLUG_RE, validate_tag
from pinpoint_updater.lifecycle import LIFECYCLE_KINDS, validate_payload
from pinpoint_updater.models import FAILED, OK
from pinpoint_updater.redact import redact
from pinpoint_updater.reporting import Reporter
from pinpoint_updater.request_source import (MAX_REQUESTS_PER_PASS, HttpRequestSource, RequestSourceError,
                                             UpgradeRequest)

REGIONAL = "/api/internal/regional"
KINDS = ("upgrade", "rollback", "restart", "recovery_link", *LIFECYCLE_KINDS)
ENGINE_KINDS = ("upgrade", "rollback", "restart")
CONSOLE = "regional console"

# Outcome words that are a refusal (nothing was changed on purpose).
REFUSALS = {"refused", "not_confirmed", "locked", "not_allowed", "no_recovery_contact", "unknown_member",
            "grants_unavailable", "unsupported", "invalid_request",
            # town lifecycle: stopped before anything changed
            "not_configured", "not_hosted", "slug_in_use", "not_ready", "not_suspended", "archive_failed"}
SUCCESSES = {"succeeded", "noop"}


@dataclass
class RegionalOperation:
    id: str
    member: str
    kind: str
    tag: Optional[str]
    reason: Optional[str]
    requested_by: str
    approved_by: str
    # Set when the row was well-formed enough to answer but cannot run.
    invalid: Optional[str] = None
    # provision only: the validated payload (never secrets).
    payload: Optional[dict] = None

    def request(self, instance: str) -> UpgradeRequest:
        """The engine's view: a console request with both approvers recorded."""
        return UpgradeRequest(
            instance=instance, action=self.kind, tag=self.tag, requested_by=self.requested_by, source="regional",
            id=self.id, reason=self.reason, approvals=[a for a in (self.requested_by, self.approved_by) if a],
            policy="two_person",
        )


class RegionalOperationSource(HttpRequestSource):
    """The regional console's operator channel. ``members`` is the per-instance
    channel source (``HttpRequestSource``) the grants are read through."""

    name = "regional"
    prefix = REGIONAL

    def __init__(self, config, members: HttpRequestSource, **kw):
        super().__init__(config, **kw)
        self.members = members

    def enabled(self, instance: str = "") -> bool:
        return self.config.regional is not None

    def _client(self, key: str) -> httpx.Client:
        # One client, whatever the label: the console's URL and token.
        if CONSOLE not in self._clients:
            regional = self.config.regional
            token = regional.token()  # ConfigError if unreadable or world-readable
            if not token:
                raise ConfigError(f"regional.token_file {regional.token_file} is empty")
            self._clients[CONSOLE] = httpx.Client(
                base_url=regional.console, transport=self.transport, follow_redirects=False,
                timeout=httpx.Timeout(self.timeout, connect=min(5.0, self.timeout)),
                headers={"Authorization": f"Bearer {token}", "User-Agent": f"pinpoint-updater/{__version__}",
                         "Accept": "application/json"},
            )
        return self._clients[CONSOLE]

    def _channel(self, request: UpgradeRequest) -> str:
        return CONSOLE

    def _report_path(self, request: UpgradeRequest, kind: str) -> str:
        return f"/operations/{request.id}/{kind}"

    # -- the queue ---------------------------------------------------------------

    def operations(self) -> list[RegionalOperation]:
        if not self.enabled():
            return []
        body = self._call(CONSOLE, "GET", "/operations").json()
        rows = body.get("operations") if isinstance(body, dict) else body
        if not isinstance(rows, list):
            raise RequestSourceError(f"{CONSOLE}: /operations returned an unexpected shape")
        out = [op for op in (self._parse(row) for row in rows) if op is not None]
        return out[:MAX_REQUESTS_PER_PASS]

    def _parse(self, row: Any) -> Optional[RegionalOperation]:
        if not isinstance(row, dict):
            return None
        oid, member = str(row.get("id") or ""), row.get("member")
        if not (oid.isascii() and oid.isdigit() and len(oid) <= 18):
            self._log(f"{CONSOLE}: ignoring malformed operation {redact(str(row)[:200])}")
            return None
        op = RegionalOperation(
            id=oid, member=member if isinstance(member, str) else "", kind=str(row.get("kind") or ""),
            tag=row.get("tag") if isinstance(row.get("tag"), str) else None,
            reason=str(row["reason"])[:500] if row.get("reason") else None,
            requested_by=str(row.get("requested_by") or ""), approved_by=str(row.get("approved_by") or ""),
        )
        if not MEMBER_SLUG_RE.fullmatch(op.member):
            op.invalid = "the operation names no valid member"
        elif op.kind not in KINDS:
            op.invalid = f"this updater does not carry out {op.kind[:40]!r} operations"
        elif op.kind == "upgrade":
            try:
                validate_tag(op.tag or "")
            except ConfigError as exc:
                op.invalid = str(exc)
        elif op.kind == "provision":
            op.payload, why = validate_payload(row.get("payload"), op.member)
            if why:
                op.invalid = why
        if op.kind != "upgrade":
            op.tag = None
        return op

    def claim_operation(self, op_id: str) -> bool:
        return self._call(CONSOLE, "POST", f"/operations/{op_id}/claim", ok=(200, 404, 409)).status_code == 200

    def grants(self, instance: str) -> dict:
        """What the member allows, from its own channel. Raises
        RequestSourceError / ConfigError when it cannot be read."""
        if not self.members.enabled(instance):
            raise RequestSourceError(f"{instance}: no updater token_file, so the member's grants cannot be read")
        body = self.members._call(instance, "GET", "/grants").json()
        if not isinstance(body, dict):
            raise RequestSourceError(f"{instance}: /grants returned an unexpected shape")
        # Only a literal true grants anything.
        return {"host_operations": body.get("host_operations") is True,
                "recovery_contact_set": body.get("recovery_contact_set") is True}

    def reporter(self, request: UpgradeRequest) -> Reporter:
        return RegionalReporter(self, request)

    def provisioned(self, op_id: str, body: dict) -> None:
        """``POST /operations/{id}/provisioned`` with ``{base_url, public_url,
        api_key}``. Sent as is (``post`` would redact the key, which is
        registered as a secret); retried like an outcome. Errors carry the
        redacted response only."""
        for attempt in range(self.retries):
            try:
                self._call(CONSOLE, "POST", f"/operations/{op_id}/provisioned", json=body)
                return
            except RequestSourceError as exc:
                if attempt + 1 >= self.retries or " answered 4" in str(exc):
                    raise
                self._log(f"{exc}; retrying")
                self.sleep(2 ** attempt)


def _status(outcome: str) -> str:
    if outcome in SUCCESSES:
        return "succeeded"
    return "refused" if outcome in REFUSALS else "failed"


class RegionalReporter(Reporter):
    """Steps and the outcome in the console's shapes (and nothing more)."""

    def __init__(self, source: RegionalOperationSource, request: UpgradeRequest):
        self.source = source
        self.request = request

    def step(self, run, result):
        status = result.status if result.status in (OK, FAILED) else "info"
        self.source.post(self.request, "steps", {"step": result.name[:50], "status": status,
                                                 "detail": (result.detail or "")[:1000]})

    def finished(self, run, outcome):
        body = {"status": _status(outcome.outcome), "outcome": outcome.outcome[:32],
                "message": (outcome.summary or "")[:1000]}
        kept = outcome.data.get("archive")
        if isinstance(kept, dict) and kept.get("ref"):
            body["archive"] = {"ref": str(kept["ref"]), "kept_until": str(kept.get("kept_until") or "")}
        self.source.post(self.request, "outcome", body)
