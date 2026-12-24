# Abtal El Nile — API & Contracts

Dec 9, 2026 · @Mohamed Orfy

Abtal El Nile exposes two HTTP APIs and one event contract: a read-only public API under `/v1`, a curation API under `/curation/v1` for curators and editors, and versioned domain events on RabbitMQ. The OpenAPI spec is generated from code, committed to the repo, and checked for breaking changes on every pull request.

## Conventions

| Topic | Rule |
| --- | --- |
| Versioning | Major version in the path (`/v1`). Additive changes (new fields, endpoints, enum values documented as open) stay in `v1`; anything breaking needs `v2`, and `v1` keeps running for at least 6 months |
| Format | JSON, `snake_case` fields, timestamps in ISO 8601 UTC (`2026-04-08T14:30:00Z`), dates as `YYYY-MM-DD`. Durations in milliseconds as integers (`time_ms`) |
| Identifiers | Athletes are addressed by `slug` in URLs (`ahmed-elgendy`), everything else by UUID. A merged athlete's old slug answers `301` to the surviving one |
| Language | Every name field has `_ar` and `_en` variants. `Accept-Language: ar` or `?lang=ar` adds convenience fields (`display_name`) in that language; default English |
| Pagination | Cursor-based: `?limit=` (default 20, max 100) and `?cursor=`; responses carry `next_cursor` (null on the last page). No page numbers, so results stay stable while data changes |
| Filtering and sorting | Explicit query parameters per endpoint (`?sport=squash&gender=f`); `?sort=` accepts a documented list, prefix `-` for descending |
| Errors | RFC 9457 problem details (`application/problem+json`) with `type`, `title`, `status`, `detail`, `instance`, `trace_id`; validation errors add an `errors` list with JSON pointers |
| Public auth | Anonymous access allowed. An API key in `X-API-Key` raises rate limits; keys are issued by an admin and stored hashed |
| Curation auth | `Authorization: Bearer <token>` from Keycloak (OIDC). Roles in the token: `curator`, `editor`. The HTMX console (`/console`) signs in through the authorization code flow with PKCE (client `abtal-web`) and keeps the tokens server-side in a Redis session; the browser holds only a random session ID (`HttpOnly`, `SameSite=Lax`, `Secure` in production), and every `POST` carries the session's CSRF token |
| Rate limits | Anonymous: 60 requests per minute per IP. API key: 600 per minute. Headers `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset`; `429` with `Retry-After` when exceeded |
| Caching | Public `GET`s send `ETag` and `Cache-Control: public, max-age, stale-while-revalidate`; conditional requests answer `304`. Cloudflare caches by URL, and workers purge affected URLs on events |
| Idempotency | Every curation `POST` accepts `Idempotency-Key`; a repeated key within 24 h returns the first response instead of acting twice |
| Tracing | Every response carries `traceparent`-derived `X-Trace-Id`, also shown in error bodies, so a bug report leads straight to the trace |

## Public API

Read-only, published data only. Every endpoint is also behind an HTML page of the same shape, rendered by the same service call. Built in step 13: everything below except head-to-head and event matches (once matches are stored). The search's `age_group` filter matches athletes with a published result in a category of that age group, as each sport plug-in names it (`senior`, `junior`, `u19`, `u22`…); it was added before production. Search's `club` filter takes an organization ID. A superseded or retracted result leaves events, careers and rankings, but `GET /v1/results/{id}` still answers for it with its status and correction chain.

| Method and path | Returns | Edge cache |
| --- | --- | --- |
| `GET /v1/sports` | Sports with their disciplines, categories and current schema versions | 1 h |
| `GET /v1/sports/{sport}/schemas/{version}` | The JSON Schema for that sport's result or match payload (`?kind=result` or `match`) | 1 day |
| `GET /v1/athletes` | Search: `?q=` (Arabic or English), `sport`, `gender`, `age_group`, `governorate`, `club` | 60 s |
| `GET /v1/athletes/{slug}` | Profile: names, current club, sports, career timeline, latest results, current rankings, records held | 5 min, purged on events |
| `GET /v1/athletes/{slug}/results` | Career results, filter by `sport`, `season`, `level` | 5 min, purged |
| `GET /v1/athletes/{slug}/head-to-head/{opponent_slug}` | Matches between two athletes with a win-loss summary | 5 min, purged |
| `GET /v1/competitions` | Competitions, filter by `sport`, `season`, `level`, `country` | 5 min |
| `GET /v1/competitions/{id}` | Competition with its events | 5 min, purged |
| `GET /v1/events/{id}/results` | Placements in an event, with the sport payload | 5 min, purged |
| `GET /v1/events/{id}/matches` | Matches in an event, by round | 5 min, purged |
| `GET /v1/results/{id}` | One result with its source and correction chain (`supersedes`, `superseded_by`) | 1 h, purged |
| `GET /v1/rankings/{sport}/{discipline}/{category}` | National ranking for `?season=` (default current) | 10 min, purged |
| `GET /v1/records/{sport}` | Current national records; `?include_history=true` adds previous holders | 10 min, purged |
| `GET /health/live`, `GET /health/ready` | Liveness and readiness for Kubernetes; not cached, not public through Cloudflare | none |

