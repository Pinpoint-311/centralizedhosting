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

---

# Part 2: town lifecycle (set up, suspend, resume, decommission)

Status: **in progress**. The host creates and retires the towns it hosts from
the console. The web console never touches Docker: it records the request, a
second admin approves, and the host operator does the work and reports each
step. Nothing here names a place.

Learned from the earlier hosting panel (kept as ideas, not code): an
idempotent step pipeline that reports each step; one open operation per town;
separate suspend and decommission states; typing the town's name to confirm.
Fixed here: decommission always writes an encrypted archive first and only
runs on a suspended town; only the host operator holds Docker; no
placeholder steps that report work that did not happen.

## States

`regional_members.hosting` (JSON, nullable, unmapped like `system`; additive
migration, read through schema_features). Null = not hosted by this host (all
existing members). Otherwise:

```json
{"state": "pending|provisioning|active|suspended|decommissioned|failed",
 "hostname": "town.example.org", "since": "<iso8601>",
 "archive": {"ref": "<operator's archive id>", "kept_until": "<date>"}}
```

| From | Operation | To (on success) | On failure |
|---|---|---|---|
| (none) / non_member row | provision | active | failed |
| failed | provision (retry) | active | failed |
| active | suspend | suspended | active |
| suspended | resume | active | suspended |
| suspended | decommission | decommissioned | suspended |

`pending` = requested, not approved; `provisioning` = claimed. Upgrade,
rollback and restart need `active` (or null hosting) as today. One open
operation per member still applies.

Front door (`build_hub_config`): a member whose hosting state is not `active`
(or null) is emitted as a **non-member** with its contacts; `suspended` adds
the note "Temporarily unavailable." and `decommissioned` none. A pending or
failed brand-new town is emitted as a non-member too.

## Console API (host role, admin)

`regional_operations` gains `payload` (JSON, nullable, additive) and kinds
`provision`, `suspend`, `resume`, `decommission`.

