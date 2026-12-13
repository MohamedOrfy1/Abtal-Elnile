# Abtal El Nile — Design System

Exported on 2026-12-13 from the design system artifact, which stays the source of truth: https://claude.ai/artifact/Ybykp5UEpmjAHMmzTFm25H (see also the canvases *Abtal El Nile — platform UI* and *Abtal El Nile — brand directions*). When the artifact changes, export it again; don't edit this copy by hand.

Every template and stylesheet follows this document (CLAUDE.md, ADR-004). Tokens become CSS custom properties named after the token (`--red-600`, `--radius-row`).

## Notes for this codebase

Points where the artifact disagrees with itself or with the PRD, and what the code does until it is fixed:

- **Fonts.** The brand book and CLAUDE.md use **Changa** (display) and **IBM Plex Sans Arabic** (text) only. The Logos, RankBadge and StatBlock notes still name Lalezar and the ScoreChip note names Tajawal, which are left over from an earlier direction. The code uses Changa wherever they say Lalezar or Tajawal.
- **Follow.** PillButton describes a Follow toggle, and the header shows a "تابِع أبطالك" pill. Fans have no accounts in v1 (PRD), so neither is built.
- **Motion.** The four movements below are allowed. Nothing loops, and `prefers-reduced-motion: reduce` turns all of them off.
- **Posts.** The 1080 × 1350 social posts and their `Posts` type groups are outside this codebase. They are kept here for completeness.
- **The curator console** (build step 12) uses the same tokens and type as the website. It has no hero panel or folder cards: it uses plain `surface` tables and forms on `paper`.

---

## Brand book

**أبطال النيل** follows Egyptian athletes in every sport, worldwide, and tells fans how they did the moment it happens, in Arabic first. This system is the **Flag Red** look: the flag's red, black and white, a podium for a logo, and bold condensed type. It covers the website (the E2 direction: black hero panels, folder cards, pill buttons) and the social posts (1080 × 1350).

### Content fundamentals

**Voice.** A proud fan who gets the facts right. Short, warm, never shouting. Celebrate wins plainly; report losses with respect ("خرج من دور الـ16 بعد مباراة قوية"), never mockery of anyone.

**Language.** Arabic first, in simple Modern Standard Arabic that any Egyptian reads at a glance. English only as a small second line (an athlete's Latin name, a source's name).

**Headlines** are the result in 2 to 4 words, in `display-xl` inside the red band: *ذهب في القاهرة*, *إلى ربع النهائي*, *حصاد اليوم*, *أبطالنا هذا الأسبوع*. No exclamation marks, no emoji.

**Names.** Athletes are written in Arabic as Egyptian media spell them (أحمد هشام، زياد السيسي). Keep one spelling per athlete in the translation table; the Latin name may sit under it in `tag` style.

**Sport terms** (Egyptian usage):

| Sport / event | Write |
| --- | --- |
| Fencing | مبارزة |
| Sabre / Épée / Foil | سلاح السابر / سلاح سيف المبارزة / سلاح الشيش |
| Squash | إسكواش |
| World Cup / Grand Prix | كأس العالم / الجائزة الكبرى |
| Round of 16 / Quarter-final / Semi-final / Final | دور الـ16 / ربع النهائي / نصف النهائي / النهائي |

