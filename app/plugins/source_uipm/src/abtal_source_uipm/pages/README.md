# Saved pages for the contract suite

These excerpts are what the plug-in's tests parse, so no test touches the network. Each was
fetched once on December 14, 2026 within UIPM's robots.txt (crawl delay 10 seconds).

| File | Source | What was kept |
| --- | --- | --- |
| `past-events.2026-03-01.2026-05-31.excerpt.html` | [UIPM past events, pentathlon, 1 March to 31 May 2026](https://www.uipmworld.org/past-events?field_subsport=Pentathlon&field_start_end_date_value%5Bdate%5D=01%20Mar%202026&field_start_end_date_value2%5Bdate%5D=31%20May%202026), first page | The event list and its pager, unchanged; the site's header, menus, footer and scripts are left out |
| `uipm-2026-pentathlon-world-cup-1.excerpt.html` | [UIPM 2026 Pentathlon World Cup, Cairo](https://www.uipmworld.org/event/uipm-2026-pentathlon-world-cup-1) | The event's header and its results section, unchanged, with four of its eleven results tables (men's qualification A, semi-final A and final; women's final); the other tables, the shooting-series data and the rest of the page are left out |

The results belong to UIPM World Pentathlon. Its site has no terms of use or reuse notice (PRD,
"Sources checked"); the excerpts are kept only so the parser can be tested, and are removed if
UIPM objects.
