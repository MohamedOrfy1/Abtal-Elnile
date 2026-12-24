# Abtal El Nile — Domain Model & Schema

Dec 9, 2026 · @Mohamed Orfy

The domain has seven core modules, two plug-in types and one rule that shapes everything: a published result is never edited, only superseded. Sport-specific data lives in a versioned JSONB payload owned by the sport plug-in.

## Modules

&#91;embedded content: modules · 7 core modules in 3 layers, 2 plug-in types\]

A module calls only the public service interfaces of lower layers, never another module's internals. Modules in the same layer share IDs, not calls: competitions stores an `athlete_id` but never imports the athletes module. import-linter enforces both rules in CI.

## Entity relationships

```mermaid
erDiagram
  ATHLETE ||--o{ ATHLETE_ALIAS : "known as"
  ATHLETE ||--o{ ATHLETE_EXTERNAL_ID : "identified by"
  ATHLETE ||--o{ AFFILIATION : has
  ORGANIZATION ||--o{ AFFILIATION : has
  SPORT ||--o{ DISCIPLINE : defines
  SPORT ||--o{ CATEGORY : defines
  SPORT ||--o{ COMPETITION : hosts
  COMPETITION ||--|{ EVENT : contains
  DISCIPLINE ||--o{ EVENT : "is run as"
  CATEGORY ||--o{ EVENT : "is run as"
  EVENT ||--o{ RESULT : "ranks finishers in"
  EVENT ||--o{ MATCH : "is played as"
  MATCH ||--|{ MATCH_SIDE : "has two"
  ATHLETE ||--o{ MATCH_SIDE : "plays"
  EVENT ||--o{ TEAM_ENTRY : has
  TEAM_ENTRY ||--|{ TEAM_ENTRY_MEMBER : includes
  ATHLETE ||--o{ TEAM_ENTRY_MEMBER : "competes in"
  ATHLETE ||--o{ RESULT : achieves
  TEAM_ENTRY ||--o{ RESULT : achieves
  RESULT |o--o| RESULT : supersedes
  SOURCE_DOCUMENT ||--o{ RESULT : "is evidence for"
  SOURCE_DOCUMENT ||--o{ MATCH : "is evidence for"
  INGESTION_BATCH ||--|{ STAGED_RESULT : stages
  STAGED_RESULT ||--o{ MATCH_CANDIDATE : suggests
  ATHLETE ||--o{ MATCH_CANDIDATE : "may be"
  STAGED_RESULT |o--o| RESULT : becomes
  RESULT ||--o{ RANKING_ENTRY : "is best in"
  RESULT ||--o{ NATIONAL_RECORD : sets
```

Staged results live apart from results until an Editor publishes them, so nothing unreviewed can leak into public queries. Rankings and records point back to the result that earned them.

## Table reference

All IDs are UUIDv7 (time-ordered, so indexes stay compact). Every table has `created_at` and `updated_at`; they are left out below.

**Athletes module**

| Table | Key columns | Constraints and notes |
| --- | --- | --- |
| `athlete` | `id`, `slug`, `given_name_ar`, `family_name_ar`, `given_name_en`, `family_name_en`, `gender`, `birth_date`, `governorate`, `photo_key`, `status` (active, merged), `merged_into_id` | `slug` unique; `merged_into_id` required when `status = merged` |
| `athlete_alias` | `athlete_id`, `name`, `lang` (ar, en), `normalized`, `kind` (spelling, transliteration, source) | Unique on (`athlete_id`, `normalized`); trigram index on `normalized` for matching. Every row is curated: `spelling` entered by a curator, `source` seen in a source, `transliteration` a rule-generated variant a curator confirmed. Unconfirmed generated variants live only in the search index |
| `athlete_external_id` | `athlete_id`, `source_key`, `external_id` | Unique on (`source_key`, `external_id`): a UIPM licence number maps to exactly one athlete |
| `organization` | `id`, `type` (club, national\_team, federation), `name_ar`, `name_en`, `country` |  |
| `affiliation` | `athlete_id`, `organization_id`, `organization_type`, `sport_key`, `valid_from`, `valid_to` | Date ranges may not overlap per athlete, sport and organization type (exclusion constraint). `organization_type` is a copy kept honest by a composite foreign key to (`organization.id`, `organization.type`), because the constraint can only use the row's own columns |

