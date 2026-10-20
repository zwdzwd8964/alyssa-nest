# Harvest — collecting a StreetEasy search into Nest

How to collect every listing that matches a search (for example *Queens, at or under $2,000, studio
or 1 bedroom*) into the active Nest dataset, with full detail-page data, without a scraper.
Written 2026-10-12 after the first real harvest; the tool lives in `tools/link-opener/`, and the
Add → **Harvest** page starts it.

## 1. The idea in one paragraph

StreetEasy can't be fetched by code (bot protection; see `DATA_COLLECTION_NORTH_STAR.md` §1, §6), but
the Nest capture extension already records every StreetEasy page the person opens in their own
Chrome. So a harvest is only **page-opening, organized**: open the search results page by page, let
the extension record the listing cards, then open each matching listing's own page so the extension
records its fees, deposit, description and photos. Every step is confirmed by reading Nest's own
database (read-only), which tells the tool when a page was captured, when the results ran out, and
what still needs opening.

## 2. The boundary it keeps

`DATA_COLLECTION_NORTH_STAR.md` §6 allows *queue-guided browsing* — one click opens a small batch
(≤ 5) of pages while the person stays present — and, since the maker's amendment of 2026-10-14, a
*human-started timed queue*. Everything else that cycles tabs unattended stays forbidden. So there
are exactly two ways to pace a run:

- **Batch mode.** Each press of the controller tab's button loads the next ≤ 5 pages into one viewer
  tab, then waits (`MAX_BATCH = 5`).
- **Timed queue** (`--queue`, the default on the Harvest page). One press starts it; then a page goes
  into the viewer tab every few seconds — at least 5 s (`MIN_DWELL`), and it moves on only once the
  page's capture is confirmed. A failed capture doubles the pace (up to 60 s, `MAX_PACE`; it never
  speeds back up within a run); 3 failures in a row stop it; 600 pages per run at most (`QUEUE_CAP`;
  200 until the maker raised it on 2026-10-19). `--skip-neighborhoods` leaves listing pages out by place.
  The controller tab shows a countdown, Pause and Stop. A test pins these limits.

In both modes:

- **The person's own browser.** Real Chrome, the person's own profile and session. No headless
  browser, no Playwright/Puppeteer against StreetEasy, no request replay.
- **No evasion.** If StreetEasy shows a verification page, captures stop arriving; the tool slows
  down, then stops for the person after 3 failures. It never solves or waits out a verification page,
  rotates profiles or addresses, or randomizes its timing to look human.

> History: the first version (2026-10-06 → 10-12) cycled pages automatically every 12–15 s. That
> broke §6 as written — the agent that built it had not read the data-collection doc. On 2026-10-12
> the Human chose the click-per-batch form; on 2026-10-14, finding a click every 5 pages too tiring
> for a 130-listing run, the Human amended §6 to allow the bounded timed queue above (pace 5 s, their
> choice, slowing down when the site pushes back). Recorded here so neither step is undone silently.

## 3. How a run goes