**Numbers** use Western digits (207, #7, 11-7): they are what Egyptian sports media use and they read fastest in scores. Dates as *14 نوفمبر 2026*; times always "بتوقيت القاهرة".

**Facts.** Every post carries its source in the footer (`footnote`). Unknown details are left out, never guessed. Photos are official or used with permission; otherwise the post uses the photo slot's layout without a photo.

### Visual foundations

**Colour.** Red, ink and paper do all the work:

- `red-600` is the header band of every post: it makes the page recognisable from a thumbnail before anything is read. Red also marks the Egyptian side: their score, their count.
- `ink` carries text and the solid blocks (stats, sport tags, next-match bar), with `on-brand` text.
- `paper` is the ground; `surface` rows sit on it with a `line` border.
- **Gold, silver and bronze are for medals only** (`medal-gold`, `medal-silver`, `medal-bronze`). If gold appears, someone won something. Never use them for decoration.

**Type.** Two families from Google Fonts: **Changa** (`display`, weights 700 and 800), a condensed Kufi for anything people should see first: names, headlines, numbers, buttons; **IBM Plex Sans Arabic** (`text`) for everything read second. Load both with one link:

```html
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Changa:wght@500;700;800&family=IBM+Plex+Sans+Arabic:wght@400;500;700&display=swap">
```

The `Web` type groups are for the website at desktop size; on phones, halve the display sizes. The `Posts` groups are for 1080 px social posts.

### Website (E2)

Every page follows the same rhythm, on `paper`, right to left:

1. **Header:** podium mark + wordmark (Changa 800), the main navigation in `web-nav`, and the outlined "تابِع أبطالك" pill with its red arrow.
2. **Hero panel:** `ink`, `radius-panel`, padding 48: the title in `web-hero`, outlined chips above it, the photo slot in the middle, and two or three big numbers (`web-stat`) separated by thin `ink-muted` rules. Gold numbers only for medals.
3. **Content:** a `web-h2` heading, rows in `radius-row` white cards with rank badges, and **FolderCards** beside them.
4. **Call to action:** a `surface-sunk` panel (`radius-panel`) with a headline, one sentence and the primary **PillButton**.
5. **Source line:** every page ends with its data source and "آخر تحديث".

Corners are generous on the web (`radius-row` 20, `radius-card` 24, `radius-panel` 32) and small on posts (`radius-sm`, `radius-md`). No shadows, no gradients.

### Motion

Motion explains, never decorates. Four movements only:

| Moment | Movement | Timing |
| --- | --- | --- |
| Page load | Sections fade up 18px, one after another | 0.6s each, 0.1s apart, ease-out |
| Big numbers | Count up once from 0 | 0.9s, ease-out |
| Hover on a card or row | Lifts 4px; its arrow nudges 3px toward the reading direction | 0.25s |
| Follow | Button turns red, the bell rings once | 0.6s |

Nothing loops, nothing moves on its own after load, and with *reduce motion* switched on in the visitor's settings there is no animation at all.

**Layout.** Every post is 1080 × 1350, right to left (`dir="rtl"`):

1. **Header band** (`red-600`, padding `space-7` × `space-8`): podium mark + wordmark on the start side, sport or date on the end side, then one `display-xl` headline.
2. **Body** on `paper` (padding `space-6` × `space-8`): the content of the post type.
3. **Footer** pinned to the bottom: Facebook page name on the start side, source on the end side, `footnote` in `ink-muted`.

Corners are small (`radius-sm` 8, `radius-md` 12): sporty, not soft. No shadows, no gradients: flat colour blocks like a scoreboard.

**Post types** (see the canvas *Abtal El Nile — brand directions*, column "B · Post templates"; the website pages are on *Abtal El Nile — platform UI*):

| Post | Headline | Body |
| --- | --- | --- |
| Medal / title | ذهب في القاهرة | Photo slot + name + story, three stat blocks |
| Next round | إلى ربع النهائي | Photo slot, Egyptian vs opponent with set score, score chips, next-match bar |
| Daily recap | حصاد اليوم | Event label, result rows with rank badges |
| Weekly preview | أبطالنا هذا الأسبوع | Event rows with sport tag and Egyptian count |

### Iconography and logo

The logo is the **podium mark**: three bars, the tallest in the centre. On paper the centre bar is `red-600` (first place is red, like the flag); on a red band it turns `on-brand` white. The wordmark is *أبطال النيل* set in Changa 800 beside it; the Latin *ABTAL EL NILE* in Changa with wide letter-spacing, only where Latin is needed. Files are in **Logos**.

No emoji. On the website, icons are simple 2px stroke line icons (search, bell, arrow, calendar); in posts, none: tags, numbers and colour carry the meaning. Rank is shown with a `RankBadge`, not a medal emoji.

### Accessibility

Every text pair in this system passes 4.5:1 (see each token's note). Never put `ink-muted` on `red-600`, or red text on `ink`. Write alt text for every post image that states the result in one sentence ("أحمد هشام بطل كأس العالم لسلاح السابر في القاهرة").

---

## Tokens

### Colour (one theme: light)

| Token | Value | Usage |
| --- | --- | --- |
| `red-600` | `#c8102e` | Brand red. The header band on every post, the centre bar of the podium mark, key numbers and Egyptian scores on paper. White text on it passes (5.9:1); as text on paper it passes (5.6:1). |
| `red-700` | `#a00d25` | Pressed or hover red, and red text on surface-sunk (6.9:1). |
| `ink` | `#111111` | Primary text on paper and surface; the side bars of the podium mark; stat blocks, sport tags and the next-match bar. |
| `ink-muted` | `#55524c` | Secondary text on paper and surface: places, dates, sources, labels (7.4:1 on paper). |
| `on-ink-muted` | `#d9d6ce` | Secondary text on ink blocks, such as the 'next match' label (13:1). |
| `on-brand` | `#ffffff` | Text and the podium centre bar on red-600 and on ink. |
| `paper` | `#fafaf7` | Post and page background. |
| `surface` | `#ffffff` | Cards and rows that sit on paper (event rows, result rows). |
| `surface-sunk` | `#efede6` | Photo slots and lost-game score chips. |
| `line` | `#e4e1d8` | Decorative card borders on paper. Not for controls: too light for 3:1. |
| `line-strong` | `#8a867d` | Dashed photo-slot borders and any control border (3.5:1 on paper). |
| `medal-gold` | `#d4a017` | MEDALS ONLY: 1st place badge, the word for 1st on ink. Ink text on it (8.0:1). Never decoration. |
| `medal-silver` | `#a7a9ac` | MEDALS ONLY: 2nd place badge. Ink text on it (8.0:1). |
| `medal-bronze` | `#9a5b28` | MEDALS ONLY: 3rd place badge (fencing has two). White text on it (5.4:1). |

### Type

Families:

- `display`: `Changa, Tahoma, sans-serif`
- `text`: `"IBM Plex Sans Arabic", Tahoma, sans-serif`

#### Web · display (`display`)

| Style | Size | Line height | Weight | Sample | Usage |
| --- | --- | --- | --- | --- | --- |
| `web-hero` | 112px | 0.95 | 800 | أحمد هشام | The one name or title in a page's black hero panel (desktop). On phones about 56px. |
| `web-stat` | 72px | 1 | 800 | 207 | Big numbers in the hero: ranking, placing, counts. They count up once on load. |
| `web-h2` | 48px | 1 | 800 | آخر النتائج | Section headings on paper. |
| `web-card-title` | 26px | 1.1 | 800 | القادم | The title at the top of a folder card. |
| `web-row-title` | 22px | 1.2 | 700 | كأس العالم · القاهرة | Athlete and event names in result rows. |
| `web-nav` | 17px | 1.2 | 700 | البطولات | Top navigation, pill buttons, tabs. |

#### Web · text (`text`)

| Style | Size | Line height | Weight | Sample | Usage |
| --- | --- | --- | --- | --- | --- |
| `web-body` | 17px | 1.8 | 400 | تابِعه، وتصلك نتيجته لحظة انتهاء البطولة. | Paragraphs on paper or in panels. |
| `web-meta` | 14px | 1.5 | 400 | 14 نوفمبر 2026 · من بين 207 مبارزين | Dates, places, captions under titles; sources and last-updated lines (13px). |
| `web-chip` | 14px | 1.3 | 400 | مبارزة · سلاح السابر | Outlined chips and tags. |

#### Posts · display (`display`)

| Style | Size | Line height | Weight | Sample | Usage |
| --- | --- | --- | --- | --- | --- |
| `display-xl` | 148px | 1 | 800 | ذهب في القاهرة | The one headline in a post's red band (1080 px wide post). One line; cut words before shrinking. |
| `display-l` | 112px | 1 | 800 | أحمد هشام | The athlete's name on a single-athlete card. |
| `display-m` | 72px | 1.05 | 800 | [3] | Big numbers: Egyptian counts, set scores. |
| `headline` | 52px | 1.1 | 800 | جائزة أورليانز الكبرى | Row titles: event names, athlete names in lists; stat values. |
| `brand-lockup` | 46px | 1 | 800 | أبطال النيل | The wordmark beside the podium mark in a header band. |

#### Posts · text (`text`)

| Style | Size | Line height | Weight | Sample | Usage |
| --- | --- | --- | --- | --- | --- |
| `body-l` | 30px | 1.45 | 400 | يتوج بكأس العالم لسلاح السابر أمام جمهوره في القاهرة | The one-sentence story under a name. |
| `label` | 26px | 1.3 | 700 | مبارزة · سلاح السابر | Sport and event line in the header band; section labels. |
| `meta` | 24px | 1.4 | 400 | أورليانز، فرنسا · 3 إلى 5 ديسمبر | Place and dates under a row title. |
| `tag` | 22px | 1.3 | 700 | إسكواش | Sport tags, stat captions, medal tags. |
| `footnote` | 22px | 1.4 | 400 | المصدر: الاتحاد الدولي للمبارزة FIE | Footer: page name and source. Every post carries a source. |

### Spacing

| Token | Value | Usage |
| --- | --- | --- |
| `space-1` | `8px` | Gap inside chips; between podium and wordmark lines. |
| `space-2` | `12px` | Gap between stat blocks and between score chips. |
| `space-3` | `16px` | Gap between rows in a list. |
| `space-4` | `24px` | Padding inside rows and stat blocks; gap between row parts. |
| `space-5` | `32px` | Gap between a photo slot and its text. |
| `space-6` | `48px` | Top and bottom padding of the post body. |
| `space-7` | `56px` | Top and bottom padding of the header band. |
| `space-8` | `72px` | Side margin of every post (1080 px wide). |
| `space-9` | `40px` | Web page side padding; gap between a section's two columns. |

### Radius

| Token | Value | Usage |
| --- | --- | --- |
| `radius-sm` | `8px` | Post tags and score chips. |
| `radius-md` | `12px` | Post rows, stat blocks, photo slots. |
| `radius-row` | `20px` | Web result rows and list cards. |
| `radius-card` | `24px` | Folder cards (three corners; the tab side is square) and photo slots on the web. |
| `radius-panel` | `32px` | The black hero panel and full-width call-to-action panels. |
| `radius-pill` | `999px` | Pill buttons, the round arrow button, chips, tabs. |
| `radius-round` | `50%` | Rank badges and the profile picture crop. |

---

## Logos

The podium mark: three bars, the tallest in the centre (first place).

- `podium-mark.svg`: for paper and white grounds. Centre bar `red-600`, side bars `ink`.
- `podium-mark-on-red.svg`: for the red header band. Centre bar `on-brand` white, side bars `ink`.
- `profile-picture.svg`: the Facebook and Instagram profile picture, 512 × 512, mark centred on `paper`. Platforms crop it to a circle; the mark sits inside the safe area.

Keep clear space of half the mark's width on every side. Never recolour the bars, add a gradient, or put the paper version on red. The wordmark أبطال النيل is live text in Lalezar (`brand-lockup`), not a file: set it beside the mark with `space-3` between them.

The SVG files are uploads in the artifact (group *Logos*). Copy them into the app's static files when the first template needs them.

---

## Components

### FolderCard

The signature card of the website: a rounded card with a tab on its start (right) corner, like a folder. Use it for one thing people can open: an athlete, an event, a sport, the next event.

- **Colours:** `red-600` with `on-brand` text for the main story (a champion, the lead sport); `ink` with `on-brand` for secondary; `surface-sunk` with `ink` for dates and calendars. At most one red card per row.
- **Shape:** `radius-card` on three corners, the start-top corner square; the tab is 55% of the width, 30px tall, rounded 18px on top, same colour as the card. Leave 22px above the card for its tab.
- **Inside:** a `web-card-title` at the top; one big value in the middle (a name, a date, a number); a footer line with a label and the round arrow button.
- **Motion:** lifts 4px on hover, its arrow nudges toward the reading direction. No other movement.
- The whole card is one link. Consumer provides the title, the main value, its caption and the footer label.

### PillButton

The website's buttons: a black pill with its label, paired with a red round arrow button; an outlined pill for secondary actions; and a small outlined chip for labels.

- **Primary:** `ink` pill, `on-brand` label in `web-nav` (Changa 700), height 56 (48 in headers), `radius-pill`; beside it a 56px `red-600` circle with the arrow, 6px apart. One primary pair per screen area.
- **On a black panel:** the pill turns `on-brand` white with `ink` text; the red circle stays red.
- **Secondary:** outlined pill, 2px `ink` border; on hover it fills `ink` with `on-brand` text (a colour change, no movement).
- **Chip:** 1px `ink` border, `radius-pill`, `web-chip` text. Not clickable unless it says so.
- **Follow:** the follow button is a toggle (`aria-pressed`). Following turns it `red-600` with the label "تتابع …", and the bell rings once. Unfollowing goes back without animation.
- **Motion:** the arrow nudges 3px toward the reading direction on hover. Touch targets are at least 44px.

### RankBadge

An 88 px circle showing where an athlete finished, at the start of a result row.

- 1st `medal-gold` with `ink` text; 2nd `medal-silver` with `ink`; 3rd `medal-bronze` with `on-brand` (fencing has two 3rds: both bronze); 4th and below `ink` with `on-brand`.
- Number in Lalezar: 52 px for one digit, 44 px for two, 36 px for three.
- Shows the final placing only. A world ranking is written as text (*التصنيف العالمي 7*), never in a badge.

### ResultRow

One Egyptian's final placing in an event, in the daily recap.

- Same card as `EventRow`. Start: `RankBadge`. Middle: name in `headline`, one fact in `tag` weight 400 `ink-muted` (world ranking, or the round reached).
- End: a red `SportTag` outcome (*ذهبية*, *فضية*, *برونزية*) only for medals.
- Order rows by placing, best first. Group by event under one `label` line naming it.

### EventRow

One upcoming event: what, where, when, and how many Egyptians are in it.

- `surface` card with a 2 px `line` border on `paper`, `radius-md`, padding `space-4` × 28 px; rows stack with `space-3` between them.
- Start side: `SportTag`, event name in `headline`, place and dates in `meta` `ink-muted`.
- End side: the Egyptian count in `display-m` `red-600` over *مصريين* (`tag`). The count is the reason people stop scrolling: always show it.
- Only events with at least one Egyptian entered. Up to 4 rows per post; more goes to a second post.

### SportTag

A small solid chip that names the sport (and weapon or category) above a row title.

- `ink` background, `on-brand` text, `tag` style, `radius-sm`, padding 4 × 14 px. Sits at the start of its row, never stretched.
- One variant in `red-600` marks an outcome inside a result row (*ذهبية*, *متأهل*). Use it at most once per row.
- Never use medal colours for tags.

### StatBlock

A solid `ink` block with one big value and a caption; used in a row of three on the medal card.

- `ink` background, `radius-md`, padding 22 × 26 px. Value in Lalezar 56 px `on-brand`; caption `tag` weight 400.
- The value is `medal-gold` only when it states a medal (*الأول*). Everything else stays `on-brand`.
- Always three in a row, in this order: placing, world ranking, date. Real data only; drop a block rather than invent one.

### ScoreChip

One game's score in a squash match (or a bout score), shown in a row of chips.

- Won by the Egyptian: `ink` background, `on-brand` text. Lost: `surface-sunk`, `ink` text. Light vs dark, so the difference survives in grayscale.
- 28 px Tajawal bold, `radius-sm`, padding 10 × 18 px, `space-2` apart. Write each score `dir="ltr"`, the Egyptian's points first.

### PhotoSlot

The space reserved for an athlete photo: 360 × 420 on a medal card, 300 × 340 on a next-round card.

- Filled: the photo, cropped to cover, `radius-md`, no border.
- Empty: `surface-sunk` with a 3 px dashed `line-strong` border and a bracketed note, for drafts only. Never publish an empty slot: switch to the layout without a photo instead.
- Photos must be official (federation, club, athlete's own account with permission) or licensed. Credit them in the footer.

### HeaderBand

The red band at the top of every post: podium mark and wordmark, a sport or date line, and one headline.

- **Background** `red-600`, text `on-brand`; padding `space-7` top and bottom, `space-8` at the sides.
- **Top row:** podium mark (the *on-red* version: white centre bar) + `brand-lockup` wordmark on the start side; `label` on the end side with the sport and event (*مبارزة · سلاح السابر*) or the date (*السبت 14 نوفمبر 2026*).
- **Headline:** `display-xl`, the result in 2 to 4 words. One line is the goal; if it wraps, shorten the words before shrinking the size.
- The consumer provides: headline, sport/date line.
