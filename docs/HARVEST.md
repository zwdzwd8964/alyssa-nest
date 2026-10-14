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
(≤ 5) of pages while the person stays present — and forbids unattended tab cycling. So:

- **A person starts every batch.** The controller tab has one button; a press loads the next ≤ 5
  pages into one viewer tab (one after another, ≥ 8 s each, default 12 s), then waits. There is no
  automatic mode and no option to create one (`MAX_BATCH = 5`, `MIN_DWELL = 8` in the script; a test
  pins both).
- **The person's own browser.** Real Chrome, the person's own profile and session. No headless
  browser, no Playwright/Puppeteer against StreetEasy, no request replay.
- **No evasion.** If StreetEasy shows a verification page, captures stop arriving; the tool notices
  (three listing pages in a row with no capture) and stops for the person. It never solves, retries
  around, or rotates anything.

> History: the first version (2026-10-06 → 10-12) cycled pages automatically every 12–15 s. That
> broke §6 as written — the agent that built it had not read the data-collection doc. The Human
> chose the click-per-batch form on 2026-10-12 rather than amending §6; the automatic loop was
> removed. Recorded here so it is not rebuilt.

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
page, pages per click, skip window. Start, switch to the *Link Opener* tab in Chrome, click. The page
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