## Curation API

Used by the HTMX curator console, scripts and integration tests. Editors can do everything curators can. Every call is audited.

| Method and path | Role | Does |
| --- | --- | --- |
| `POST /curation/v1/batches` | curator | Uploads a CSV (multipart) for one sport; returns `202` and a batch ID, parsing runs in a worker |
| `GET /curation/v1/batches/{id}` | curator | Batch status: staged, failed rows, progress |
| `POST /curation/v1/adapters/{source}/runs` | curator | Starts an adapter run now (a Kubernetes Job from the CronJob template); `?since=` limits the window |
| `GET /curation/v1/staged-results` | curator | Review queue, filter by `batch`, `review_status`, `match_status`, `sport` |
| `GET /curation/v1/staged-results/{id}` | curator | One staged result with its match candidates |
| `POST /curation/v1/staged-results` | curator | Enters one result by hand (US-10): the sport and the same fields as a CSV row. Refused with `422` `invalid-entry` listing every problem if it breaks a rule; otherwise staged in a `manual` batch with match suggestions and answers `201`. Its curator can't verify it |
| `PATCH /curation/v1/staged-results/{id}` | curator | Fixes payload or event details; re-validates against the sport schema |
| `POST /curation/v1/staged-results/{id}/match` | curator | Confirms an athlete (`athlete_id`) or creates a new one (`new_athlete`) |
| `POST /curation/v1/staged-results/{id}/verify` | editor | Marks verified; refused with `403` if the caller entered it |
| `POST /curation/v1/staged-results/{id}/reject` | editor | Rejects with a reason |
| `POST /curation/v1/publications` | editor | Publishes a list of verified staged results and matches; each one is its own transaction, and the response lists what succeeded |
| `GET /curation/v1/source-athletes` | curator | Pending rows grouped by source athlete (the source ID, or the name as written without one): rows, rows still unmatched, the athlete matched. Filter by `batch`, `sport` |
| `POST /curation/v1/source-athletes/matches` | curator | For every source ID still waiting, links the athlete holding that ID or creates one from what the source wrote, matching all their pending rows; each source athlete is its own transaction. One that looks like an existing athlete, has a one-word name, or whose rows disagree on gender or date of birth is skipped with the reason. Body `{batch?, sport?, athlete_external_id?}` |
| `GET /curation/v1/name-athletes` | curator | Pending rows without a source ID, grouped by sport and the name exactly as written: a `key` per group, rows, competitions, first and last dates, the gender the categories give, and `blocked` (why the group can't be created in bulk). Filter by `batch` and `sport`. |
| `POST /curation/v1/name-athletes/matches` | curator | For each `key` the curator chose (1–500), registers one athlete and matches all the group's rows, each group in its own transaction; returns athletes created, rows matched, and the groups left for a person with why. Names never match without this choice (domain model, "Athlete matching"). |
| `POST /curation/v1/approvals` | editor | Verifies and publishes every pending or verified row in the scope that this editor could verify and publish one by one, each in its own transaction, up to 300 per call (`remaining` says how many wait). Rows the caller entered, rows with problems and rows without an athlete are counted by reason and left. Same body as above |
| `POST /curation/v1/results/{id}/corrections` | editor | Publishes a corrected payload or rank as a new result superseding the old one. The body is the whole corrected result (`rank`, `payload`) with a `reason` and, optionally, a new `source_url`; answers `201` with the new result |
| `POST /curation/v1/results/{id}/retraction` | editor | Retracts a published result with a reason. Only a published result can be corrected or retracted: a superseded one answers `409` (act on its correction) |
| `POST /curation/v1/athletes/{id}/merge` | editor | Merges this athlete into `into_athlete_id` |
| `PATCH /curation/v1/athletes/{id}` | curator | Edits names (all four together), gender, date of birth, governorate (`null` clears a field; one left out stays) and adds aliases. Photos and affiliations are not editable yet: photos wait for the R2 bucket (step 16) |
| `GET /curation/v1/audit` | editor | Audit log, filter by `entity_type`, `entity_id`, `actor`, date range |

## Example payloads

The athlete and numbers below are invented for illustration.

`GET /v1/athletes/mariam-adel?lang=en`

```json
{
  "id": "0193f1c2-7b4e-7a10-9c3d-2f5e8a1b6c70",
  "slug": "mariam-adel",
  "name_ar": "مريم عادل",
  "name_en": "Mariam Adel",
  "display_name": "Mariam Adel",
  "gender": "f",
  "birth_year": 2003,
  "governorate": "alexandria",
  "sports": ["pentathlon"],
  "current_affiliations": [
    { "organization": { "id": "0193f1c2-8c11-7d02-a1b2-3c4d5e6f7081", "name_en": "Smouha SC", "type": "club" },
      "sport": "pentathlon", "since": "2021-09-01" }
  ],
  "latest_results": [
    { "result_id": "0193f1c3-0a9e-7f45-b6c7-d8e9f0a1b2c3",
      "competition": "National Championships 2026", "event_date": "2026-10-14",
      "discipline": "individual", "category": "senior_women",
      "rank": 1, "performance": { "value": 1402, "unit": "points" } }
  ],
  "rankings": [
    { "sport": "pentathlon", "discipline": "individual", "category": "senior_women", "season": "2026", "rank": 1 }
  ],
  "records": [],
  "links": { "results": "/v1/athletes/mariam-adel/results" }
}
```

Public profiles show only the birth year for adults and no birth date at all for athletes under 18.

`POST /curation/v1/staged-results/{id}/verify` by the curator who entered the result:

```json
{
  "type": "https://abtal-elnile.example/problems/self-verification",
  "title": "You cannot verify a result you entered",
  "status": 403,
  "detail": "Staged result 0193f1c4-… was entered by you. Another editor must verify it.",
  "instance": "/curation/v1/staged-results/0193f1c4-…/verify",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

## Event contract

Every message on the `abtal.events` exchange has the same envelope. The routing key is `event_type`; the version is part of the name, and a breaking change means a new name (`.v2`) published alongside the old one until every consumer has moved.

```json
{
  "event_id": "0193f1c5-1d2e-7c3b-8a4f-5e6d7c8b9a01",
  "event_type": "result.published.v1",
  "occurred_at": "2026-10-14T18:02:11Z",
  "actor": { "type": "user", "id": "keycloak-sub-…", "role": "editor" },
  "trace_context": { "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01" },
  "payload": {
    "result_id": "0193f1c3-0a9e-7f45-b6c7-d8e9f0a1b2c3",
    "competition_event_id": "0193f1c3-0811-7e20-9a8b-7c6d5e4f3a2b",
    "sport_key": "pentathlon",
    "athlete_ids": ["0193f1c2-7b4e-7a10-9c3d-2f5e8a1b6c70"],
    "ranking_keys": [
      { "sport": "pentathlon", "discipline": "individual", "category": "senior_women", "season": "2026" }
    ]
  }
}
```

**Rules for consumers**

- Handle duplicates: check `inbox` for `event_id` before acting.
- Don't rely on order across aggregates; read current state from Postgres when acting.
- Ignore unknown fields, so producers can add fields without breaking anyone.
- `trace_context` is extracted into the handler's span, so one trace covers publish to read model.

## Sport payload schemas

Each sport plug-in ships its schemas as JSON Schema (draft 2020-12) files, served at `/v1/sports/{sport}/schemas/{version}`. Times are integers in milliseconds; points and kilograms are numbers.

| Sport | Kind | Schema version | Payload fields | `performance()` |
| --- | --- | --- | --- | --- |
| Squash | result | 1 | `placement_round` (W, F, SF, QF, R16, R32, R64), `matches_won` | Placement round, best first |
| Squash | result | 2 (current) | As v1, plus optional `tier`: the draw's PSA tier (`world_championship`, `world_tour_finals`, `diamond`, `platinum`, `gold`, `silver`, `bronze`, `copper`, `satellite`, `challenger_<prize in $1000s>`). The ranking weighs a tiered result by its tier instead of its competition level | Placement round, best first |
| Squash | match | 1 | `games` (list of `{side_1, side_2}` scores), `duration_min`, `outcome` (completed, retired, walkover, conduct) | Not ranked |
| Swimming | result | 1 | `time_ms`, `pool_length_m` (25, 50), `reaction_ms`, `splits_ms`, `status` (ok, dq, dns, dnf) | `time_ms`, lower is better |
| Fencing | result | 1 | `placement`, `field_size`, `round_reached` (W, F, SF, T8 … T256, pool), `pool` (`victories`, `defeats`, touches) | Placement, best first |
| Fencing | match | 1 | `format` (pool to 5, elimination to 15), `touches` for each side, `outcome` (completed, withdrawn, walkover, black_card) | Not ranked |
| Pentathlon | result | 1 | Fencing, riding, swimming, running, shooting as separate disciplines | `total_points` |
| Pentathlon | result | 2 | Fencing, riding, swimming, laser run | `total_points` |
| Pentathlon | result | 3 | Fencing, obstacle, swimming, laser run (2025 onwards) | `total_points` |
| Pentathlon | match | 1 | Fencing bout: `round` (ranking, bonus, elimination), `touches` for each side, `outcome` (completed, double_defeat, walkover) | Not ranked |

The pentathlon v3 result schema in full:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://abtal-elnile.example/schemas/pentathlon/result/3",
  "title": "Pentathlon result, obstacle format (2025+)",
  "type": "object",
  "additionalProperties": false,
  "required": ["status", "total_points"],
  "properties": {
    "status": { "enum": ["ok", "dnf", "dns", "dsq", "eliminated"] },
    "total_points": { "type": "integer", "minimum": 0 },
    "fencing": {
      "type": "object",
      "required": ["points"],
      "properties": {
        "points": { "type": "integer", "minimum": 0 },
        "victories": { "type": "integer", "minimum": 0 },
        "defeats": { "type": "integer", "minimum": 0 },
        "bonus_points": { "type": "integer", "minimum": 0 }
      }
    },
    "obstacle": { "$ref": "#/$defs/timed" },
    "swimming": { "$ref": "#/$defs/timed" },
    "laser_run": {
      "allOf": [{ "$ref": "#/$defs/timed" }],
      "properties": { "handicap_start_ms": { "type": "integer", "minimum": 0 } }
    },
    "penalty_points": { "type": "integer", "minimum": 0 }
  },
  "$defs": {
    "timed": {
      "type": "object",
      "required": ["points"],
      "properties": {
        "points": { "type": "integer", "minimum": 0 },
        "time_ms": { "type": "integer", "minimum": 0 },
        "status": { "enum": ["ok", "dnf", "dns", "eliminated"] }
      }
    }
  }
}
```

The plug-in also checks rules JSON Schema cannot express, for example that the discipline points plus bonuses minus penalties equal `total_points`.

## CSV import format

One file per sport, UTF-8, comma-separated, with a header row. Common columns come first; sport columns follow, named after the payload fields with dots for nesting. The upload answers at once; the worker then stages every row, with its problems and suggested athlete matches, and the batch shows a row-by-row report. Nothing reaches `result` until a curator matches the athlete, another editor verifies and an editor publishes.

| Column | Required | Example | Notes |
| --- | --- | --- | --- |
| `source_ref` | yes | `fed-2026-nats-row-17` | Unique per source; makes re-uploads idempotent |
| `source_url` | one of the two | `https://…/results.pdf` | Where the curator found the result |
| `source_file` | one of the two | `nationals-2026.pdf` | Uploaded alongside the CSV. Not supported yet (needs object storage): rows with only a `source_file` are staged with a problem |
| `competition_name_en`, `competition_name_ar` | English yes, Arabic no | `National Championships 2026` | Matched by sport and English name (any case or spacing) to an existing competition, or created on publish |
| `competition_level` | no | `national` | `local`, `national` (default), `continental` or `world`; used when the competition is created |
| `round` | no | `final` | `heat`, `semi`, `final` (default) or `draw` (a whole knockout draw, as in squash) |
| `event_date` | yes | `2026-10-14` |  |
| `discipline`, `category` | yes | `individual`, `senior_women` | Keys from `/v1/sports` |
| `athlete_name_en`, `athlete_name_ar` | at least one | `Mariam Adel` | Used for matching |
| `athlete_birth_date`, `athlete_club`, `athlete_external_id` | no | `2003-05-02` | Improve the match score. `athlete_external_id` is `<source>:<id>` (`uipm:EGY-0042`); one already linked confirms the athlete |
| `rank` | yes | `1` |  |
| sport columns | per schema | `fencing.points`, `swimming.time_ms`, `total_points` | Validated against the sport's current schema version |

The template for each sport is downloadable from the curator console and generated from the plug-in's `csv_mapping()`, so it never drifts from the schema.

## Keeping contracts honest

The contracts live in the repo and CI fails when code and contract disagree.

| Contract | Source of truth | Checked by |
| --- | --- | --- |
| Public and curation OpenAPI | FastAPI routes and Pydantic models; exported to `contracts/openapi.yaml` by a script | CI regenerates the file and fails if it differs from the committed one; **oasdiff** fails the pull request on breaking changes to `/v1` |
| API behaviour | `contracts/openapi.yaml` | **Schemathesis** generates requests from the spec against a test deployment: no 500s, responses match their schemas |
| Event schemas | JSON Schema files in `contracts/events/` | Producer tests validate every emitted event; consumer tests replay the example files; a new `.vN` is required for breaking changes |
| Sport payload schemas | Plug-in packages, `schemas/` folder | Shared plug-in contract suite: schemas are valid, fixtures validate, old schema versions still load |
| CSV templates | Plug-in `csv_mapping()` | Round-trip test: template → example rows → import → staged results match fixtures |

The committed `openapi.yaml` also feeds the published API docs page, so the docs a journalist reads are always the spec CI checked.
