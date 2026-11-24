# Regional hosting operations

Status: **in progress**, first part. Builds on docs/design/regional-console.md
and docs/design/secure-upgrades.md.

A host agency runs the servers for its members. The host's IT asks for
operations in the regional console; a second person approves; the **host
operator** (the existing `pinpoint-updater`, on the host, no listening port)
carries them out. A member's own system refuses anything the member has not
allowed. Nothing here names a place.

This part covers: upgrade, rollback, restart and lockout recovery, two-person
approval, the member's "host may operate" switch, the recovery contact, and
support accounts with an end date. Setting up, suspending and retiring
instances come next and will use the same queue.

## What already works and stays

Each member can already run the updater against its own console: a member
admin requests an upgrade in Version control, another admin approves, and the
updater on the host runs it (backup, signed images, migrate, health check,
rollback). On a hosted member the host installs that updater once for all its
members. **That stays the default: the member approves each upgrade.**

The new queue is for operations the **host** starts. They run only where the
member switched "Host may operate" on.

## Console (REGIONAL_ROLE=host)

### `regional_operations`

| Field | Type | Notes |
|---|---|---|
| id | int | |
| member_id | int | FK regional_members (kind member), cascade |
| kind | `upgrade` \| `rollback` \| `restart` \| `recovery_link` | |
| tag | str? | upgrade only: a release tag the operator knows |
| reason | str? | ≤500, shown in the log |
| status | `pending_approval` \| `approved` \| `running` \| `succeeded` \| `failed` \| `refused` \| `cancelled` | |
| requested_by, approved_by | str | approved_by must differ from requested_by |
| claimed_at, lease_expires_at, finished_at | datetime? | |
| outcome | str? | short machine word, e.g. `succeeded`, `rolled_back`, `not_allowed` |
| message | str? | ≤1000, for people |
| created_at, updated_at | | |

`regional_operation_steps`: id, operation_id (FK, cascade), at, step (str 50),
status (`ok` \| `failed` \| `info`), detail (str ≤1000). Same shape the
updater already reports for upgrade requests.

### Admin API (`/api/regional`, host role, admin)

| Method and path | Notes |
|---|---|
| `GET /operations` | newest first; `?member_id=`; each with its steps |
| `POST /operations` | `{member_id, kind, tag?, reason?}` → `pending_approval`. One open operation (pending, approved or running) per member: 409 otherwise |
| `POST /operations/{id}/approve` | a different admin than the requester (409 `same_person`); fresh sign-in is the UI's job |
| `POST /operations/{id}/cancel` | before it is claimed |

Every write is audited, and every operation request and approval is emailed
to all console admins (reuse the upgrade-request email).

### Operator channel (`/api/internal/regional`, host role)

Same fences as `/api/internal/updater`: an **updater token** of the console
(`Authorization: Bearer`, the existing `updater_tokens` table and
`require_updater_token`), and 404 for any request that came through a proxy.

| Method and path | Notes |
|---|---|
| `GET /operations` | approved operations not yet claimed, oldest first: `[{id, member: slug, kind, tag, reason, requested_by, approved_by}]` |
| `POST /operations/{id}/claim` | exactly one wins (409 for others); sets running, lease 10 min |
| `POST /operations/{id}/heartbeat` | renews the lease |
| `POST /operations/{id}/steps` | `{step, status, detail}` |
| `POST /operations/{id}/outcome` | `{status: succeeded \| failed \| refused, outcome, message}` |

A running operation whose lease ran out is marked failed (`lost_track`) when
next read.

## Member (REGIONAL_ROLE=member)

`regional_partnership` gains:

| Field | Type | Notes |
|---|---|---|
| host_operations | bool | default false: "Host may operate": upgrade, roll back and restart this instance at the host's request |
| recovery_email | str? | Where a lockout-recovery link goes. Never sent to the host. |

Both are on `GET/PUT /api/regional/partnership` (admin), and changes are audited
and emailed to all the member's admins.

The member's updater channel gains `GET /api/internal/updater/grants` →
`{host_operations: bool, recovery_contact_set: bool}` (same token and fences as
the rest of that channel). The operator asks it before every host operation.

### Lockout recovery: `python -m app.cli.recovery_link`

Run by the operator inside the member's backend container. It:

1. refuses unless `recovery_email` is set (exit 3, "no recovery contact");
2. finds or creates an **admin** account for that email and issues a
   one-time sign-in link that expires in 4 hours (reuse the onboarding-link
   mechanism; single use);
3. emails the link to that address only;
4. records `recovery_link_sent` in the audit log and emails every active admin
   that it happened;
5. prints only `sent to r***@example.org` (masked). The link is never printed or
   logged.

### Support accounts with an end date

`users.expires_at` (nullable datetime). Sign-in and every authenticated
request refuse an account whose `expires_at` has passed, exactly as for an
inactive one. The admin user form (create and edit) gets an optional "End
date". A daily task deactivates expired accounts and audits it.
Expiry is checked where `is_active` is checked today (find the one place).

## Host operator (updater)

`instances.yml` gains an optional top-level `regional` block:

```yaml
regional:
  console: http://127.0.0.1:58018     # the console backend, loopback
  token_file: /etc/pinpoint-updater/regional.token
```

and each instance may name the member it is: `member: <slug>` (default: the
instance name).

On each pass, after the per-instance channels:

1. `GET {console}/api/internal/regional/operations`; for each, find the
   instance whose member matches (none: outcome `refused`/`unknown_member`).
2. Claim it. Ask the member's own channel `GET /api/internal/updater/grants`.
3. `upgrade` / `rollback` / `restart`: refuse (`not_allowed`) unless
   `host_operations`; otherwise run the existing engine path for that instance
   exactly as for a console request, with a reporter that posts steps and the
   outcome to the regional channel. Two-person approval was enforced by the
   console; the operator records both names.
4. `recovery_link`: refuse (`no_recovery_contact`) unless
   `recovery_contact_set`; otherwise run `python -m app.cli.recovery_link` in a
   one-off container of the member's backend image (or exec in the running
   backend), report the masked result.
5. Heartbeat while running. Never log tokens.
