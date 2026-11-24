# Regional console

Status: **in progress** (front-door part). Hosting operations come later.

A host agency (a county, a state, a council of governments) can run Pinpoint
for a group of municipalities. Each municipality keeps its own complete
Pinpoint instance. The host runs:

- the **regional console**: an ordinary Pinpoint instance with
  `REGIONAL_ROLE=host`. Its admin console shows Members, Agreements, Front door,
  Users, Branding and Health; it has no resident portal, no staff queue and no
  Open311 intake. It is meant to be reachable only on the host's own network.
- optionally the **front door** (`hub/`): one location-first reporting site for
  all members. It reads its settings from the console.

Nothing here names a place. Every name, boundary, colour and contact is data
entered in the console.

## Roles

`REGIONAL_ROLE` (backend env), exposed as `regional_role` on the public
`GET /api/system/config` (next to `managed_mode`):

| Value | Meaning |
|---|---|
| `standalone` (default) | An ordinary Pinpoint instance. Every `/api/regional/*` route answers 404. |
| `member` | A municipality in a region. Uses existing features only for now: Open311 keys (the front door's key) and "share with partners". |
| `host` | The regional console. `/api/regional/*` is live; `/api/open311/*` answers 404. |

## Data (host role)

`regional_members` -- one row per place the front door knows about.

| Field | Type | Notes |
|---|---|---|
| id | int | |
| slug | str | `^[a-z0-9][a-z0-9_-]{0,40}$`, unique. The front door's member id. |
| kind | `member` \| `non_member` \| `agency` | member = has a Pinpoint instance; non_member = a municipality that doesn't take part (contacts only); agency = another body that owns roads (e.g. a state DOT) |
| display_name | str | |
| municipality | str? | Name as it appears in the boundary data. Null for the host agency and for agencies. |
| is_host_agency | bool | The host's own Pinpoint instance (its categories are offered across the area). At most one. |
| base_url | str? | member only. Internal address the front door calls. |
| public_url | str? | member only. Residents' portal. |
| color | str | `#rrggbb`, default `#6366f1` |
| phone, email, website | str? | |
| note | str? | Short line shown to residents (non_member/agency). |
| tool_name, tool_url | str? | non_member only: its own reporting tool, if any. |
| aliases | list[str] | Other names a member's routing rules use for it. |
| road_categories | list[str] | Category codes the member handles on roads it owns. |
| seal_url | str? | Image from the existing image upload. |
| has_api_key | bool | Read-only. The key itself is write-only and stored encrypted. |
| sort_order | int | |
| created_at, updated_at | datetime | |

`regional_agreements`

| Field | Type | Notes |
|---|---|---|
| id | int | |
| member_id | int | FK regional_members, cascade delete |
| title | str | |
| status | `draft` \| `active` \| `expired` \| `ended` | |
| signed_on, renews_on | date? | |
| notes | str? | |
| has_document | bool | Read-only. The signed PDF is stored in the database (max 10 MB), never in the public uploads folder. |
| document_name | str? | |
| updated_by, updated_at | | |

`system_settings.regional_settings` (JSON) -- everything else the front door needs:

```json
{
  "area": {"name": "…", "short_name": "…", "bbox": [minLng, minLat, maxLng, maxLat],
           "center": [lat, lng], "zoom": 11, "languages": ["en", "es"], "demo_banner": null},
  "frontdoor": {"enabled": false, "portal_member": "<slug>|null",
                "map_provider": "google|esri|azure|apple|null", "noindex": false},
  "road_owners": {"<owner code>": {"member": "<slug>"} | {"agency": "<slug>"}, ...},
  "category_aliases": {"<code>": "<code it counts as>"},
  "overview_days": 90
}
```

`road_owners` entries keep the front door's existing shape (`category_map`,
`category_map_by_member`, `default_category`).

`regional_hub_tokens` -- credentials the front door presents. Same storage as
Open311 keys and updater tokens: SHA-256 hash plus an 8-character prefix;
the plaintext is shown once.

## API (host role; admin unless stated)

All under `/api/regional`. Every write is recorded with `record_admin_action`.

| Method and path | Body / answer |
|---|---|
| `GET /members` | list of members (fields above) |
| `POST /members` | create; 409 on a duplicate slug |
| `PUT /members/{id}` | update (partial) |
| `DELETE /members/{id}` | delete |
| `PUT /members/{id}/api-key` | `{"api_key": "…"}`: the key the member issued to the front door |
| `DELETE /members/{id}/api-key` | forget it |
| `POST /members/{id}/check` | probe the member: `{"reachable", "version", "key": "ok"\|"invalid"\|"missing", "sharing": true\|false\|null, "checked_at"}` |
| `GET /agreements` | list (optional `?member_id=`) |
| `POST /agreements`, `PUT /agreements/{id}`, `DELETE /agreements/{id}` | |
| `POST /agreements/{id}/document` | multipart `file` (PDF, ≤10 MB) |
| `GET /agreements/{id}/document` | the PDF (admin) |
| `DELETE /agreements/{id}/document` | |
| `GET /settings`, `PUT /settings` | the `regional_settings` JSON, validated |
| `GET /hub-tokens`, `POST /hub-tokens`, `POST /hub-tokens/{id}/revoke` | `POST` answers the plaintext once |
| `GET /hub-config` | **hub token** (Bearer), not admin. Internal only: refused (404) when the request came through a reverse proxy, like `/api/internal/updater`. Answers the front door's config (below). |

### `GET /api/regional/hub-config`

The front door's `HubConfig` (see `hub/app/config.py`) without the parts that
stay with the front door's own deployment (`geodata`, `proxy_trusted_cidrs`,
`strings`), plus the keys:

```json
{
  "revision": "<sha256 of the payload>",
  "enabled": true,
  "config": {
    "county": {...area...},
    "members": {"<slug>": {"display_name", "municipality", "base_url", "public_url",
                           "api_key_env": "REGIONAL_KEY_<SLUG>", "color", "phone",
                           "road_categories", "is_county", "aliases", "seal_url"}},
    "non_members": {"<slug>": {"display_name", "phone", "website", "email", "note"}},
    "agencies": {"<slug>": {"name", "phone", "url", "note"}},
    "road_owners": {...}, "category_aliases": {...},
    "frontdoor": {"member", "map_provider"}, "noindex": false, "overview_days": 90
  },
  "api_keys": {"REGIONAL_KEY_<SLUG>": "<plaintext key>"}
}
```

`county` is the front door's existing name for the service area; the console
calls it `area`. Members without a key are left out of `members` (the front
door cannot file with them) and reported in `skipped`.

## Front door

- `HUB_CONSOLE_URL` + `HUB_CONSOLE_TOKEN` set: the front door fetches
  `/api/regional/hub-config` at start and every `HUB_CONSOLE_POLL_SECONDS`
  (default 60). On a new `revision` it validates the config, rebuilds its state
  and swaps it in. The last good answer is cached under `/data`, so a console
  outage never stops the front door; if the console is unreachable at start, the
  cache is used.
- Neither set: the existing `HUB_CONFIG` file, unchanged.
- `enabled: false`: resident pages show a short holding page; the API answers 503.
