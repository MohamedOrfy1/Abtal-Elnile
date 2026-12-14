# Egyptian Athletes Platform — Vision & PRD

Dec 9, 2026 · @Mohamed Orfy

## Product vision

**Abtal El Nile** (أبطال النيل, "Champions of the Nile") is one searchable, bilingual home for every Egyptian athlete across every sport: profiles, results, records and rankings, in Arabic and English.

**Problem.** Results for Egyptian athletes are scattered across federation websites, PDFs, club Facebook pages and international federation databases. A fan cannot easily follow a swimmer's progress. A journalist writing a story has no quick, trustworthy way to get an athlete's career history or check whether a result is a national record. Smaller sports get almost no visibility.

**Vision.** Any Egyptian athlete, in any sport, can be found in seconds, with a complete and trustworthy career record.

**Value for v1 users.**

- **Fans:** discover athletes and get their latest results, rankings and records in one place.
- **Media:** look up verified career stats, records and head-to-head history quickly, with a source for every result.

**Product principle.** Every result shown publicly is curated and traceable to a source. Trust is the product.

## Users and personas

v1 serves two public audiences. One internal role keeps the data trustworthy.

| Persona | Who | Main need | How they use Abtal |
| --- | --- | --- | --- |
| Fan | Follows Egyptian sport, often one sport or club, mostly on mobile, Arabic first | "How did my athlete do, and where do they rank?" | Searches athletes, checks latest results and rankings |
| Sports journalist | Writes for news sites and social media, works on deadline | "Give me verified facts I can cite, fast." | Looks up career history, records and head-to-head, copies sourced stats, uses the public API |
| Curator (internal) | Platform data team; you in v1 | "Get results in quickly and correctly." | Runs source adapters and imports, resolves duplicate athletes, verifies and publishes |

Federations, clubs, scouts and athletes themselves are not v1 users. The data model must still leave room for them, because they are the natural next phase.

## Scope

v1 covers four sports, chosen because each records results in a different shape. If the model handles these four, adding a fifth sport should take a new plug-in, with no changes to the core.

| Sport | Result shape | Why it is in v1 |
| --- | --- | --- |
| Squash | Head-to-head match, best of 5 games, game scores | Egypt dominates world squash; high fan and media interest |
| Swimming | Timed result per event (stroke, distance, pool length), heats and finals | Time-based rankings and national records |
| Fencing | Final placing out of the field per weapon (sabre, épée, foil), pool and elimination bouts | Egypt's strongest Olympic combat sport, and a second head-to-head sport for the plug-in contract. Replaced weightlifting at build step 15: weightlifting's only source (IWF) is unreachable, and its attempt-by-attempt results don't fit CSV import well |
| Modern pentathlon | Five disciplines in one day (fencing, 200 m swim, obstacle course, laser run), each converted to points and summed; the laser run's finish order decides the final | Composite scoring across disciplines, and a format that changed in 2025 (obstacle course replaced riding), which tests schema versioning. Egypt won Olympic gold at Paris 2024 |

**In scope**

- Public athlete profiles with career history across clubs, sports and years
- Competitions, events and results for the four sports
- Computed national rankings and national records per sport, category and age group
- Bilingual search (Arabic and English) with filters
- Source adapters (scrapers and API clients) that pull results from public sources into the curator review queue
- A public read-only REST API with rate limits
- A curator console: manual entry, bulk CSV import, duplicate-athlete resolution, a verify-then-publish workflow, and an audit log

**Out of scope for v1**

- Self-service accounts for federations, clubs or athletes
- Live scoring and real-time match updates
- Fantasy games, betting or predictions
- Native mobile apps (the web app is responsive)
- Payments, sponsorships and scouting features
- Fan accounts, following, feeds and email notifications

**Assumptions**

- All data comes from public sources, pulled by source adapters or entered by curators. Every result stores its source URL or document.
- Traffic is read-heavy (well over 95% reads), with spikes around major events such as squash finals or the Olympics.
- Seed data for the demo is a mix of real public results and clearly labelled generated data.

