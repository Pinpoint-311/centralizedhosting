# Transfers between agencies

Status: **in progress**. Builds on docs/design/regional-console.md.

Staff at one member can send a report that belongs to another member ("this is
a county road") to that member. The report is filed there as a new request,
with its description, location and photos; the original closes as "Referred to
another agency" with the new number and tracking link, so the resident is told
where it went. Both members must have switched transfers on in their own admin.

Nothing here names a place.

## Who talks to whom

```
member A (sends) --Bearer link token--> front door (hub) --B's front-door key--> member B (receives)
```

- The **front door** already holds every member's front-door key and already
  files reports with it (`hub/app/pinpoint.py` `submit`). Transfers reuse that
  path, so members never hold each other's keys.
- A member proves who it is to the front door with a **link token** issued by
  the console. The console stores only its hash; the member stores it encrypted.
- Each member enforces its own switches:
  - **sends transfers**: A's backend refuses to send unless on;
  - **accepts transfers**: B's backend refuses a transfer (403) unless on.
  The front door asks each member's status so staff only see members that accept.

## Data

### Console (host role)

`regional_members` gains `link_token_prefix` (str 16, null) and
`link_token_hash` (str 64, null). Same hashing as Open311 keys
(`open311_keys.generate_key` / `hash_key`: SHA-256 hex of the plaintext).

### Member (member role)

`regional_partnership` -- one row:

| Field | Type | Notes |
|---|---|---|
| id | int | |
| frontdoor_url | str? | The front door's address, e.g. `https://region.example`. |
| link_token_encrypted | text? | From the console, encrypted (`app.core.encryption`). Write-only. |
| sends_transfers | bool | default false |
| accepts_transfers | bool | default false |
| updated_by, updated_at | | |

`request_transfers` -- one row per transfer, on each side:

| Field | Type | Notes |
|---|---|---|
| id | int | |
| service_request_id | int | FK service_requests.id, cascade |
| direction | `out` \| `in` | |
| other_agency | str | The other member's display name |
| other_request_id | str? | Its request number |
| other_tracking_url | str? | |
| note | text? | The sender's note (shown to the resident) |
| created_by | str? | Staff username (out only) |
| created_at | datetime | |

New tables only, nothing changes on `service_requests`, so the migration is
additive and the previous build runs on the new schema.

## Member API

All under `/api/regional`, live only when `REGIONAL_ROLE=member` (404 otherwise).

| Method and path | Who | Body / answer |
|---|---|---|
| `GET /partnership` | admin | `{frontdoor_url, has_link_token, sends_transfers, accepts_transfers}` |
| `PUT /partnership` | admin | any of `frontdoor_url`, `sends_transfers`, `accepts_transfers` |
| `PUT /partnership/link-token` | admin | `{token}` |
| `DELETE /partnership/link-token` | admin | |
| `GET /partnership/status` | front door: `X-API-Key` = any live Open311 key of this member | `{accepts_transfers, sends_transfers}` |
| `GET /transfer/targets` | staff | relays the front door: `[{id, name}]` (members that accept, never itself) |
| `GET /transfer/targets/{id}/services` | staff | relays: `[{service_code, service_name}]` |
| `POST /transfer/{request_id}` | staff | `{target, service_code, note?, include_contact: true}` → `{service_request_id, agency, tracking_url}` |

`POST /transfer/{request_id}`:

1. Refuse unless `sends_transfers` and a link token and front door URL are set
   (409 `transfers_off`); 404 if the request is not visible to this staff user
   (same department scoping as the rest of the staff API); 409 `already_closed`
   if it is closed; 409 `already_transferred` if it has an `out` transfer.
2. Send to the front door `POST {frontdoor_url}/api/transfer` with
   `Authorization: Bearer <link token>`:
   `{target, service_code, description, address, lat, long, media_url: [...up to 3],
     preferred_language, from_request_id, from_tracking_url, note,
     first_name, last_name, email, phone}` (contact fields only if
   `include_contact`).
3. On success, record an `out` transfer and close the original through the
   normal status change (so the resident gets the usual email): status
   `closed`, `closed_substatus` `third_party`, completion message
   `Transferred to {agency}. New request {id}: {tracking_url}` followed by the
   note if any. Audit `request_transferred`.
4. Front door errors are passed back as 502 with a short message; nothing is
   closed unless the new request exists.

### Receiving

`POST /api/open311/v2/requests.json` (Open311, key required) accepts four
optional fields: `transfer_from_name`, `transfer_from_request_id`,
`transfer_from_url`, `transfer_note`. If any is present:

- `accepts_transfers` must be on, else 403 `{"error": "transfers_off"}`;
- the request is created with `source = "transfer"` and an `in` transfer row.

Staff see "Transferred from {agency} ({id})" with a link on the request.

## Console additions (host role)

| Method and path | Body / answer |
|---|---|
| `POST /api/regional/members/{id}/link-token` | member kind only; answers `{token}` once; replaces any previous one |
| `DELETE /api/regional/members/{id}/link-token` | |

`describe_member` gains `has_link_token`. `GET /hub-config` adds
`link_token_hash` to each member in `config.members` (only when set).

## Front door (hub)

Accepts `link_token_hash` on members (optional). New routes, which work
whether or not the resident front door is enabled:

| Method and path | Answer |
|---|---|
| `GET /api/transfer/targets` | Bearer link token → caller member. Members other than the caller whose status says `accepts_transfers` (status fetched with each member's key from `/api/regional/partnership/status`, cached 60 s; unreachable = left out): `[{id, name}]` |
| `GET /api/transfer/targets/{id}/services` | that member's categories, from the existing services cache |
| `POST /api/transfer` | files into `target` with the existing `submit`, adding `transfer_from_name` (caller's display name), `transfer_from_request_id`, `transfer_from_url` (`from_tracking_url`), `transfer_note`. Answers `{service_request_id, agency, tracking_url}` (tracking URL as the front door builds it today). Records the new id in the front door's id index, like a resident submission. |

The caller is refused (403) as a target. Rate-limited per caller. Body size as
for resident submissions (photos).