**Sports and competitions modules**

| Table | Key columns | Constraints and notes |
| --- | --- | --- |
| `sport` | `key`, `name_ar`, `name_en`, `plugin_version` | Synced from the plug-in registry by `abtal migrate`, which runs before each deploy; never edited by hand |
| `discipline` | `sport_key`, `key`, `name_ar`, `name_en` | For example swimming `100_free_lcm`, pentathlon `individual` |
| `category` | `id`, `sport_key`, `key`, `name_ar`, `name_en`, `gender`, `age_group`, `weight_class` | Unique on (`sport_key`, `key`), the plug-in's key, so a re-sync keeps the `id`; `weight_class` only where the sport uses it |
| `competition` | `id`, `sport_key`, `name_ar`, `name_en`, `level` (local, national, continental, world), `start_date`, `end_date`, `city`, `country` |  |
| `event` | `id`, `competition_id`, `sport_key`, `discipline_key`, `category_id`, `round` (heat, semi, final, draw), `event_date` | One draw or race inside a competition, for example men's singles; holds placements (results) and, for head-to-head sports, matches. `sport_key` lets composite foreign keys hold the competition, discipline and category to one sport |
| `team_entry` and `team_entry_member` | `id`, `event_id`, `organization_id`; members: `athlete_id`, `leg_order` | Relays in swimming and pentathlon |
| `result` | `id`, `event_id`, `athlete_id` or `team_entry_id`, `rank`, `payload` (JSONB), `schema_version`, `performance` (JSONB: value, unit, direction), `status` (published, superseded, retracted), `supersedes_id`, `source_document_id`, `published_by`, `published_at`, `retraction_reason` | Exactly one of `athlete_id` and `team_entry_id`; published rows are immutable. Until team entries arrive, `athlete_id` is required. A result is superseded at most once (unique `supersedes_id`), so corrections form a chain; a retracted result keeps its reason |
| `source_document` | `id`, `kind` (url, upload, snapshot), `url`, `r2_key`, `content_hash`, `fetched_at` | Every result points to one. A snapshot is a page an adapter fetched: `url` is where it was fetched from, `r2_key` names its stored copy by source and SHA-256, so one stored copy is one document (unique `r2_key`) |

**Matches** (head-to-head contests inside an event)

| Table | Key columns | Constraints and notes |
| --- | --- | --- |
| `match` | `id`, `event_id`, `round` (for example R32, QF, SF, F), `order_in_round`, `played_at`, `winner_side`, `payload` (JSONB), `schema_version`, `status` | Squash matches with game scores; pentathlon fencing bouts. Validated by the sport plug-in's match schema |
| `match_side` | `match_id`, `side` (1, 2), `athlete_id` or `team_entry_id`, `score_summary` | Exactly two sides per match; a side is one athlete or one team |

Placements in the event (winner, runner-up, quarter-finalist) are results and feed rankings. Matches feed head-to-head history (US-04).

**Curation module**