## User stories

12 of the 15 stories are Must for the MVP. Should and Could stories are built only if the Must set is done and tested.

| ID | Epic | Story | Priority |
| --- | --- | --- | --- |
| US-01 | Discovery | As a fan, I search for an athlete by name in Arabic or English, including spelling variants (Mohamed, Mohammed, محمد), and find them | Must |
| US-02 | Discovery | As a fan, I open an athlete's profile and see bio, sport, current club, career timeline, latest results, rankings and records | Must |
| US-03 | Discovery | As a journalist, I filter athletes by sport, gender, age group, governorate and club | Must |
| US-04 | Discovery | As a journalist, I see the head-to-head history between two squash players | Should |
| US-05 | Results | As a fan, I browse a competition and see its results event by event | Must |
| US-06 | Results | As a fan, I see current national rankings per sport, category and age group | Must |
| US-07 | Results | As a journalist, I see national records and the history of who held each one | Should |
| US-08 | Results | As a journalist, I see the source of every result so I can cite it | Must |
| US-09 | Public API | As a developer at a media outlet, I read athletes, results and rankings through a documented REST API with an API key | Should |
| US-10 | Curation | As a curator, I add a competition and enter results in forms validated against that sport's rules | Must |
| US-11 | Curation | As a curator, I bulk import results from a CSV, review validation errors row by row, then commit | Must |
| US-12 | Curation | As a curator, I run a source adapter for a competition or athlete and review the pulled results before anything is published | Must |
| US-13 | Curation | As a curator, I get suggested matches when an imported athlete may already exist, and I merge or create | Must |
| US-14 | Curation | As a curator, I verify results before they go public, and every change is recorded in an audit log | Must |
| US-15 | Curation | As a curator, I correct a published result, and rankings and records update automatically | Must |
| US-15b | Curation | As a curator, after a source run stages hundreds of results, I create athletes for every source ID still waiting in one step (anyone who looks like an existing athlete stays for me to match); as an editor, I approve every ready result at once, never one I entered myself | Should |

## Functional requirements

**Athletes and identity**

- FR-1: Each person has one athlete record, whatever the number of sports, clubs or seasons. The record holds names in Arabic and English, known spelling variants, gender, date of birth, governorate and photo.
- FR-2: Career history is a set of dated affiliations: athlete → club or national team → sport → from/to dates.
- FR-3: Curators can merge two athlete records. The merge keeps every result and leaves a redirect from the old profile URL.

**Sports, competitions and results**

- FR-4: Each sport defines its disciplines, categories (age group, weight class, gender) and a versioned result schema. Results are validated against that schema on entry and on import.
- FR-5: A competition has a level (local, national, continental, world), dates, venue and events. An event holds results for individuals or teams.
- FR-6: Every result stores its source (URL or uploaded document) and a status: draft → verified → published, or rejected.
- FR-7: Only published results appear in public pages, search, rankings, records and the API.

**Rankings and records**

- FR-8: Rankings are computed per sport, discipline, category and season, using a ranking rule defined per sport (for example, best time for swimming, points table for squash).
- FR-9: A national record is detected automatically when a published result beats the current one. The record history is kept.
- FR-10: Publishing, correcting or retracting a result recomputes the affected rankings and records within 60 seconds.

**Search and discovery**

- FR-11: Search covers athletes, clubs and competitions in Arabic and English, tolerant to spelling variants and transliteration.
- FR-12: Search results can be filtered by sport, gender, age group, governorate and club.

**Source adapters**

- FR-13: Each external source has a pluggable adapter: fetch → parse → map to the sport's result schema. Its output enters the same staging and review flow as CSV import, and is never published directly.
- FR-14: Adapters are polite and repeatable. They respect robots.txt and the site's terms, rate-limit per host, store the raw page or file as provenance, and key results on the source's own IDs, so a re-run never creates duplicates.