1. **Search pages.** `https://streeteasy.com/for-rent/<area>/<filters>?page=N`, 14 cards a page.
   After each page the tool counts the `listing_observations` rows of kind `search` written since the
   page opened (it marks the newest row id before opening — exact, unlike a time window). It stops at
   the first page that adds no new listing (StreetEasy repeats the last page past the end).
   Page 1 is a check: nothing captured → stop (extension off / wrong profile / verification page);
   most cards outside the limits → stop (the filters didn't apply).
2. **The matching list.** Found listings are filtered locally by the same limits (rent known and in
   range; bedrooms known and ≤ the cap) and those with a `detail` observation in the skip window
   (default 7 days) are dropped. The list is written to a file.
3. **Listing pages.** A fresh click starts this stage. Each page counts as captured when a `detail`
   observation appears; the tool moves on after the dwell (+ up to 15 s grace for the capture).
4. **Rerun = resume.** The database is the progress record: rerunning the same request repeats the
   (cheap) search pages and skips listings captured recently.

The viewer tab is opened by the button click itself (so Chrome never blocks it as a pop-up), reused
for every page, and closed when the run finishes, is stopped, or the command line dies (the controller
tab notices and closes it). Closing the viewer by hand just pauses: the next click reopens it and
re-opens the page that was interrupted.

## 4. Running it

**From Nest:** Add → Harvest (maker-only; local Nest only — a deployed Nest has no Chrome). Borough
(or *All five boroughs*, one search each) or neighborhoods, max rent, bedrooms, and *Search pages only*
(record every result now — a few clicks — and open the listing pages in a later run), or *Listing
pages only* (no search: open the listing pages of every listing already in the dataset that is inside
the limits and not captured in the skip window — `--listings-only` on the command line); optional: pasted StreetEasy URLs, Chrome profile, seconds per
page, pages per click, skip window. Start, switch to the *Link Opener* tab in Chrome, click (once, with the timed queue). The page
shows progress, the log, a Stop button, and past runs (`data/link-opener/runs/`).

**From a terminal** (repository folder):

```
python tools/link-opener/open_links.py harvest --area queens --max-rent 2000 --max-beds 1
python tools/link-opener/open_links.py harvest --area "astoria, long island city" --max-rent 2200 --max-beds 0
python tools/link-opener/open_links.py harvest "https://streeteasy.com/for-rent/queens/price:-2000%7Cbeds%3C=1"
python tools/link-opener/open_links.py profiles          # which Chrome profile has the extension
```

Other commands in the same script: `build` (the active dataset's listing links → `urls.txt` and a
click-through page `links.html`) and `open` (walk any URL list, a batch per click).

**Prerequisites:** local Nest running (`docs/OPERATIONS.md`), the capture extension installed in a
Chrome profile with its endpoint set to the local Nest (`http://127.0.0.1:8964/capture`).

### Into the hub: replaying a local harvest

A harvest runs on the maker's computer (it needs Chrome), but Alyssa uses the Railway hub. To get a
local harvest there without copying or merging database files:

1. Start the local Nest with `NEST_CAPTURE_ARCHIVE_DIR=<repo>/data/link-opener/capture-archive`
   *before* the harvest: every captured page is then also kept whole (`nest/capture_archive.py`).
2. Harvest as usual. Make a list of the listing pages to send (e.g. those detail-captured in this
   run, minus places you left out).
3. Back up the hub's active dataset (`railway volume … files download`, then `PRAGMA
   integrity_check` — downloads have come back truncated before).
4. Replay through the hub's own `/capture`:
   `open_links.py replay <archive> --to https://<hub>/capture --from-list <list> --token-env
   NEST_HUB_TOKEN --expect-dataset "<hub dataset label>"`. It refuses unless the hub shows that
   dataset, stops if a page lands elsewhere, and paces itself under the hub's rate limit. The hub
   ingests each page with its own code and ids, so its users' feedback is never touched.
5. Check the hub (counts, integrity of a fresh download, a few pages).

2026-10-19: NYC + New Jersey riverside, 415 listing pages replayed, 0 failed — the hub went from
139 to 553 listings. Reading the archive is slow on Windows (the antivirus scans each ~1.5 MB file
when it is opened), so the index reads only each file's first bytes.

## 5. Lessons that cost something

- **Chrome profile.** `chrome.exe <url>` opens in the *last-used* profile, which may not have the
  extension — the first run captured nothing for exactly this reason. The script now reads Chrome's
  profile list and each profile's extension settings, and `--profile auto` (the default) picks the
  profile whose extension sends to a local Nest. A profile whose extension has no endpoint set sends
  to the built-in default, the Railway hub.
- **StreetEasy URL filters.** Verified live: `price:-2000|beds<=1` (encoded `price:-2000%7Cbeds%3C=1`).
  `price:1000-2000` is StreetEasy's own range form. Area slugs are lower-case, hyphenated names
  (`long-island-city`, `hells-kitchen`); ambiguous names (Murray Hill exists in Manhattan and Queens)
  may need a pasted URL.
- **Paging cap.** Large searches list page 63 as their last page (~880 listings). If a sweep is still
  finding new listings at page 63 the tool says so — split the search (price bands, neighborhoods).
- **Detail pages add siblings.** A listing page also records "similar listings" cards as `search`
  observations; that is why detail confirmation looks only at `detail` rows.
- **Unknown stays unknown.** Most listing pages don't state the broker fee; Nest keeps it unknown
  rather than inferring "no fee" (I2).

## 6. The first harvest (2026-10-12)

Queens, ≤ $2,000, studio/1BR: 5 search pages → 41 listings, 40 within the limits; all 40 listing
pages captured (descriptions 40, deposits 40, laundry and subway 40, 712 photos; broker fee stated on
1). One result was senior housing (62+, income-limited) at $802 — worth a glance before trusting a
low rent.

## 7. Files

| File | What |
|---|---|
| `tools/link-opener/open_links.py` | the script: `build`, `open`, `harvest`, `profiles` (standalone; imports nothing from Nest) |
| `tools/link-opener/runner.html` | the controller page (the button, progress, Stop) |
| `tools/link-opener/template.html` | the click-through page `build` writes |
| `nest/harvest.py` | the Add → Harvest page's backend: request → command, one local run at a time, status |
| `nest/web/templates/harvest.html` | the page |
| `tests/test_harvest.py` | URL building, limits, the batch cap and dwell floor, profile detection, the routes |
