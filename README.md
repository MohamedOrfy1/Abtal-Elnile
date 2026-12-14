# Abtal El Nile (أبطال النيل)

A bilingual (Arabic/English) platform for Egyptian athletes: profiles, results, rankings and national records for fans and media.

Design documents live in [`docs/`](docs/): the PRD, architecture decisions (ADRs), domain model, API contracts and the infrastructure plan.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) 0.9 or newer (it installs Python 3.13 for you)
- [just](https://just.systems/)
- Docker with Compose v2 (Docker Desktop, OrbStack or Colima), for the local stack

## Getting started

```sh
just setup   # sync the locked environment and install git hooks
just lint    # ruff, mypy (strict), import-linter
just test    # pytest with coverage
```

Run `just` to list every command.

## Local stack

`compose.yaml` runs the app's dependencies; the app itself runs on the host with reload.

```sh
just dev     # start the stack, wait until healthy, then run the API on :8000 with reload
just e2e     # smoke tests against the running stack
just ps      # status and health
just logs keycloak
just down    # stop, keeping data
just reset   # stop and delete all local data (asks first)
```

| Service | Address | Local credentials |
| --- | --- | --- |
| Postgres 17 | `localhost:5432`, databases `abtal` and `keycloak` | `abtal` / `abtal` |
| RabbitMQ 4 | `amqp://localhost:5672/abtal`, UI at http://localhost:15672 | `abtal` / `abtal` |
| Redis 8 | `localhost:6379` (cache only, not persisted) | none |
| Meilisearch | http://localhost:7700 | master key `abtal-local-master-key` |
| Keycloak 26 | http://localhost:8080, realm `abtal` | admin console `admin` / `admin` |

The `abtal` realm is imported from `compose/keycloak/abtal-realm.json` on first start:

- Realm roles `curator` and `editor`; `editor` includes `curator`.
- Users `curator` / `curator` and `editor` / `editor`.
- Client `abtal-web` for the app's sign-in (authorization code flow, PKCE required, redirects to `http://localhost:8000`).
- Client `abtal-dev`, local only, which allows the password grant so scripts and tests can get tokens without a browser.
- Access tokens carry the roles in `realm_access.roles` and the audience `abtal-api`.

The realm is only imported into an empty database, so run `just reset` after editing the file. TOTP for editors (ADR-010) is enforced in the production realm, not locally.

All ports bind to `127.0.0.1`. If one clashes with something on your machine, copy `.env.example` to `.env` and change it; compose and `just` both read that file. Memory limits match the production cluster plan, so a service that outgrows its budget fails here first.

## The app

One image, five run modes, one per workload (ADR-001):

| Command | What it runs | Ready when |
| --- | --- | --- |
| `abtal api [--reload]` | Public API (`/v1`), curation API (`/curation/v1`), web pages | Postgres answers |
| `abtal worker` | Event consumers: `csv_import` stages uploaded CSVs; `rankings` and `records` rebuild read models when results are published; `search` keeps the athletes index current | Postgres and RabbitMQ answer |
| `abtal relay` | The outbox relay; one copy active at a time, others on standby | Postgres and RabbitMQ answer |
| `abtal adapter <source> [--since DATE] [--until DATE]` | One run of a source plug-in: fetch, keep and parse its pages, stage the results for review. For its Kubernetes CronJob | (a Job: no probes) |
| `abtal migrate` | Alembic upgrade to head, then the sport catalog from the plug-ins, as a PreSync Job before each deploy | (a Job: no probes) |
| `abtal reindex` | Rebuild the search index from Postgres (after a restore, or when the indexed document changes) | (a Job: no probes) |

`api`, `worker` and `relay` serve `/health/live` and `/health/ready`. Locally, run the background modes next to the API on their own ports: `uv run --directory app abtal worker --port 8001` and `... abtal relay --port 8002`.

Settings come from environment variables (`.env` is loaded by `just`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `ABTAL_ENVIRONMENT` | `local` | `local`, `ci` or `production`; tags telemetry. In `production`, every run mode refuses to start (exit 4) while a secret below is still at its local default |
| `ABTAL_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `ABTAL_LOG_FORMAT` | `auto` | `console`, `json`, or `auto`: console on a terminal, JSON otherwise |
| `ABTAL_HTTP_HOST`, `ABTAL_HTTP_PORT` | `127.0.0.1`, `8000` | Where `api`, `worker` and `relay` listen; the image sets `0.0.0.0` |
| `ABTAL_DATABASE_URL` | the local stack's `abtal` database | `postgresql+asyncpg://...`; a secret: never logged, and required in production |
| `ABTAL_DATABASE_POOL_SIZE` | `5` | Connections per process (plus as many overflow) |
| `ABTAL_RABBITMQ_URL` | the local stack's `abtal` vhost | `amqp://...`; a secret: never logged, and required in production |
| `ABTAL_RELAY_BATCH_SIZE`, `ABTAL_RELAY_POLL_INTERVAL_S` | `100`, `0.5` | Events per relay transaction; pause when the outbox is empty |
| `ABTAL_CONSUMER_MAX_ATTEMPTS`, `ABTAL_CONSUMER_RETRY_DELAY_S` | `5`, `10` | Attempts before a message goes to the dead-letter queue; wait between attempts |
| `ABTAL_OIDC_ISSUER`, `ABTAL_OIDC_AUDIENCE` | the local realm, `abtal-api` | Which Keycloak tokens the curation API accepts (ADR-010) |
| `ABTAL_OIDC_JWKS_URL` | the issuer's `/protocol/openid-connect/certs` | Where Keycloak's signing keys are fetched (cached ten minutes) |
| `ABTAL_CSV_MAX_BYTES` | `5000000` | Largest CSV a curator may upload |
| `ABTAL_PUBLIC_URL` | `http://localhost:8000` | Where people reach the app; Keycloak sends the browser back to `<public_url>/console/auth/callback` |
| `ABTAL_OIDC_CLIENT_ID`, `ABTAL_OIDC_CLIENT_SECRET` | `abtal-web`, the local realm's secret | The console's confidential Keycloak client; the secret is required in production |
| `ABTAL_REDIS_URL` | the local stack's Redis | Console sessions; a secret: required in production |
| `ABTAL_SESSION_TTL_S` | `28800` (8 hours) | How long a console session lasts without a visit |
| `ABTAL_MEILI_URL`, `ABTAL_MEILI_API_KEY` | the local stack's Meilisearch and master key | Athlete search; the key is a secret, required in production |
| `ABTAL_ADAPTER_CONTACT` | unset | How a site can reach whoever runs the adapters (an email address or web page), sent in the User-Agent. `abtal adapter` refuses to run without it |
| `ABTAL_DOCUMENT_STORE_DIR` | `var/documents` | Where adapters keep the raw pages they fetch (R2 in production, build step 16) |
| `ABTAL_ADAPTER_WINDOW_DAYS` | `365` | How far back a run looks when `--since` isn't given |
| `ABTAL_ADAPTER_TIMEOUT_S`, `ABTAL_ADAPTER_MAX_ATTEMPTS`, `ABTAL_ADAPTER_MAX_PAGE_BYTES` | `30`, `4`, `20000000` | Per request: timeout, attempts (with backoff), largest page accepted |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | OpenTelemetry Collector (OTLP/HTTP); unset means spans are recorded but not exported |

What every HTTP process does:

- **Logs**: one structured line per event on stdout (JSON in containers), with `trace_id` and `span_id` when inside a request or job. One access-log line per request; health probes are not logged.
- **Tracing**: OpenTelemetry spans for every request except probes; each response carries `X-Trace-Id`.
- **Errors**: RFC 9457 problem details (`application/problem+json`) with `trace_id`; validation errors list JSON pointers. Unhandled errors never leak internals.
- **Readiness**: `/health/ready` runs registered checks concurrently with a 2 s limit each and answers 503 if any fails. Liveness never checks dependencies.

```sh
just migrate                    # upgrade the local database
just migration "add results"    # autogenerate the next migration (m0003_add_results.py)
just contracts                  # regenerate contracts/openapi.yaml and contracts/plugins/ (CI fails if stale)
just image                      # build the image
just image-check                # build it and run every mode against the local stack
```

Releases: when CI passes on `main`, `.github/workflows/release.yml` builds the image for `linux/arm64` (production is an Arm server, ADR-012) and `linux/amd64`, pushes `ghcr.io/<owner>/abtal:sha-<commit>` with an SBOM and provenance, fails on fixable high or critical vulnerabilities (Trivy), checks that the arm64 build loads every plug-in, and only then tags it `main`. Pull requests also build the arm64 image (CI job "Container image (arm64)"), so an Arm-only breakage is caught before merge.

### Events: outbox, relay, consumers (ADR-005)

```text
request ─► unit of work ─┬─► module tables          (one Postgres transaction)
                         └─► outbox row
relay ─► SELECT unsent … FOR UPDATE SKIP LOCKED ─► abtal.events (topic, confirms) ─► mark sent
abtal.events ─► <consumer>.q ─► handler + inbox row (one transaction) ─► ack
                     │ failure                       after N failures
                     └─► <consumer>.retry ─(delay)─► <consumer>.q   ─► <consumer>.dlq
```

- **Write side**: `async with unit_of_work(db) as uow:` gives one transaction; `uow.record_event(new_event(...), aggregate_id=...)` writes the event to the outbox in it, so the event exists exactly when the change does.
- **Relay**: one active copy (Postgres advisory lock); publishes oldest first with broker confirms, then marks rows sent. A failure rolls the batch back and it goes out again, so delivery is at-least-once. It reports `abtal.outbox.oldest_unsent_age` for the "outbox lag" alert.
- **Consumers**: subclass `EventConsumer` with a `name`, topic `bindings` (event types have three words, so `result.#`, not `result.*`) and `handle(event, uow)`. Each delivery claims the event in the inbox in the same transaction as the handler's writes, so a duplicate is skipped. A message that is not a valid event goes straight to the dead-letter queue.
- **Tracing**: events carry the trace context of the request that raised them; the relay's publish span and the consumer's process span continue that trace.

## Modules

Business modules live in `app/src/abtal/modules/`. Each has four layers, `api` → `service` → `domain` ← `repository`; other modules call only a module's `service`. Modules sit in layers too: `public_api` above `curation`, `rankings` and `search`, which sit above `athletes` and `competitions`. Modules in the same layer share IDs, not calls. import-linter enforces both.

- **athletes**: people, their names in Arabic and English, aliases, external IDs and affiliations.
  - An athlete needs a full name (given and family) in at least one language and gets a stable slug (`mariam-adel`, `mariam-adel-2`, or `athlete-<id>` for an Arabic-only name). Renaming keeps the slug and the old names as aliases.
  - Every name is stored normalized (`platform/names.py`): alef forms fold to ا, ة to ه, ى to ي, tashkeel and tatweel go, Latin accents and case go. `similar_athletes` finds candidates with trigram similarity (Postgres `pg_trgm`) across all aliases, closest first, for curators to match imported rows.
  - An external ID (`uipm:EGY-0042`) belongs to one athlete; linking it to another raises `ExternalIdTakenError`.
  - An athlete has at most one club (and one national team) per sport at a time. An exclusion constraint on the date ranges enforces it in the database, not only in code.
- **competitions**: the sport catalog, competitions and their events.
  - `abtal migrate` mirrors the installed sport plug-ins into `sport`, `discipline` and `category`, keeping category IDs stable across syncs.
  - A competition has a sport, level, dates and a country. An event (a heat, final or whole draw) uses a discipline and category of that sport and falls within the competition's dates. Composite foreign keys keep an event inside its competition's sport.

- **curation**: the way results get in, through a review nobody can skip alone (first slice, build step 8).
  - `POST /curation/v1/batches` takes a CSV for one sport and answers `202` at once: a file the worker could never read (not UTF-8, required columns missing, too big) is refused right away, everything else is stored and announced as `ingestion.batch_uploaded.v1`.
  - The worker's `csv_import` consumer stages every row: checked by the sport plug-in, with athlete suggestions (trigram similarity on names plus date of birth; a linked source ID confirms outright). Rows with problems are staged with them; rows without a `source_ref`, or repeating one, are listed as skipped. A re-upload never stages a row twice.
  - A curator confirms the athlete or creates a new one; an editor other than the uploader verifies; an editor publishes. Each publication is its own transaction, so one bad row doesn't block the rest.
  - Publishing finds or creates the competition (by sport and English name, widening its dates) and the event, then the competitions module stores the result, checked again by the plug-in, and records `result.published.v1`.
  - Every action is in the append-only `audit_log`, in the same transaction.
- **rankings**: national rankings and national records, read models rebuilt by the worker (build step 9).
  - The `rankings` and `records` consumers each have their own queue bound to `result.#`. Every `result.*` event names the rankings it can change (`ranking_keys`); each one is rebuilt from scratch from the published results, under a Postgres advisory lock, so a redelivered or out-of-order event is harmless and corrections and retractions will take the same path.
  - A ranking takes every published result with a performance in its season (by the plug-in's `season_of`) and applies the plug-in's `rank`: swimming's best time, squash's points table. Retracted and superseded results drop out.
  - A record history replays every published result in date order; each one the plug-in's `is_record` says beats the record so far becomes the next record (swimming: strictly faster; squash keeps none). The last is current: a partial unique index allows one current record per key.
  - Each rebuild logs `lag_s`, the time from the event to the rebuilt read model (FR-10 asks for under 60 seconds). Public reads (`/v1/rankings`, `/v1/records`) arrive with the public API.
- **Results** (competitions module) never change once published: a trigger refuses any edit to what a result says, and its status only moves on to superseded or retracted.

Changes other modules care about record their event in the same transaction: `athlete.updated.v1`, `competition.updated.v1`, `result.published.v1`, `result.corrected.v1`, `result.retracted.v1`, `ingestion.batch_uploaded.v1`, `ingestion.batch_completed.v1`. Each event type has a JSON Schema in `contracts/events/`, and producer tests check every emitted event against it.

### Public API (`/v1`, build step 13a)

Read-only, published data, no sign-in. Try <http://localhost:8000/docs>, or `curl -H 'Accept-Language: ar' http://localhost:8000/v1/sports`.

| Endpoint | Returns | `max-age` |
| --- | --- | --- |
| `GET /sports`, `GET /sports/{sport}/schemas/{version}?kind=result\|match` | Sports with disciplines and categories; a payload's JSON Schema | 1 h, 1 day |
| `GET /athletes?q=` | Search by name in Arabic or English, any common spelling; `sport`, `gender`, `age_group` (athletes with published results in a category of that age group: `senior`, `junior`, `u19`…), `governorate`, `club` (an organization ID), `limit`, `cursor` | 60 s |
| `GET /athletes/{slug}` | Profile: names, current clubs, sports, latest results, rankings, records held | 5 min |
| `GET /athletes/{slug}/results` | Career results, newest first; `sport`, `level`, `limit`, `cursor` | 5 min |
| `GET /competitions`, `GET /competitions/{id}` | Competitions (`sport`, `level`, `country`, cursor), one with its events | 5 min |
| `GET /events/{id}/results` | An event's placings | 5 min |
| `GET /results/{id}` | One result, its source, and its correction chain (`supersedes`, `superseded_by`) | 1 h |
| `GET /rankings/{sport}/{discipline}/{category}` | A national ranking; `season` defaults to the current one | 10 min |
| `GET /records/{sport}` | Current national records; `include_history=true` adds previous holders | 10 min |

- **Published data only.** Superseded and retracted results leave events, careers and rankings, but `/results/{id}` still answers for them, so an old link explains itself.
- **Privacy:** no date of birth anywhere; `birth_year` for adults only, nothing for anyone under 18.
- **Languages:** every name has `_ar` and `_en`; `display_name` follows `?lang=` or `Accept-Language` (English by default).
- **Caching:** every answer has a weak `ETag` (`If-None-Match` gets `304`) and `Cache-Control: public, max-age, stale-while-revalidate`, from the contracts' table, for Cloudflare.
- **Merged athletes** redirect (`301`) to the athlete they were merged into.

Not built yet: head-to-head and event matches (no matches are stored yet), API keys and rate limits (step 16).

### Public site (build step 14)

The website for fans and media, Arabic first (right to left), English with `?lang=en`: <http://localhost:8000/>.

| Page | What it shows |
| --- | --- |
| `/` | The hero, a search box, each sport's way into its rankings, the latest competitions |
| `/athletes?q=` | Search as you type (HTMX), filtered by sport and gender |
| `/athletes/{slug}`, `/athletes/{slug}/results` | A profile: names in both languages, clubs, national ranking, titles, latest results with rank badges, records held; then every result |
| `/competitions`, `/competitions/{id}` | Competitions by sport; one competition with every event's placings and the sites its results came from |
| `/rankings/{sport}/{discipline}/{category}?season=` | A national ranking, with a picker for event, category and season |
| `/records/{sport}?history=true` | National records, with previous holders on request |

- **Same calls as the API:** every page renders the `public_api` service call behind its `/v1` endpoint, so the site and the API can't disagree; the same privacy rules apply (no date of birth anywhere, birth year for adults only).
- **Cacheable:** the language is in the URL, not a cookie, so one cached copy serves everyone; every page has an ETag and `Cache-Control: public` (60 s to 10 min), plus the console's strict CSP.
- **Design:** the website (E2) direction of `docs/design-system.md` (black hero panels, folder cards, round rank badges with medal colours for the podium only, Changa and IBM Plex Sans Arabic). Sections rise once on load and cards lift on hover; nothing loops, and reduced motion stops it all. No Follow button (no accounts in v1) and no photo slots (none are published empty).

### Search (ADR-006, build step 13b)

Meilisearch holds an `athletes` index: a projection of Postgres, never a source of truth, and never holding a date of birth. Names meet three ways:

1. **One normal form** for indexed names and queries alike (`platform/names.py`): Arabic letter variants folded (أ إ آ → ا, ة → ه, ى → ي), tashkeel and tatweel removed, Latin case and accents folded.
2. **Name variants** indexed next to each name and alias: the article joined, swapped or dropped (*El Sherbini*, *Elsherbini*, *Al Sherbini*, *Sherbini*; *الشربيني*, *شربيني*).
3. **Transliteration synonyms** (`modules/search/domain`): curated groups of one name's spellings across scripts (*محمد*, *Mohamed*, *Mohammed*, *Muhammad*…), so Arabic finds an athlete known only in English and the other way round. Meilisearch's typo tolerance covers the rest (*Sherbiny*).

The worker's `search` consumer rebuilds an athlete's document on `athlete.*` and `result.*` events (sports come from published results); a merged athlete leaves the index. `abtal reindex` rebuilds everything. If Meilisearch is down, search answers `503` and the consumer's events wait and retry; nothing else depends on it.

### Curation API (`/curation/v1`)

Every call needs a Keycloak access token (`Authorization: Bearer …`); the services check the role. Errors are problem details with their own `type`, such as `…/problems/self-verification` (403) or `…/problems/not-ready` (409).

| Call | Role | Does |
| --- | --- | --- |
| `POST /batches` (multipart `sport`, `file`) | curator | Upload a CSV; `202` with the batch |
| `GET /batches/{id}` | curator | Status, counts and the skipped rows with their problems |
| `GET /staged-results` | curator | The review queue: filter by `batch`, `review_status`, `match_status`, `sport`; `?limit=` and `?cursor=` |
| `GET /staged-results/{id}` | curator | One staged result with its match candidates |
| `POST /staged-results` | curator | Enter one result by hand: `{"sport", "row"}` with the same fields as a CSV row; refused (`422`, every problem in `errors`) if it breaks a rule, otherwise staged with suggestions, entered by you (`201`) |
| `PATCH /staged-results/{id}` | curator | Fix a pending row's event or result fields (`source_url`, `competition_name_en`, `event_date`, `discipline`, `category`, `round`, `rank`, `payload`…); its problems are found again, and whoever edits it can't verify it |
| `POST /staged-results/{id}/match` | curator | `{"athlete_id": …}` or `{"new_athlete": {…}}` |
| `POST /staged-results/{id}/verify` | editor | Never the person who uploaded it |
| `POST /staged-results/{id}/reject` | editor | `{"reason": …}` |
| `POST /publications` | editor | `{"staged_result_ids": […]}`; the answer lists each one's outcome |
| `GET /source-athletes` | curator | Pending rows grouped by source athlete; filter by `batch`, `sport` |
| `POST /source-athletes/matches` | curator | `{batch?, sport?, athlete_external_id?}`: an athlete for every waiting source ID (linked or created), skipping, with the reason, any that could be someone already on the platform |
| `POST /approvals` | editor | Same scope: verify and publish every row this editor may, up to 300 per call; never the caller's own entries |
| `POST /results/{id}/corrections` | editor | `{"rank", "payload", "reason"}` (and optionally a new `source_url`): publishes the corrected result, which supersedes this one; `201` |
| `POST /results/{id}/retraction` | editor | `{"reason": …}`: withdraws the result for good |
| `PATCH /athletes/{id}` | curator | Correct names (all four together), `gender`, `birth_date`, `governorate` (`null` clears), and `add_aliases`; an old name stays an alias |
| `POST /athletes/{id}/merge` | editor | `{"into_athlete_id", "reason"}`: folds this duplicate into the athlete who stays (see below) |
| `GET /audit` | editor | The audit log, newest first: filter by `entity_type`, `entity_id`, `actor`, `since`, `until`; `?limit=` and `?cursor=` |

Locally, get a token with the dev client: `curl -d grant_type=password -d client_id=abtal-dev -d username=curator -d password=curator http://localhost:8080/realms/abtal/protocol/openid-connect/token`. The CSV columns are in the API contracts doc; each sport's own columns come from its plug-in's CSV mapping.

Merging athletes (US-13): an editor merges a duplicate into the athlete who stays, saying why, in one transaction. Published results never change, so each of the duplicate's results is republished as the survivor's and supersedes the old one (`result.corrected.v1`, naming both athletes, so rankings, records and search follow). The survivor takes the duplicate's source IDs, every name it is known by, its affiliations that don't clash with the survivor's own, and any detail the survivor lacks (date of birth, governorate, photo, a name in the other language); staged results still under review follow too. The duplicate becomes `merged`, its public address redirects to the survivor (301), and `athlete.merged.v1` is recorded. Two athletes of different genders are refused.

Corrections and retractions (build step 10) work on published results only. A correction is the whole corrected result, rank and payload, checked by the plug-in again and published as a new result whose `supersedes_id` points at the old one; the old one becomes `superseded` and never changes. A retraction keeps its reason on the result. Both are editor-only, audited, and announced as `result.corrected.v1` or `result.retracted.v1`, which the rankings and records consumers already rebuild from.

Not built yet: matches and team entries (relays), the `Idempotency-Key` header and uploaded source files.

### Curator console (`/console`, build step 12)

The same workflow in the browser, Arabic first (right to left) with an English switch: upload a CSV and follow its batch, filter the review queue, open a staged result, confirm a suggested athlete or create one, then (editors) verify, reject with a reason, and publish one result or a selection. Bulk actions (build step 15d) sit above the queue and act on its batch and sport: curators create athletes from source IDs, and editors approve all, with the same four-eyes, problem and athlete checks as one row, audited per row as `staged_result.verified_in_bulk`. Locally, run `just dev` and open <http://localhost:8000/console>; sign in as `curator` / `curator` or `editor` / `editor`.

- **Sign-in:** the authorization code flow with PKCE through Keycloak's `abtal-web` client. The access token is checked by the same verifier as the API's bearer tokens, and every page requires the `curator` role (editors have it).
- **Sessions** live in Redis; the browser holds only a random ID in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production), and the tokens never reach it. Redis keys hold a hash of the ID. Tokens are refreshed shortly before they expire; when Keycloak refuses a refresh, the curator signs in again. Losing Redis only signs curators out.
- **CSRF:** every `POST` carries the session's token, as the `X-CSRF-Token` header that HTMX sends or a `csrf_token` form field.
- **Same rules as the API:** pages call the module services, never the HTTP API, so roles, four eyes, audit and the outbox apply unchanged; an import-linter contract keeps `abtal.web` on services only.
- **HTMX, progressively:** each action is a plain form. With HTMX the server answers with the changed part of the page (errors keep their 4xx status and are swapped in too); without JavaScript, with a redirect to the full page. While a batch is staged, its page asks again every two seconds.
- **Headers:** a strict Content Security Policy (scripts from the app only; HTMX 2.0.4 is vendored, checked against its npm tarball), `no-store` on pages, no framing.
- **Design:** `docs/design-system.md`: Flag Red, ink and paper, Changa and IBM Plex Sans Arabic, no shadows or gradients, nothing moves.

Also in the console: entering one result by hand (**Enter a result**, its form built from the sport's CSV columns, each refused field marked), fixing a pending row (**Fix this row**), and, for editors, correcting or retracting a published result from its staged row (the latest correction is the one acted on). **Athletes** opens an athlete by their public address: curators correct their names and details and add other names they are known by; editors merge a duplicate into the athlete who stays. Editors also read the **Audit log**, filtered by record or person, and each staged row links to its history. Not built yet in the console: photos, club affiliations and starting an adapter run.

## Source adapters (ADR-007)

A source adapter fetches results from a public site and stages them for the same review as a CSV row: nothing from an adapter is published until a curator confirms the athlete and an editor verifies and publishes it. Before an adapter is written, the source's robots.txt and terms of use are read; SquashInfo, World Aquatics and PSA were dropped because their terms forbid automated access (PRD, "Sources checked").

One run of `abtal adapter <source>`:

1. The plug-in's `plan(since, until)` lists the pages for the window (by default the past year up to today). Parsing a page may ask for pages it links to (a list's event pages, its next page); the runner follows those too, on the same site only, each URL once, up to 500 per run.
2. Each page is fetched through the runner's polite client (`adapter_runner/polite_client.py`):
   - robots.txt is read once per site, and a page it disallows is never requested;
   - one request at a time per site, spaced by the plug-in's rate limit or a longer crawl-delay;
   - timeouts, 429 and 5xx are retried with backoff, honouring `Retry-After`;
   - the User-Agent names the project and `ABTAL_ADAPTER_CONTACT`;
   - pages over the size cap are refused.
3. The page is kept unchanged in the document store under its source and SHA-256 (`wikipedia_squash/0b/0b2c…`), then parsed by the plug-in. The copy is kept even when parsing fails, so a parser can be fixed against the exact bytes.
4. Everything parsed is staged as one `adapter` batch in one transaction. Each page becomes a `snapshot` source document pointing at its copy; each result is checked and matched like a CSV row and remembers that document, which its published result then points to. Rows are entered by `adapter:<source>`, so any editor may verify them. A re-run stages nothing twice, and stores an unchanged page once.

A page that fails doesn't stop the others: the run stages what it got and exits 1. Exit 2 means an unknown source; exit 3, no contact or a window that ends before it starts.

The first source is `wikipedia_squash`: Wikipedia's PSA season pages ("2025–26 PSA Squash Tour"), from 2022–23 on. Each season's calendar names the champion, runner-up, semi-finalists and quarter-finalists of every men's and women's draw; each Egyptian among them becomes a staged squash result (`placement_round` W, F, SF or QF, at the world level, round `draw`), with the draw's PSA `tier` when the page names one ("Challenger 15" → `challenger_15`, "World Events – Platinum" → `platinum`). A linked player gets the external ID `enwiki:<article>`, so the next run matches them straight away; each row links to the exact revision it was read from. Wikipedia's content is CC BY-SA 4.0, and the plug-in fetches `/wiki/` article pages only, as robots.txt allows.

```sh
ABTAL_ADAPTER_CONTACT=<your email or page> uv run --directory app abtal adapter wikipedia_squash --since 2025-08-01
```

That fetches from Wikipedia for real: one page per season, five seconds apart. The tests never do; they parse saved pages.

The second source is `uipm`, for modern pentathlon (build step 15e): UIPM World Pentathlon's past-events list, filtered to pentathlon and the run's window (from 2025, the obstacle format, on). Its `parse` yields each pentathlon event on the list as a page to follow, and the next list page; events for U17 and younger, masters and para-pentathlon only are not read. Each event page has a results table per gender and round ("Men | Qualifications A", "Women | Final"); every Egyptian row becomes a staged pentathlon result (schema v3, or v2 for a riding table) with its points, fencing wins and times per discipline, an eliminated discipline as 0 points with status `eliminated`, the round (`heat`, `semi`, `final`), and the external ID `uipm:<athlete page>` (`uipm:moutaz-mohamed-0`). Names are turned round from UIPM's family-first capitals ("EL ASHQAR Mohamed" → "Mohamed El Ashqar"). UIPM's robots.txt allows these pages with a 10-second crawl delay, which the rate limit matches; a year is about a hundred pages, so a run takes some twenty minutes. Limits: an event page gives its first day only, so every result is dated that day; plain "Men"/"Women" tabs at an event for several age groups, and relays, are skipped.

## Plug-ins (the sports kernel)

Sports and data sources are plug-ins (ADR-001): separate packages under `app/plugins/`, found through Python entry points when a process starts. The kernel in `app/src/abtal/sports/` defines what they must provide and checks them.

- **Contracts** (`sports/contracts.py`): `SportPlugin` (schemas, validation, performance, seasons, ranking, records, CSV mapping) and `SourcePlugin` (plan, fetch, parse), version 1. Version 1 is frozen (one additive change since: `parse` may also yield a `FetchTask` to follow a link): `contracts/plugins/contract.v1.json` records its surface and a unit test fails if the module drifts from it, so a breaking change has to become version 2. Plug-ins exchange plain dataclasses and stay pure: no database, and no network except `fetch` through the runner's client.
- **Start-up checks** (`sports/registry.py`): every mode loads the registry first. A plug-in with a bad key, an unsupported contract version, invalid JSON Schemas or a CSV mapping for the wrong schema version stops start-up, and the log line `plugins.invalid` lists every problem.
- **Contract suite** (`app/tests/contract/plugins/`): runs against every installed plug-in plus an example sport and source kept in the tests. Valid and invalid fixtures, every schema version, best-first ordering, a property test (Hypothesis) that ranking ignores input order, the CSV template's example row, and saved source pages parsed without network.

A new sport plug-in package declares two entry points (a source plug-in uses `abtal.sources` instead of `abtal.sports`):

```toml
[project.entry-points."abtal.sports"]
squash = "abtal_sport_squash:plugin"

[project.entry-points."abtal.contract_fixtures"]
squash = "abtal_sport_squash.fixtures:FIXTURES"
```

A source plug-in's `parse` returns results for athletes representing Egypt only (`nation` "EGY"), with external keys starting with its own key; the contract suite checks both, on saved pages.

Installed plug-ins:

| Plug-in | Results | Matches | Ranking rule | Records |
| --- | --- | --- | --- | --- |
| `sport_squash` | `placement_round` (W … R64), `matches_won`, and from schema v2 an optional PSA `tier` | Best of five games to 11, win by two (PAR-11); retired, walkover, conduct | Points table by placement, weighed by the PSA tier when a result has one and by competition level otherwise; best four results in the season count. **Provisional numbers**, to be replaced with the federation's table | None |
| `sport_swimming` | `time_ms`, `pool_length_m`, `reaction_ms`, cumulative `splits_ms`, `status` (ok, dq, dns, dnf) | None | Best time per swimmer; equal times share a rank | Strictly faster than the current record |
| `sport_fencing` | `placement`, `field_size`, `round_reached` (W … T256, pool), `pool` record | Pool bouts to 5 and elimination bouts to 15; a completed bout always has a winner; withdrawn, walkover, black card | Points table by placing bracket and competition level; best four results in the season count. **Provisional numbers** | None |
| `sport_pentathlon` | `status`, `total_points`, points (and times) per discipline, fencing bonus, penalties; schema v1 (before 2009), v2 (2009 to 2024, laser run and riding), v3 (2025 on, obstacle) | One-touch fencing bouts; a completed bout has a winner, or a double defeat | Best total per pentathlete in the season | None: totals from different formats don't compare |

Swimming has 43 disciplines (stroke, distance and course, `100_free_lcm`, relays like `4x100_medley_scm`); long and short course never mix in a ranking.

| Source plug-in | Sport | Pages | Rate limit |
| --- | --- | --- | --- |
| `source_wikipedia_squash` (`wikipedia_squash`) | squash | Wikipedia's PSA season pages, 2022–23 on: one per season | One request every 5 s |
| `source_uipm` (`uipm`) | pentathlon | UIPM's past-events list for the window, then each pentathlon event page it links to, 2025 on | One request every 10 s (robots.txt crawl delay) |

To add a plug-in: create `app/plugins/<name>/` with its package, schemas and fixtures, then add its `src/` to `mypy_path`, its package to coverage `source` and import-linter `root_packages` in `app/pyproject.toml`. No core code changes. Every `just` command installs all workspace members (`--all-packages`), so plug-ins are never dependencies of the core.

## Layout

| Path | What it holds |
| --- | --- |
| `app/` | The Python application: uv workspace root and all tool config (`pyproject.toml`) |
| `app/src/abtal/` | `main` (CLI), `app` (API process), `workers` (worker, relay), `adapter_runner`, `migrations` (Alembic, shipped in the image); `web` (the console's templates, routes and static files); `platform` (settings, logging, telemetry, HTTP base, database, unit of work, outbox, inbox, relay, consumers, sign-in and sessions), `sports` kernel, and `modules/` (each with `api`, `service`, `domain`, `repository` layers) |
| `app/tools/` | Developer tooling, not shipped in the image (OpenAPI export) |
| `app/Dockerfile` | The one image for all run modes |
| `contracts/` | Generated OpenAPI spec (`just contracts`) and event schemas (`events/`) |
| `app/plugins/` | Sport and source plug-ins, one package each (workspace members) |
| `app/tests/` | `unit`, `integration` (Testcontainers: real Postgres, RabbitMQ and Redis, same images as `compose.yaml`), `contract`, `e2e` |
| `docs/` | Design documents |

Module boundaries are enforced by [import-linter](https://import-linter.readthedocs.io/) contracts in `app/pyproject.toml`.