| Table | Key columns | Constraints and notes |
| --- | --- | --- |
| `ingestion_batch` | `id`, `kind` (adapter, csv, manual), `source_key`, `sport_key`, `filename`, `content`, `content_hash`, `started_by`, `status` (received, staged, failed), row counts, `skipped`, `error` | One per adapter run or CSV upload. A CSV's bytes are kept as evidence of what was imported; `skipped` lists rows that couldn't be staged at all |
| `staged_result` | `id`, `batch_id`, `external_key`, `row_number`, raw event fields (competition names and level, `event_date`, discipline, category, round), raw athlete fields, `rank`, `payload`, `schema_version`, `source_url`, `validation_errors`, `match_status` (unmatched, suggested, confirmed, new), `athlete_id`, `review_status` (pending, verified, rejected, published), `entered_by` (`adapter:<source>` for an adapter's rows), `verified_by`, `rejection_reason`, `result_id`, `source_document_id` (the snapshot an adapter read it from) | `external_key` unique: re-running an adapter cannot duplicate; `verified_by <> entered_by`; an athlete exactly when confirmed or new; a result exactly when published |
| `match_candidate` | `staged_result_id`, `athlete_id`, `score`, `reasons` | Suggested matches, ranked by score |
| `audit_log` | `id` (bigserial), `actor`, `action`, `entity_type`, `entity_id`, `before`, `after`, `at` | Append-only: the app's database role has no UPDATE or DELETE on it |

**Rankings module (read models)**

| Table | Key columns | Constraints and notes |
| --- | --- | --- |
| `ranking_entry` | `sport_key`, `discipline_key`, `category_id`, `season`, `rank`, `athlete_id`, `best_result_id`, `performance`, `computed_at` | Rebuilt per ranking by the sport plug-in; never written by hand. Primary key (sport, discipline, category, season, athlete) |
| `national_record` | `sport_key`, `discipline_key`, `category_id`, `condition`, `result_id`, `athlete_id`, `performance`, `set_on`, `is_current` | One current record per key (partial unique index); old rows are the record history. `condition` covers pool length and similar; empty in v1, since swimming's disciplines already name the course |

**Platform and API**

| Table | Key columns | Constraints and notes |
| --- | --- | --- |
| `outbox` | `id`, `aggregate_type`, `aggregate_id`, `event_type`, `payload`, `trace_context`, `created_at`, `sent_at` | Partial index on unsent rows |
| `inbox` | `consumer`, `event_id`, `processed_at` | Primary key (`consumer`, `event_id`): each handler processes an event once |
| `api_key` | `id`, `key_hash`, `owner`, `tier`, `revoked_at` | Only the hash is stored |

## Result lifecycle

&#91;embedded content: result lifecycle · 7 states, publish is the only way into result\]

A correction publishes a new result whose `supersedes_id` points at the old one, so history and citations stay intact. Every transition writes the audit log, and every transition into or out of Published writes an outbox event.

## Plug-in contracts

Plug-ins receive plain data and return plain data: no database sessions, no HTTP clients (except `SourcePlugin.fetch`, which gets a rate-limited client from the runner). Contract version 1 was frozen at build step 15, once fencing and pentathlon were built against it (fencing replaced weightlifting). `contracts/plugins/contract.v1.json` records its public surface (constants, enums, dataclass fields, protocol members), and a unit test fails when `abtal.sports.contracts` no longer matches it: a breaking change is version 2, never an edit of version 1. One additive change since (build step 15e, for UIPM's event list): `parse` may also yield a `FetchTask` for a page it links to, which the runner follows on the same site only, each URL once, up to 500 per run. Plug-ins that never yield one are unaffected. Squash and swimming (build step 6) refined it: `validate` takes the discipline, `rank` receives every result in the window, and `performance` may return None. The first source (build step 11) refined it again: `plan` takes the window's end as well as its start, so a plan never depends on today's date; `EventIn` carries the competition level and round; and a source stages athletes representing Egypt only, with external IDs that name where they come from (`enwiki:Mostafa_Asal`).

```python
from typing import Protocol, Iterable
from datetime import date

class SportPlugin(Protocol):
    key: str                                   # "pentathlon"
    contract_version: int                      # 1
    disciplines: list[DisciplineSpec]
    categories: list[CategorySpec]
    schemas: dict[int, dict]                   # schema_version -> JSON Schema (results)
    current_schema_version: int
    match_schemas: dict[int, dict] | None      # head-to-head sports only (squash, pentathlon fencing)

    def validate(self, payload: dict, schema_version: int, discipline: str) -> list[ValidationIssue]: ...  # some rules need it: a 50 m pool for 100_free_lcm
    def validate_match(self, payload: dict, schema_version: int) -> list[ValidationIssue]: ...
    def performance(self, payload: dict, schema_version: int) -> Performance | None: ...  # None: no comparable value (DNF, DSQ)
    def season_of(self, event_date: date) -> str: ...  # v1: calendar year
    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]: ...  # every result in, one entry per athlete out
    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool: ...
    def csv_mapping(self) -> CsvMapping: ...

class SourcePlugin(Protocol):
    key: str                                   # "uipm"
    sport_key: str                             # "pentathlon"
    contract_version: int
    rate_limit: RateLimit                      # e.g. 1 request every 2 s

    def plan(self, since: date, until: date) -> Iterable[FetchTask]: ...  # depends on the dates alone
    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument: ...
    def parse(self, doc: RawDocument) -> Iterable[StagedResultIn | StagedMatchIn | FetchTask]: ...  # a FetchTask: a linked page to follow
```

**Supporting types**

- `Performance`: a comparable value plus a direction, for example 1,512 points (higher is better) or 54.21 s (lower is better).
- `RankingInput`: one published result in the ranking window, with its performance, date, competition level and payload. An athlete may have several; how they combine is the sport's ranking rule (swimming: best time; squash: points table, best four results).
- `RankedEntry`: rank (ties share one: 1, 2, 2, 4), athlete, the best result it points back to, and the value the ranking is ordered by.
- `CsvMapping`: the sport columns of the import CSV (payload paths with dots for nesting), the schema version they fill, and the discipline of the template's example row.
- `StagedResultIn`: external key (`<source key>:<the source's own id>`), the page to check it on, raw athlete fields (names, nation "EGY", date of birth, an external ID like `enwiki:Mostafa_Asal`), event details (competition, last day, discipline, category, level, round, place) and the payload. Matching to real athletes is the core's job, never the plug-in's.
- `PoliteClient`: the runner's HTTP client, the only one a source gets. It reads robots.txt before anything else on a site, spaces requests by the source's `RateLimit` (or a longer crawl-delay), retries with backoff, and names the project and its operator in the User-Agent.

**Contract tests.** A shared pytest suite runs against every registered plug-in: schemas are valid JSON Schema, each fixture payload validates, `performance()` orders fixtures correctly, `rank()` is deterministic and gives the expected ranking for each ranking fixture, and `parse()` turns each saved source page into the expected staged results, each for an Egyptian athlete, keyed under the source, valid for its sport.

## Events

Events are facts in the past tense, versioned in their name, and carry IDs rather than whole objects; consumers read current state from Postgres. Every event has the same envelope: `event_id`, `event_type`, `occurred_at`, `actor`, `trace_context`, `payload`. Each event type has a JSON Schema in `contracts/events/`.

| Event | Emitted when | Payload | Consumers |
| --- | --- | --- | --- |
| `result.published.v1` | An Editor publishes a verified staged result | `result_id`, competition\_`event_id`, `athlete_ids`, `sport_key`, `ranking_keys` | Rankings, records, search, cache purge |
| `result.corrected.v1` | A published result is replaced by a corrected one | `old_result_id`, `new_result_id`, `athlete_ids`, `ranking_keys` | Rankings, records, search, cache purge |
| `result.retracted.v1` | A published result is withdrawn | `result_id`, `athlete_ids`, `ranking_keys`, `reason` | Rankings, records, search, cache purge |
| `match.published.v1` | An Editor publishes a verified match | `match_id`, competition\_`event_id`, `athlete_ids` | Head-to-head summaries, cache purge |
| `athlete.updated.v1` | An athlete is registered, or names, aliases, photo or affiliations change | `athlete_id`, `changed_fields` | Search, cache purge |
| `athlete.merged.v1` | Two athlete records are merged | `from_athlete_id`, `into_athlete_id` | Rankings, records, search, cache purge (old URL redirects) |
| `competition.updated.v1` | A competition is created, or its details or events change | `competition_id` | Search, cache purge |
| `ingestion.batch_uploaded.v1` | A curator uploads a CSV | `batch_id`, `source_key`, `sport_key` | The worker's `csv_import`, which stages the rows |
| `ingestion.batch_completed.v1` | An adapter run or CSV import finishes staging | `batch_id`, `source_key`, `staged`, `failed` | Curator review queue counters, metrics |

**Routing.** One topic exchange, `abtal.events`, with the event type as routing key. Each consumer has its own durable queue (for example `rankings.q` bound to `result.#` and `athlete.merged.*`; event types have three words and `*` matches exactly one) and its own dead-letter queue.

## Invariants

Each rule names where it is enforced. Rules in the database hold even if a service has a bug.

| Rule | Enforced by |
| --- | --- |
| A published result is never updated; a correction inserts a new row with `supersedes_id` and marks the old one `superseded` | Service, plus the trigger `result_is_immutable`: what a result says (and what it supersedes) never changes, its status only moves from published to superseded or retracted, and a retraction reason is set once |
| A result belongs to exactly one athlete or one team entry | CHECK constraint |
| The payload validates against its sport's schema version, and `schema_version` never changes after publishing | Service (via the sport plug-in) on stage and publish |
| Re-running an adapter or re-uploading a CSV never creates duplicates | Unique `staged_result.external_key` and unique (`source_key`, `external_id`) on `athlete_external_id` |
| Whoever entered or edited a result cannot verify it | CHECK `verified_by <> entered_by` and CHECK that `verified_by` is not among `edited_by`, plus a permission check in the service |
| Only the `editor` role can publish, correct or retract | Service permission layer, from Keycloak roles |
| One current national record per sport, discipline, category and condition | Partial unique index `WHERE is_current` |
| A merged athlete has no results of its own and redirects to the surviving athlete | Merge runs in one transaction and republishes each of the duplicate's results as the survivor's, superseding the old one (published results never change); CHECK on `status` and `merged_into_id` |
| The audit log is append-only | The trigger `audit_log_append_only` refuses UPDATE and DELETE today; database grants (no UPDATE, DELETE or TRUNCATE for the app role) follow when production gets a separate migration role |
| State changes and their events commit together | Outbox insert in the same transaction, in one shared unit-of-work helper |
| Each consumer handles an event at most once | `inbox` primary key, checked in the same transaction as the handler's writes |
| Public pages show no date of birth for athletes under 18 | Template and API serializer rule, with a test |

## Decisions

- **Events contain matches.** A competition holds events (for example men's singles); an event holds matches and the final placements. Placements are results and feed rankings; matches feed head-to-head history. The same structure covers pentathlon's fencing elimination bouts.
- **Rankings and records are rebuilt, not patched.** Each `result.*` event names the rankings it can change; the worker recomputes each one, and each record's history, from every published result, under an advisory lock. Rebuilding is idempotent, ignores event order, and makes corrections and retractions the same operation as publishing. A record history replays results in date order (then publication order within a day), so a record set and beaten on the same day is only kept if it was published first.
- **Adapters stage, curators decide.** An adapter run is one ingestion batch. Every page it fetches is kept unchanged (the document store, R2 in production) and becomes a snapshot source document; every result read from it is staged and reviewed like a CSV row, entered by `adapter:<source>` so that any one editor may verify it, and published pointing at that snapshot. A source whose terms forbid automated access is never used, whatever its robots.txt says (PRD, "Sources checked").
- **Seasons are calendar years** (January to December) for all four sports in v1. Each plug-in's `season_of()` can change this later without touching the core. Records are all-time.
- **UIPM publishes points per discipline.** Result pages list the total plus points and raw performance for each discipline (fencing, obstacle or riding, swimming, laser run). Older events use other formats (riding, or separate running and shooting), so the pentathlon plug-in ships one schema version per format.
- **Athlete matching:**
  - A source ID already linked to an athlete (for example a UIPM licence number) is confirmed automatically.
  - When a curator matches a row that carries a source ID, every other pending, unmatched row with the same ID (already staged, often from the same adapter run) is matched to the same athlete in the same transaction, each audited as `staged_result.matched_by_source_id` under that curator.
  - A score of 0.85 or more, from name similarity in Arabic and English plus date of birth and nation, becomes the top suggestion; the curator confirms with one click.
  - A score from 0.6 to 0.85 is listed as a possible match. Below 0.6, the curator is offered a new athlete.
  - Names alone never confirm a match. Thresholds are tuned after the first real imports.
  - A curator may decide that rows without a source ID are one person. "Create athletes from names" groups pending rows by sport and the name exactly as written; for each group the curator chooses, it registers one athlete and matches every row, the first audited as `staged_result.matched` and the rest as `staged_result.matched_by_name`, all under that curator. A group whose name looks like an athlete on the platform (checked again at that moment, not only when the rows were staged), is one word, or whose rows disagree on gender or date of birth is left for matching one by one. The system never groups by name on its own.