| Method and path | Notes |
|---|---|
| `POST /api/regional/towns` | `{display_name, slug, municipality?, color?, phone?, admin_email?, from_member_id?}`. `from_member_id` = an existing **non_member** row to convert (its contacts are kept). Otherwise a new row `kind=member`. Sets `hosting={state: pending}` and creates a `provision` operation (`pending_approval`) whose payload is the fields above plus `hostname` computed from the host setting `town_hostname_template` (console settings, e.g. `{slug}.example.org`; 409 `no_hostname_template` if unset). Slug rules as members; 409 if a member or pending town has it. |
| `POST /api/regional/operations` | also accepts `suspend` (needs state active), `resume` (suspended), `decommission` (suspended; body must carry `confirm` equal to the member's display_name, else 422 `confirm_mismatch`). Upgrade/rollback/restart refused (409 `not_active`) when hosting state is set and not active. |
| cancel / approve | as today. Cancelling a `provision` before claim: a converted row goes back to `hosting=null`; a new row is deleted. |
| `GET /api/regional/settings` / `PUT` | add `town_hostname_template` (str ≤200, must contain `{slug}`, host only, no scheme). |

Every write audited; requests and approvals emailed to admins as today.

Operator channel additions (`/api/internal/regional`, same fences):

| Method and path | Notes |
|---|---|
| `GET /operations` | rows now include `payload` (provision only; never secrets) |
| `POST /operations/{id}/provisioned` | provision only, while running: `{base_url, public_url, api_key}`. The console stores `api_key` encrypted exactly like a front door key set by an admin, sets `base_url`, `public_url`, `kind=member`, system null, and `hosting.hostname`. Never echoed, never logged, never audited in clear. |
| `POST /operations/{id}/outcome` | as today. On `succeeded` the console moves `hosting.state` per the table; on failure per the table. A `decommission` outcome may carry `archive: {ref, kept_until}` which is stored. On decommission success the row becomes `kind=non_member`, `api_key_encrypted`, `base_url`, link token cleared; contacts kept. |

## Town side: `python -m app.cli.regional_join`

Run by the operator inside a new town's backend container (exec). Arguments:
`--frontdoor-url`, `--key-name` (default "Regional front door"),
`--key-contact`, `--starter-services` (flag). It:

1. creates an **updater token** (the existing updater_tokens table) for the
   host operator;
2. creates an Open311 API key named `--key-name` with "can also read shared
   reports", and turns sharing on;
3. sets `regional_partnership`: frontdoor_url, `host_operations=true`;
4. with `--starter-services`, and only if the town has no services yet, adds a
   small generic starter set (pothole, streetlight, storm drain, graffiti,
   missed trash pickup, sign, tree, other) the town edits later;
5. prints ONE JSON line to stdout: `{"updater_token": "...", "api_key": "..."}`
   and nothing else on stdout. Exits 3 if any of it already exists (re-run
   safety: tells the operator to stop, does not create twins).

Audited in the town as `regional_join`.

## Host operator

`instances.yml` `regional` block gains an optional `provision`:

```yaml
regional:
  console: http://127.0.0.1:58018
  token_file: /etc/pinpoint-updater/regional.token
  provision:
    template_dir: /etc/pinpoint-updater/town-template   # release/docker-compose.yml, docker-compose.override.yml.tmpl, env.tmpl, site.caddy.tmpl
    root: /srv/pinpoint                  # town dir = {root}/{prefix}{slug}
    prefix: town-                        # also the compose project prefix
    release_lock: /etc/pinpoint-updater/town-release.lock  # images new towns start on
    ports: 56500-56899                   # loopback ports handed out, 4 per town
    caddy_dir: /etc/caddy/towns          # one generated file per town, owned by the operator
    caddy_reload: [docker, exec, caddy, caddy, reload, --config, /etc/caddy/Caddyfile, --adapter, caddyfile]
    instances_dir: /etc/pinpoint-updater/instances.d    # generated instance entries + tokens (0600)
    archive_dir: /var/lib/pinpoint-updater/archive
    archive_key_file: /etc/pinpoint-updater/archive.key  # 32 random bytes; archives are AES-GCM
    archive_days: 90
    frontdoor_url: http://hub:8080      # given to regional_join
    starter_services: true
```

Instances from `instances_dir/*.yml` are merged into the config at load
(same validation; a name clash is a config error).

Templates use `{slug} {project} {hostname} {dir} {db_port} {redis_port}
{backend_port} {frontend_port}` and, in env.tmpl only, generated secrets
`{db_password} {secret_key} {admin_password}` (urlsafe random). Rendered `.env`
is 0600. Secrets never appear in logs, steps or reports.

### provision steps (each reported `{step, status, detail}`)

1. `validate`: payload fields, slug free (dir, project, caddy file, instance
   entry), template present, ports available.
2. `render`: dir, release compose copied, override + `.env` + `release.lock`
   rendered.
3. `start`: `docker compose ... up -d`, wait until backend healthy (entrypoint
   migrates).
4. `join`: exec `regional_join`; keep the JSON in memory only.
5. `register`: write `instances_dir/{slug}.yml` (+ `{slug}.token` 0600).
6. `route`: write `caddy_dir/{prefix}{slug}.caddy`, run `caddy_reload`.
7. `verify`: public `https://{hostname}/api/health/quick` 200 (retry ≤3 min).
8. `report`: `POST /operations/{id}/provisioned`.

Any failure after `render`: undo in reverse (remove caddy file + reload,
instance entry, `compose down --volumes`, dir), report the failing step and
outcome `failed`.

### suspend / resume
Suspend: `compose stop`; replace the town's caddy file with a 503 "This
service is temporarily unavailable." block; reload. Data kept. Resume: restore
the site block, `compose start`, wait healthy, verify.

### decommission (only from suspended)
1. `archive`: `pg_dump -Fc` from the db container + tar of the town dir's
   `.env` and `release.lock` + uploads volume if any, into one AES-GCM file
   `archive_dir/{slug}-{utc}.ppa` (0600) with a sha256 manifest; verify it
   decrypts. Refuse to continue if this fails.
2. `remove`: `compose down --volumes`, delete the dir, caddy file (reload),
   instance entry + token.
3. report outcome with `archive: {ref: "<file name>", kept_until: today+archive_days}`.
A daily `pinpoint-updater prune-archives` deletes archives past kept_until.

No grants check for suspend/resume/decommission: they are hosting-contract
actions on towns this host set up (hosting set), guarded by two people, the
typed name and the archive. Upgrade/rollback/restart keep the member's
"Host may operate" switch, which provisioning turns on and the town can turn off.

## Console screens

- Members: **New town** button. Modal: "Existing town" select (non-participating
  rows) or new; Name, ID, Name in boundary data, Colour, Phone, Admin email.
  Shows the address it will get (from the template). Submit → "Waiting for
  approval".
- Member rows with hosting show a chip: Setting up / Hosted / Suspended /
  Retired / Failed, and while an operation runs, its live step list.
- Row menu for hosted towns: Suspend, Resume, Decommission. Decommission asks
  for the town's name typed and says what happens (archive kept N days).
- Settings: "New town address" (`town_hostname_template`).