**Curation**

- FR-15: Bulk CSV import runs in the background. It shows per-row validation errors and suggested athlete matches before anything is committed.
- FR-16: Every create, update, verify, publish and merge is written to an append-only audit log with actor, time and before/after values.
- FR-17: Curator roles: Curator (enter and import) and Editor (verify and publish). Nobody verifies their own entries.

**Public API**

- FR-18: A versioned read-only REST API (`/v1`) exposes athletes, competitions, results, rankings and records, documented with OpenAPI.
- FR-19: Anonymous API calls and API-key calls get separate rate limits.

## Non-functional requirements

These targets are what the architecture and load tests are judged against. They assume one small VPS cluster running k3s.

| Area | Requirement | Target |
| --- | --- | --- |
| Performance | Public page and API reads (athlete profile, rankings) | p95 < 150 ms at the API, cache warm |
| Performance | Search queries | p95 < 300 ms |
| Throughput | Sustained public read load on the demo cluster | 500 requests/s, error rate < 0.1% |
| Freshness | Published result visible in rankings, records, search and the API | < 60 s (eventual consistency) |
| Import | Bulk CSV import, validated and staged | 10,000 rows in < 2 min |
| Availability | Public read path, monthly | 99% overall (one free cloud VM, ADR-012); cached public pages stay available through Cloudflare while the server is offline |
| Data safety | Database backups | Daily snapshots plus WAL archiving; RPO ≤ 15 min, RTO ≤ 1 h, restore tested |
| Security | Curator access | OIDC login, JWT access tokens, role-based access, MFA for Editors |
| Security | Public surface | OWASP Top 10 covered, rate limiting, input validation, no personal data beyond public sporting facts |
| Privacy | Athlete data | Only publicly reported sporting data; a takedown request process; minors' profiles show no date of birth |
| Localization | Arabic and English | Full RTL support; every name and label stored in both languages where available |
| Observability | Traces, metrics, logs | OpenTelemetry traces across API, workers and queue; SLO dashboards and alerts for the targets above |
| Delivery | Build and deploy | Every merge to main is tested, scanned and deployed by GitOps; rollback in < 5 min |
| Cost | Infrastructure | < US$30 per month |

## Success criteria

Abtal is a portfolio project, so success means a reviewer can see the engineering quality within 10 minutes of opening the repo.

**Product**

- All 12 Must stories work end to end on the live demo.
- At least 200 athletes across the four sports, each with a real or clearly labelled generated career history.
- A fifth sport can be added as a new plug-in package with zero changes to the core. Show this in the demo.

**Engineering evidence in the repo**

- This PRD, a domain model, an architecture overview and at least 8 ADRs.
- An OpenAPI spec and event schemas, versioned in the repo.
- A published load-test report showing the NFR targets met (or honestly missed, with the reason).
- A trace screenshot following one published result from the API through the queue to rankings and search.
- CI that runs unit, integration and contract tests, linting, type checks and image scanning.
- A recorded chaos test: a worker killed mid-import, with no data lost and no duplicate results.

## Milestones

The plan fits four weeks by building a modular monolith with background workers, not microservices. Week 3 ends with every Must story working locally, which leaves week 4 for infrastructure and proof.

&#91;embedded content: 4-week plan · 4 phases, 4 gates\]

If week 2 slips, head-to-head (US-04) and record history (US-07) are cut first; the infrastructure work in week 4 is not.

## Decisions and open questions

**Decided**

- Name: Abtal El Nile (أبطال النيل).
- Frontend: HTMX with server-rendered FastAPI templates (Jinja2). No separate frontend app.
- Fan accounts: not in v1. No following, feeds or email digests.
- Data: one source adapter per external source, feeding the curator review queue. Local championships that only exist as federation PDFs or posts go through CSV import.
- Name variants come from both a curated list and transliteration rules. Curators keep each athlete's approved Arabic and English names and known spellings (`athlete_alias`). Transliteration rules and the Arabic normalizer (ADR-006) generate extra variants at search and match time; a generated variant is never shown as a name, and is stored only when a curator confirms it (an alias of kind `transliteration`).
- Squash results carry the draw's PSA tier (result schema v2), so the points table weighs a Challenger below a Platinum. The tier factors are provisional, like the rest of the table.

**Data sources per sport**

| Sport | Primary source | Access | What it gives us |
| --- | --- | --- | --- |
| Squash | Wikipedia's PSA season pages, such as [2025–26 PSA Squash Tour](https://en.wikipedia.org/wiki/2025%E2%80%9326_PSA_Squash_Tour) | HTML of `/wiki/` article pages (CC BY-SA 4.0) | Every PSA tour event, men's and women's: champion, runner-up, semi-finalists and quarter-finalists, with each player's nation and the event's tier. One page per season, from 2022–23 |
| Swimming | Wikipedia's [List of Egyptian records in swimming](https://en.wikipedia.org/wiki/List_of_Egyptian_records_in_swimming) (planned) | HTML of the article page (CC BY-SA 4.0) | Egyptian records, long and short course: event, time, round, swimmer, date, meet and location, each citing the original results |
| Fencing | CSV import only: the FIE's terms forbid reuse (Sources checked) | Curators enter results from federation and FIE result sheets | Placings, field sizes, rounds reached |
| Modern pentathlon | [UIPM World Pentathlon](https://www.uipmworld.org/world-ranking/modern-pentathlon/) (checked at build step 15: used) | HTML scraping; the past-events list also downloads as Excel | World rankings per age group and gender, with name, date of birth, nation and UIPM licence number, plus a past-events archive back to the 1990s that includes World Cups held in Cairo |

**Sources checked (December 10, 2026)**

Before writing an adapter we read the source's robots.txt and terms of use, and drop any source that forbids automated access. robots.txt allowing a crawler is not enough: the terms decide.

| Source | robots.txt | Terms of use | Decision |
| --- | --- | --- | --- |
| SquashInfo | Allows all crawlers | Content may not be "copied, reproduced, distributed, republished, downloaded, scraped" without written consent, nor anything derived from it passed to third parties | Dropped |
| World Aquatics | Allows all crawlers | Prohibits "using any data mining, robots or similar data gathering or extraction methods"; personal use only | Dropped |
| PSA Squash Tour | Allows most pages; blocks player profiles | One copy for personal, non-commercial use; nothing distributed or shown on another site | Dropped |
| SwimRankings | Allows all crawlers, but pages sit behind a Cloudflare bot check | Not readable without a browser | Dropped |
| IWF | Behind a Cloudflare bot check, even robots.txt (checked again December 13, 2026) | Not readable without a browser | Dropped; weightlifting left v1 |
| FIE | Allows all crawlers | "No part of this site may be reproduced, stored in a retrieval system or transmitted … without the written permission of FIE" | Dropped: fencing comes in by CSV |
| UIPM | Allows crawling, one request per 10 seconds (December 13, 2026) | No terms of use, copyright or reuse notice anywhere on the site | Used, politely: 10 s between requests, a contact in the User-Agent, every result linked to its UIPM page. Dropped at once if UIPM objects |
| Wikipedia | Allows `/wiki/` article pages; forbids `/w/` and `/api/` | Content under CC BY-SA 4.0. Automated use is allowed when it isn't abusive and sends a User-Agent with contact details | Used: the adapter fetches article pages only, and links every result to the exact revision it came from |

**Still open**

- [x] Read each source's terms of use and robots.txt before writing its adapter. Drop any source that forbids automated access. Done for every v1 sport (the table above).
- [x] Does the pentathlon schema keep every discipline? Yes: UIPM result pages show points and raw performance per discipline.
- [x] Where do Arabic–English name variants come from? Both: a curated list and transliteration rules (see Decided).
