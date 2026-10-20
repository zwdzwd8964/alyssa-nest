"""Link opener: open StreetEasy pages in your own Chrome, a click at a time, and let the Nest
capture extension record them.

Standalone on purpose -- it imports nothing from the Nest app and only ever opens Nest's SQLite
files read-only. Commands:

    build     the active dataset's listing URLs -> urls.txt + links.html (a page to click through)
    open      walk a URL list in one viewer tab, a batch of pages per click
    harvest   StreetEasy search results page by page, then every matching listing's own page,
              each step checked against the Nest database; a batch of pages per click
    profiles  the Chrome profiles that have the Nest capture extension (JSON)
    replay    send archived captures (NEST_CAPTURE_ARCHIVE_DIR) to another Nest's /capture

Examples:

    python tools/link-opener/open_links.py build --show
    python tools/link-opener/open_links.py open data/link-opener/urls.txt
    python tools/link-opener/open_links.py harvest --area queens --max-rent 2000 --max-beds 1

How 'open' and 'harvest' drive the browser: they start a small controller page on 127.0.0.1 in
Chrome, which loads pages into ONE viewer tab; the viewer tab is closed when the run ends, is
stopped, or the command line dies. Two ways to pace it (DATA_COLLECTION_NORTH_STAR §6):

    batch mode (default)  each click on the page's button opens the next <= 5 pages
    --queue               one click starts a timed queue: a page every --dwell seconds (>= 5),
                          slowing down by itself when captures fail, stopping after 3 failures in
                          a row or 600 pages, with Pause and Stop on the page (§6 as amended by the
                          maker on 2026-10-14 and 2026-10-19)

It never solves or bypasses a verification page, rotates profiles, or randomizes its timing.
The method and its lessons: docs/HARVEST.md.

A list file is one URL per line; anything after the URL (tab or spaces) is a label.
Blank lines and lines starting with '#' are ignored.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from html import escape as html_escape
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_DATA = REPO / "data"
DEFAULT_OUT = DEFAULT_DATA / "link-opener"
TEMPLATE = HERE / "template.html"
RUNNER = HERE / "runner.html"

MAX_BATCH = 5         # batch mode: one click opens at most 5 pages (DATA_COLLECTION_NORTH_STAR §6)
QUEUE_CAP = 600       # queue mode: pages per run (§6 as amended by the maker: 200 on 2026-10-14, 600 on 2026-10-19)
MIN_DWELL = 5.0       # seconds on each page, at least (the maker's choice, 2026-10-14)
DEFAULT_DWELL = 5.0
MAX_PACE = 60.0       # a failed capture doubles the pace, up to this; a run never speeds back up
ACK_WAIT = 30.0
PAGE_GONE = 60.0      # the controller page re-polls at least every 20s; silence this long = gone


# ---------- build: databases -> list ----------

def discover_databases(data_dir: Path) -> list[dict]:
    """Registered databases (data/databases.json), active first; falls back to nest.db."""
    registry = data_dir / "databases.json"
    if registry.exists():
        reg = json.loads(registry.read_text(encoding="utf-8"))
        active = reg.get("active")
        dbs = [
            {"id": d["id"], "label": d.get("label") or d["id"],
             "path": data_dir / d["file"], "active": d["id"] == active}
            for d in reg.get("databases", [])
        ]
        dbs.sort(key=lambda d: not d["active"])
        return [d for d in dbs if d["path"].exists()]
    nest = data_dir / "nest.db"
    return [{"id": "main", "label": "nest.db", "path": nest, "active": True}] if nest.exists() else []


def is_listing_url(url: str) -> bool:
    """Real listing pages only: drops the bare homepage and saved search-result pages."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    path = parts.path.strip("/")
    return bool(path) and not path.startswith("for-rent")


def url_key(url: str) -> str:
    parts = urlsplit(url.strip())
    return f"{parts.netloc.lower()}{parts.path.rstrip('/').lower()}?{parts.query}"


def read_listings(db: dict) -> list[dict]:
    con = sqlite3.connect(db["path"].resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM listings ORDER BY id")]
    finally:
        con.close()
    return rows


def beds_text(row: dict) -> str:
    unit = (row.get("unit_type") or "").strip()
    if unit:
        return "Studio" if unit.lower() == "studio" else unit
    beds = row.get("bedrooms")
    if beds is None:
        return ""
    return "Studio" if beds == 0 else f"{beds:g}BR"


def rent_text(rent) -> str:
    return f"${rent:,.0f}" if rent else ""


def collect(dbs: list[dict]) -> tuple[list[dict], dict]:
    items: dict[str, dict] = {}
    skipped = {"no_url": 0, "not_a_listing": 0, "duplicate": 0}
    for db in dbs:
        db["count"] = 0
        for row in read_listings(db):
            url = (row.get("url") or "").strip()
            if not url:
                skipped["no_url"] += 1
                continue
            if not is_listing_url(url):
                skipped["not_a_listing"] += 1
                continue
            key = url_key(url)
            if key in items:
                if db["id"] not in items[key]["d"]:
                    items[key]["d"].append(db["id"])
                    db["count"] += 1
                else:
                    skipped["duplicate"] += 1
                continue
            db["count"] += 1
            items[key] = {
                "u": url,
                "a": (row.get("address") or row.get("title") or "").strip(),
                "h": (row.get("neighborhood") or "").strip(),
                "b": beds_text(row),
                "r": row.get("rent") or 0,
                "s": (row.get("status") or "").strip(),
                "d": [db["id"]],
                "seen": row.get("last_seen_at") or row.get("created_at") or "",
            }
    return list(items.values()), skipped


def label_of(item: dict) -> str:
    bits = [item["a"], item["h"], item["b"], rent_text(item["r"])]
    if item["s"] and item["s"] != "active":
        bits.append(f"[{item['s']}]")
    return " | ".join(b for b in bits if b)


def cmd_build(args) -> int:
    data_dir = Path(args.data_dir)
    dbs = discover_databases(data_dir)
    if args.db != "all":
        dbs = [d for d in dbs if d["id"] == args.db or (args.db == "active" and d["active"])]
    if not dbs:
        print(f"No database found under {data_dir} (filter: {args.db}).")
        return 1

    items, skipped = collect(dbs)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    urls_path = out / "urls.txt"
    lines = [f"# {len(items)} listing URLs, generated {datetime.now():%Y-%m-%d %H:%M}"]
    lines += [f"{it['u']}\t{label_of(it)}" for it in items]
    urls_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sources": [{"id": d["id"], "label": d["label"], "active": d["active"],
                     "count": d["count"]} for d in dbs],
        "skipped": skipped,
        "items": items,
    }
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", blob)
    page_path = out / "links.html"
    page_path.write_text(html, encoding="utf-8")

    for d in dbs:
        flag = "  (active)" if d["active"] else ""
        print(f"  {d['label']:<32} {d['count']:>4} listings{flag}")
    print(f"{len(items)} unique listing URLs "
          f"(skipped: {skipped['no_url']} without URL, {skipped['not_a_listing']} search/home pages, "
          f"{skipped['duplicate']} duplicates)")
    print(f"list : {urls_path}")
    print(f"page : {page_path}")
    if args.show:
        webbrowser.open(page_path.resolve().as_uri())
    return 0


# ---------- Chrome: where to open, and which profile has the capture extension ----------

CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    str(Path.home() / "AppData/Local/Google/Chrome/Application/chrome.exe"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]
CAPTURE_EXTENSION_NAME = "Nest StreetEasy Capture"
CAPTURE_EXTENSION_DIR = REPO / "extension"


def chrome_user_data() -> Path | None:
    if os.environ.get("LOCALAPPDATA"):
        root = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    else:
        root = Path.home() / ".config" / "google-chrome"
    return root if root.exists() else None


def _same_dir(a: str, b: Path) -> bool:
    try:
        return bool(a) and Path(a).resolve() == b.resolve()
    except OSError:
        return False


def _capture_extension_id(profile_dir: Path) -> str | None:
    """The id of an enabled Nest capture extension in this Chrome profile, if any."""
    for name in ("Secure Preferences", "Preferences"):
        try:
            prefs = json.loads((profile_dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        settings = (prefs.get("extensions") or {}).get("settings") or {}
        for ext_id, s in settings.items():
            if not isinstance(s, dict) or s.get("disable_reasons"):
                continue
            manifest_name = (s.get("manifest") or {}).get("name", "")
            if manifest_name == CAPTURE_EXTENSION_NAME or _same_dir(s.get("path") or "", CAPTURE_EXTENSION_DIR):
                return ext_id
    return None


def _extension_endpoint(profile_dir: Path, ext_id: str) -> str | None:
    """The capture endpoint saved in the extension's Options (chrome.storage.sync), read from
    Chrome's settings store. None = never set, so the extension uses its built-in default."""
    store = profile_dir / "Sync Extension Settings" / ext_id
    found = None
    try:
        files = sorted((f for f in store.iterdir() if f.suffix in (".log", ".ldb")),
                       key=lambda f: f.stat().st_mtime)
    except OSError:
        return None
    for f in files:
        try:
            data = f.read_bytes()
        except OSError:
            continue
        for m in re.finditer(rb'captureEndpoint[^"]{0,8}"(https?://[^"\\]{1,200})"', data):
            found = m.group(1).decode("utf-8", "replace")
    return found


def chrome_profiles() -> list[dict]:
    """Chrome profiles with the Nest capture extension: [{dir, name, endpoint, local}]."""
    root = chrome_user_data()
    if root is None:
        return []
    try:
        state = json.loads((root / "Local State").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for key, info in ((state.get("profile") or {}).get("info_cache") or {}).items():
        ext_id = _capture_extension_id(root / key)
        if not ext_id:
            continue
        endpoint = _extension_endpoint(root / key, ext_id)
        host = urlsplit(endpoint).hostname if endpoint else None
        out.append({"dir": key, "name": (info or {}).get("name") or key, "endpoint": endpoint,
                    "local": host in ("127.0.0.1", "localhost")})
    return out


def resolve_profile(browser: str | None, profile: str | None) -> str | None:
    """'auto' picks the profile whose capture extension sends to a local Nest. Chrome otherwise
    opens the page in whichever profile was used last, which may have no extension at all."""
    if not browser or browser.lower() != "chrome":
        return None if profile == "auto" else profile
    if profile and profile != "auto":
        return profile
    found = chrome_profiles()
    pick = next((p for p in found if p["local"]), None) or (found[0] if len(found) == 1 else None)
    if pick:
        where = pick["endpoint"] or "the extension's default endpoint"
        print(f"Chrome profile: {pick['dir']} ({pick['name']}) -- its capture extension sends to {where}")
        return pick["dir"]
    if found:
        names = ", ".join(f"{p['dir']} ({p['name']})" for p in found)
        print(f"  ! Several Chrome profiles have the capture extension and none sends to a local Nest: "
              f"{names}. Pass --profile to choose.")
    else:
        print("  ! No Chrome profile with the Nest capture extension was found; pages open in Chrome's "
              "last-used profile. Pass --profile if captures don't arrive.")
    return None


def make_launcher(browser: str | None, profile: str | None = None):
    """`profile` is a Chrome profile directory ("Default", "Profile 5", ...)."""
    if not browser:
        return lambda url: webbrowser.open(url, new=2)
    if browser.lower() == "chrome":
        browser = next((p for p in CHROME_PATHS if Path(p).exists()), browser)
    if Path(browser).exists():
        flags = [f"--profile-directory={profile}"] if profile else []
        return lambda url: subprocess.Popen([browser, *flags, url])
    controller = webbrowser.get(browser)
    return lambda url: controller.open(url, new=2)


def cmd_profiles(args) -> int:
    print(json.dumps(chrome_profiles(), indent=1, ensure_ascii=False))
    return 0


# ---------- the controller page and its one viewer tab ----------

class Controller:
    """Hands commands to the controller page (long-poll) and collects what it reports back."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.seq = 0
        self.command: dict | None = None
        self.connected = False
        self.acked = 0
        self.clicks = 0             # presses of the page's "open the next batch" button
        self.viewer_lost = False    # the viewer tab went away (closed by hand, or detached)
        self.paused = False         # queue mode: the person pressed Pause
        self.page_closed = False
        self.stopped = False
        self.last_seen = time.monotonic()

    def send(self, op: str, **fields) -> int:
        with self.cond:
            self.seq += 1
            self.command = {"seq": self.seq, "op": op, **fields}
            self.cond.notify_all()
            return self.seq

    def poll(self, after: int, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        with self.cond:
            self.connected = True
            self.last_seen = time.monotonic()
            self.cond.notify_all()
            while not (self.command and self.command["seq"] > after):
                left = deadline - time.monotonic()
                if left <= 0:
                    return {"op": "noop"}
                self.cond.wait(left)
            return self.command

    def event(self, data: dict) -> None:
        with self.cond:
            self.last_seen = time.monotonic()
            kind, seq = data.get("type"), int(data.get("seq") or 0)
            if kind == "ack":
                self.acked = max(self.acked, seq)
            elif kind == "batch":
                self.clicks += 1
                self.viewer_lost = False    # the click reopened the viewer
                self.paused = False
            elif kind == "pause":
                self.paused = True
            elif kind == "closed":
                self.viewer_lost = True
            elif kind == "page-closed":
                self.page_closed = True
            elif kind == "stop":
                self.stopped = True
            self.cond.notify_all()

    @property
    def ended(self) -> bool:
        return self.page_closed or self.stopped

    def _gone(self) -> bool:
        return time.monotonic() - self.last_seen > PAGE_GONE

    def wait_connected(self, timeout: float) -> bool:
        with self.cond:
            return self.cond.wait_for(lambda: self.connected, timeout)

    def wait_ack(self, seq: int, timeout: float) -> str:
        """'ack', 'lost' (the viewer tab is gone), 'ended', 'gone' or 'timeout'."""
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                if self.acked >= seq:
                    return "ack"
                if self.ended:
                    return "ended"
                if self.viewer_lost:
                    return "lost"
                if self._gone():
                    return "gone"
                if time.monotonic() >= deadline:
                    return "timeout"
                self.cond.wait(1.0)

    def wait_click(self, used: int) -> str:
        """Wait, as long as it takes, for the next button press: 'click', 'ended' or 'gone'."""
        with self.cond:
            while True:
                if self.clicks > used:
                    return "click"
                if self.ended:
                    return "ended"
                if self._gone():
                    return "gone"
                self.cond.wait(5.0)

    def dwell(self, seconds: float) -> bool:
        """Sleep, waking early if the run ends or the viewer goes away. True = woken early."""
        with self.cond:
            return self.cond.wait_for(lambda: self.ended or self.viewer_lost, seconds)


def start_server(ctl: Controller, port: int, page: bytes) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            if parts.path == "/":
                self._send(200, page, "text/html; charset=utf-8")
            elif parts.path == "/poll":
                try:
                    after = int((parse_qs(parts.query).get("after") or ["0"])[0])
                except ValueError:
                    after = 0
                self._send(200, json.dumps(ctl.poll(after)).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self) -> None:
            if urlsplit(self.path).path != "/event":
                self._send(404, b"not found", "text/plain")
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                ctl.event(json.loads(self.rfile.read(length) or b"{}"))
            except ValueError:
                pass
            self._send(204, b"", "text/plain")

        def log_message(self, *args) -> None:
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def clamp_batch(n) -> int:
    return max(1, min(int(n), MAX_BATCH))


def clamp_dwell(seconds) -> float:
    return max(MIN_DWELL, float(seconds))


class ViewerSession:
    """The controller page in the browser plus its one viewer tab. In batch mode a press of the
    page's button allows the next `batch` pages, then the run waits again; in queue mode one press
    starts it and it carries on (Pause waits for the next press) up to QUEUE_CAP pages."""

    def __init__(self, browser: str | None, port: int, profile: str | None, batch: int,
                 on_wait=None, queue: bool = False) -> None:
        self.ctl = Controller()
        self.batch = clamp_batch(batch)
        self.queue = bool(queue)
        self.credits = 0
        self.used_clicks = 0
        self.allowed = 0            # pages let through so far (queue mode stops at QUEUE_CAP)
        self.capped = False
        self.on_wait = on_wait
        page = RUNNER.read_text(encoding="utf-8").replace(
            "/*__CONFIG__*/null", json.dumps({"batch": self.batch, "queue": self.queue, "cap": QUEUE_CAP}))
        self.server = start_server(self.ctl, port, page.encode("utf-8"))
        self.page_url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        make_launcher(browser, profile)(self.page_url)
        where = f" (Chrome profile '{profile}')" if profile else ""
        print(f"Controller page: {self.page_url}{where}", flush=True)

    def connect(self, timeout: float = 60.0) -> bool:
        if self.ctl.wait_connected(timeout):
            return True
        print("The browser never loaded the controller page. Open the address above by hand and rerun.")
        self.server.shutdown()
        return False

    def ask(self, label: str, message: str) -> bool:
        """Let the next page through: from the current batch (or the running queue); otherwise wait
        for the person to press the button. False when the run is over instead."""
        if self.ctl.paused:
            self.credits = 0
        if self.queue and self.allowed >= QUEUE_CAP:
            self.capped = True
            print(f"  ! Reached the {QUEUE_CAP}-page limit for one run; start it again to carry on.")
            return False
        if self.credits > 0:
            self.credits -= 1
            self.allowed += 1
            return True
        if self.queue:
            label = "Resume the queue" if self.used_clicks else "Start the queue"
        self.ctl.send("await", label=label, message=message)
        print(f"  ... waiting for your click in the Link Opener tab: \"{label}\"", flush=True)
        if self.on_wait:
            self.on_wait(label, message)
        outcome = self.ctl.wait_click(self.used_clicks)
        if outcome == "gone":
            print("  ! The controller page went away (tab closed or browser quit), so the run stopped.")
        if outcome != "click":
            return False
        self.used_clicks = self.ctl.clicks
        self.credits = (QUEUE_CAP - self.allowed if self.queue else self.batch) - 1
        self.allowed += 1
        return True

    def show(self, url: str, label: str, counter: str, pace: float | None = None) -> str:
        """Load one URL into the viewer tab: 'ack', 'lost' (the viewer is gone: the batch ends and
        the next click reopens it) or 'stop' (the run can't go on)."""
        seq = self.ctl.send("go", url=url, label=label, counter=counter, pace=pace)
        outcome = self.ctl.wait_ack(seq, ACK_WAIT)
        if outcome == "ack":
            return "ack"
        if outcome == "lost":
            self.credits = 0
            print("  The viewer tab was closed; click the button in the Link Opener tab to carry on.")
            return "lost"
        if outcome == "timeout":
            print(f"  ! The controller page did not confirm the link within {ACK_WAIT:g}s, so the run stopped.")
        elif outcome == "gone":
            print("  ! The controller page went away (tab closed or browser quit), so the run stopped.")
        return "stop"

    def dwell(self, seconds: float) -> bool:
        return self.ctl.dwell(seconds)

    @property
    def ended(self) -> bool:
        return self.ctl.ended

    def take_lost(self) -> bool:
        """True when the viewer went away; the batch then ends until the next click reopens it."""
        if self.ctl.viewer_lost:
            self.credits = 0
            return True
        return False

    def close(self, done: bool, message: str | None = None) -> None:
        if self.ctl.stopped:
            print("Stopped from the browser.")
        elif self.ctl.page_closed:
            print("The Link Opener tab was closed, so the run stopped.")
        seq = self.ctl.send("finish", message=message or ("Done. The viewer tab was closed." if done
                                                          else "Stopped. The viewer tab was closed."))
        self.ctl.wait_ack(seq, 5.0)
        self.server.shutdown()


# ---------- open: walk a list ----------

def parse_list(path: Path) -> list[tuple[str, str]]:
    entries = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        url, _, label = line.partition("\t") if "\t" in line else line.partition(" ")
        if url.startswith(("http://", "https://")):
            entries.append((url.strip(), label.strip()))
    return entries


def cmd_open(args) -> int:
    list_path = Path(args.list)
    if not list_path.exists():
        print(f"List not found: {list_path}  (run 'build' first, or pass a file)")
        return 1
    entries = parse_list(list_path)
    if not entries:
        print(f"No URLs in {list_path}")
        return 1

    progress_path = list_path.with_name(list_path.name + ".progress.json")
    i = 0
    if args.start:
        i = args.start - 1
    elif progress_path.exists():
        try:
            i = json.loads(progress_path.read_text(encoding="utf-8")).get("next", 0)
        except (ValueError, OSError):
            i = 0
    i = max(0, i) if i < len(entries) else 0
    total = len(entries)
    dwell = clamp_dwell(args.dwell)

    def save(n: int) -> None:
        progress_path.write_text(json.dumps({"next": n, "total": total}), encoding="utf-8")

    profile = resolve_profile(args.browser, args.profile)
    session = ViewerSession(args.browser, args.port, profile, args.batch, queue=args.queue)
    if not session.connect():
        return 1
    how = "a timed queue" if session.queue else f"{session.batch} links per click"
    print(f"From #{i + 1} of {total}: {how}, {dwell:g}s on each.", flush=True)
    try:
        while i < total:
            left = total - i
            if not session.ask(f"Open the next {min(session.batch, left)} links ({left} left)",
                               f"{i} of {total} opened."):
                break
            url, label = entries[i]
            print(f"[{i + 1}/{total}] {label or url}", flush=True)
            shown = session.show(url, label or url, f"#{i + 1} of {total}", pace=dwell)
            if shown == "lost":
                continue
            if shown == "stop":
                break
            i += 1
            save(i)
            if session.dwell(dwell) and session.ended:
                break
            session.take_lost()
    except KeyboardInterrupt:
        print()
    save(i)

    done = i >= total
    session.close(done)
    if done:
        print("\nReached the end of the list. The viewer tab is closed; the next run starts over at #1.")
    else:
        print(f"Viewer tab closed. Progress saved: the next run resumes at #{i + 1} ({progress_path.name}).")
    return 0


# ---------- harvest: search pages -> listing pages, confirmed against Nest's database ----------
#
# The pages are opened in the person's own browser; the Nest capture extension records each one
# into the active dataset (one listing_observations row per listing per capture). Reading those
# rows back is how a harvest knows a page was captured, when the search results run out, and
# which listings still need their own page opened. The database is read-only from here.

MISS_LIMIT = 3      # this many listing pages in a row with no capture -> stop and let the person look
CAPTURE_GRACE = 15  # extra seconds to wait for a capture after the dwell


def area_slug(name: str) -> str:
    """A neighborhood or borough name as StreetEasy spells it in a URL ("Hell's Kitchen" ->
    "hells-kitchen", "Long Island City" -> "long-island-city")."""
    s = name.strip().lower().replace("&", " and ").replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def build_search_url(area: str, min_rent=None, max_rent=None, max_beds=None) -> str:
    """A StreetEasy rentals search. Verified live (2026-10-12): `price:-2000|beds<=1` filters
    correctly; `price:1000-2000` is StreetEasy's own range form."""
    filters = []
    if min_rent or max_rent:
        lo = f"{int(min_rent)}" if min_rent else ""
        hi = f"{int(max_rent)}" if max_rent else ""
        filters.append(f"price:{lo}-{hi}")
    if max_beds is not None:
        filters.append(f"beds%3C={int(max_beds)}")
    url = f"https://streeteasy.com/for-rent/{area_slug(area)}"
    return url + ("/" + "%7C".join(filters) if filters else "")


def split_areas(values) -> list[str]:
    out = []
    for v in values or []:
        out += [a.strip() for a in str(v).split(",") if a.strip()]
    return out


def utc_stamp(offset: float = 0.0) -> str:
    """Same shape as Nest's own timestamps, so plain string comparison orders them."""
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def active_database(data_dir: Path) -> dict | None:
    return next((d for d in discover_databases(data_dir) if d["active"]), None)


def _ro(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def last_observation(db_path: Path) -> int:
    """The newest observation row id: a page's captures are the rows above the mark taken
    just before it was opened (exact, unlike a clock window)."""
    con = _ro(db_path)
    try:
        return con.execute("SELECT COALESCE(MAX(id), 0) FROM listing_observations").fetchone()[0]
    finally:
        con.close()


def observed_after(db_path: Path, mark: int, kind: str) -> list[dict]:
    """Listings a page of this kind recorded after `mark`, in the order they were recorded."""
    con = _ro(db_path)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT o.listing_id, MIN(o.id) AS first_obs, l.url, l.address, l.neighborhood, "
            "l.unit_type, l.bedrooms, l.rent FROM listing_observations o "
            "JOIN listings l ON l.id = o.listing_id "
            "WHERE o.page_kind = ? AND o.id > ? "
            "GROUP BY o.listing_id ORDER BY first_obs", (kind, mark)).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def stored_listings(db_path: Path) -> list[dict]:
    """Every listing already in the database that has its own StreetEasy page and was not
    rejected or moved to the Off market shelf (left the market, or replaced by a newer listing
    of the same apartment), oldest first (the candidates of a --listings-only run). A listing that
    left the market and comes back shows up in a search run, and Nest's next tidy sweep puts it back
    (or asks the maker); one shelved as listed again comes back only by the maker's hand."""
    con = _ro(db_path)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(listings)")}
        not_rejected = (" AND COALESCE(status, '') NOT IN ('rejected', 'off_market', 'replaced')"
                        if "status" in cols else "")
        rows = con.execute(
            "SELECT id AS listing_id, url, address, neighborhood, unit_type, bedrooms, rent FROM listings "
            "WHERE url LIKE 'http%'" + not_rejected + " ORDER BY id").fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows if is_listing_url(r["url"])]


def detail_captured_since(db_path: Path, listing_ids: list[int], since: str) -> set[int]:
    if not listing_ids:
        return set()
    con = _ro(db_path)
    try:
        marks = ",".join("?" * len(listing_ids))
        rows = con.execute(
            f"SELECT DISTINCT listing_id FROM listing_observations WHERE page_kind = 'detail' "
            f"AND captured_at >= ? AND listing_id IN ({marks})", (since, *listing_ids)).fetchall()
    finally:
        con.close()
    return {r[0] for r in rows}


def bedrooms_of(row: dict) -> float | None:
    if row.get("bedrooms") is not None:
        return float(row["bedrooms"])
    unit = (row.get("unit_type") or "").strip().lower()
    if unit == "studio":
        return 0.0
    return float(unit[0]) if unit[:1].isdigit() else None


def within(row: dict, min_rent=None, max_rent=None, max_beds=None) -> bool:
    """The local filter: a listing with a known rent inside the range and (when a bedroom cap is
    set) a known bedroom count at or under it."""
    rent = row.get("rent") or 0
    if rent <= 0 or (min_rent and rent < min_rent) or (max_rent and rent > max_rent):
        return False
    if max_beds is None:
        return True
    beds = bedrooms_of(row)
    return beds is not None and beds <= max_beds


def split_names(value) -> set:
    return {n.strip().lower() for n in str(value or "").split(",") if n.strip()}


def skip_by_neighborhood(rows: list, names) -> tuple:
    """(kept, skipped): rows whose neighborhood is one of `names` (any case) are left out."""
    names = split_names(names) if not isinstance(names, set) else names
    kept = [r for r in rows if (r.get("neighborhood") or "").strip().lower() not in names]
    return kept, len(rows) - len(kept)


def with_page(url: str, n: int) -> str:
    if n == 1:
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "page"] + [("page", str(n))]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def row_label(row: dict) -> str:
    return label_of({"a": (row.get("address") or "").strip(), "h": (row.get("neighborhood") or "").strip(),
                     "b": beds_text(row), "r": row.get("rent") or 0, "s": ""})


def wait_for_capture(session: ViewerSession, check, dwell: float):
    """Stay on the page at least `dwell` seconds, then up to CAPTURE_GRACE more until `check()`
    finds the capture. Stops waiting early when the run ends or the viewer goes away."""
    if session.dwell(dwell):
        return check()
    result, waited = check(), 0.0
    while not result and waited < CAPTURE_GRACE:
        if session.dwell(2.0):
            return check()
        waited += 2.0
        result = check()
    return result


class RunStatus:
    """A small JSON file the Nest Harvest page reads to show a run's progress (optional)."""

    def __init__(self, path: str | None) -> None:
        self.path = Path(path) if path else None
        self.data = {"phase": "starting", "started": utc_stamp(), "pid": os.getpid()}

    def update(self, **fields) -> None:
        self.data.update(fields, updated=utc_stamp())
        if not self.path:
            return
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def cmd_harvest(args) -> int:
    if args.listings_only and args.search_only:
        print("--listings-only and --search-only exclude each other.")
        return 2
    areas = split_areas(args.area)
    searches = [] if args.listings_only else (
        list(args.search) or [build_search_url(a, args.min_rent, args.max_rent, args.max_beds) for a in areas])
    if not searches and not args.listings_only:
        print("Say where to search: --area queens (or a neighborhood), or paste StreetEasy search URL(s); "
              "or --listings-only to open the listings already in the database.")
        return 2
    if args.db_path:
        db = {"label": Path(args.db_path).name, "path": Path(args.db_path)}
    else:
        db = active_database(Path(args.data_dir))
    if db is None or not db["path"].exists():
        print(f"No active Nest database under {args.data_dir}.")
        return 1
    dwell = clamp_dwell(args.dwell)
    limits = (args.min_rent, args.max_rent, args.max_beds)
    status = RunStatus(args.status_file)
    status.update(phase="starting", searches=searches, dataset=db["label"])
    print(f"Watching captures land in: {db['label']} ({db['path'].name})")

    profile = resolve_profile(args.browser, args.profile)
    session = ViewerSession(args.browser, args.port, profile, args.batch, queue=args.queue,
                            on_wait=lambda label, message: status.update(waiting=True, button=label,
                                                                         message=message))
    if not session.connect():
        status.update(phase="stopped", result="the controller page never loaded")
        return 1
    how = f"a timed queue (up to {QUEUE_CAP} pages)" if session.queue else f"{session.batch} pages per click"
    print(f"{_sentence(how)}, {dwell:g}s on each page, slower if captures fail.", flush=True)
    status.update(queue=session.queue, pace=dwell)

    found: dict[int, dict] = {}
    pages = opened = misses = search_misses = 0
    pace = dwell
    ok = True
    result = ""
    try:
        if args.listings_only:
            found = {r["listing_id"]: r for r in stored_listings(db["path"])}
            print(f"Listing pages only: {len(found)} listings already in {db['label']}.", flush=True)
            status.update(phase="listings", found=len(found))
        # 1) the search pages, until one adds nothing new (none with --listings-only)
        for base in searches:
            n = 1
            while n <= args.max_pages:
                if not session.ask(f"Open the next {session.batch} search pages",
                                   f"Search results: {len(found)} listings found so far."):
                    ok = False
                    break
                url = with_page(base, n)
                mark = last_observation(db["path"])
                status.update(phase="search", waiting=False, current=url)
                print(f"[search page {n}] {url}", flush=True)
                shown = session.show(url, f"Search results, page {n}", f"Search page {n}", pace=pace)
                if shown == "lost":
                    continue
                if shown == "stop":
                    ok = False
                    break
                rows = wait_for_capture(session, lambda: observed_after(db["path"], mark, "search"), pace)
                if session.ended:
                    ok = False
                    break
                if session.take_lost() and not rows:
                    continue                          # the same page again after the next click
                pages += 1
                if n > 1 and not rows:
                    # Past the end StreetEasy repeats the last page, so an EMPTY page means the
                    # capture failed (often a verification page): slow down and try it again.
                    search_misses += 1
                    pace = min(pace * 2, MAX_PACE)
                    status.update(pace=pace, misses=search_misses)
                    if search_misses >= MISS_LIMIT:
                        result = (f"{MISS_LIMIT} search pages in a row left no capture -- StreetEasy may be "
                                  "showing a verification page, or the extension stopped")
                        print(f"  ! {_sentence(result)}.")
                        ok = False
                        break
                    print(f"  ! Nothing captured from this search page; slowing down to {pace:g}s a page "
                          "and trying it again.", flush=True)
                    continue
                search_misses = 0
                new = [r for r in rows if r["listing_id"] not in found]
                found.update((r["listing_id"], r) for r in new)
                fit = sum(within(r, *limits) for r in rows)
                print(f"  {len(rows)} listings on the page ({fit} match), {len(new)} new, "
                      f"{len(found)} found so far", flush=True)
                status.update(search_pages=pages, found=len(found))
                if n == 1 and not rows:
                    result = ("nothing from search page 1 reached Nest's database -- check that the viewer "
                              "opened in the Chrome profile with the capture extension, that the extension "
                              "points at the running local Nest, and that StreetEasy isn't showing a "
                              "verification page")
                    print(f"  ! {_sentence(result)}.")
                    ok = False
                    break
                if n == 1 and fit < len(rows) / 2:
                    result = ("most listings on search page 1 are outside the price/bedroom limits, so the "
                              "search URL's filters don't seem to apply")
                    print(f"  ! {_sentence(result)}. Stopping before wasting page views.")
                    ok = False
                    break
                if not new:
                    print("  End of the results.")
                    break
                if n == args.max_pages:
                    print(f"  ! Still finding new listings at page {n}. StreetEasy may stop paging here; "
                          "split the search (for example by price band) to reach the rest.")
                n += 1
            if not ok:
                break

        matches = [r for r in found.values() if within(r, *limits)]
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f"# {len(matches)} listings from {pages} search pages, "
                       f"{datetime.now():%Y-%m-%d %H:%M}\n"
                       + "".join(f"{r['url']}\t{row_label(r)}\n" for r in matches), encoding="utf-8")
        recent = detail_captured_since(db["path"], [r["listing_id"] for r in matches],
                                       utc_stamp(-args.skip_days * 86400))
        todo, skipped = skip_by_neighborhood([r for r in matches if r["listing_id"] not in recent],
                                             args.skip_neighborhoods)
        if skipped:
            print(f"Leaving out {skipped} listings in: {args.skip_neighborhoods}.", flush=True)
        print(f"\n{len(found)} listings found, {len(matches)} within the limits; {len(recent)} already "
              f"captured in the last {args.skip_days:g} days, {len(todo)} listing pages to open. "
              f"List: {out}", flush=True)
        status.update(found=len(found), matches=len(matches), recent=len(recent), todo=len(todo),
                      list=str(out))

        # 2) each matching listing's own page, until done or captures stop arriving. A fresh click
        #    starts this stage, after the person has seen what the search found.
        if ok and todo and not args.search_only:
            if not session.queue:
                session.credits = 0
            k = 0
            while k < len(todo):
                left = len(todo) - k
                if not session.ask(f"Open the next {min(session.batch, left)} listing pages ({left} left)",
                                   f"Listing pages: {k} of {len(todo)} opened, {opened} captured."):
                    ok = False
                    break
                row = todo[k]
                label = row_label(row)
                mark = last_observation(db["path"])
                status.update(phase="listings", waiting=False, current=label, done=k)
                print(f"[{k + 1}/{len(todo)}] {label}", flush=True)
                shown = session.show(row["url"], label, f"Listing {k + 1} of {len(todo)}", pace=pace)
                if shown == "lost":
                    continue
                if shown == "stop":
                    ok = False
                    break
                got = wait_for_capture(session, lambda: observed_after(db["path"], mark, "detail"), pace)
                if session.ended:
                    ok = False
                    break
                if session.take_lost() and not got:
                    continue                          # the same listing again after the next click
                k += 1
                if got:
                    opened += 1
                    misses = 0
                else:
                    misses += 1
                    pace = min(pace * 2, MAX_PACE)
                    print(f"  ! No capture recorded for this page; slowing down to {pace:g}s a page.", flush=True)
                status.update(done=k, captured=opened, misses=misses, pace=pace)
                if misses >= MISS_LIMIT:
                    result = (f"{MISS_LIMIT} listing pages in a row left no capture -- StreetEasy may be "
                              "showing a verification page, or the extension stopped")
                    print(f"  ! {_sentence(result)}. Check Chrome, then rerun the same command: it skips "
                          "everything already captured.")
                    ok = False
                    break
    except KeyboardInterrupt:
        print()
        ok = False
    except Exception as exc:                      # never leave the viewer tab behind
        result = f"the run failed: {exc}"
        print(f"  ! {_sentence(result)}")
        ok = False

    if session.capped:
        result = result or f"reached the {QUEUE_CAP}-page limit for one run"
    if session.ctl.stopped:
        result = result or "stopped from the browser"
    elif session.ctl.page_closed:
        result = result or "the Link Opener tab was closed"
    session.close(ok)
    print(f"Search pages opened: {pages}. Listing pages captured this run: {opened}.")
    if not ok:
        print(f"Rerun the same command to continue; listings captured in the last {args.skip_days:g} "
              "days are skipped.")
    status.update(phase="done" if ok else "stopped", waiting=False, captured=opened, search_pages=pages,
                  result=result or ("finished" if ok else "stopped"))
    return 0


# ---------- replay: archived captures -> another Nest's /capture ----------
#
# A local Nest started with NEST_CAPTURE_ARCHIVE_DIR keeps every captured page whole. Replaying
# those pages through another Nest's own /capture (the hub) lets that Nest ingest them with its own
# code and ids -- no database file is copied or merged. This sends nothing to StreetEasy.

_ARCHIVE_URL = re.compile(r'^\{"url":\s*"((?:[^"\\]|\\.)*)"')


def _archived_url(f: Path) -> str:
    """The page URL of one archived capture, read from the file's first bytes (the archive writes
    "url" first), so indexing never loads the page bodies."""
    try:
        with f.open("r", encoding="utf-8") as fh:
            head = fh.read(4096)
    except OSError:
        return ""
    m = _ARCHIVE_URL.match(head)
    return json.loads(f'"{m.group(1)}"') if m else ""


def archived_pages(folder: Path) -> dict:
    """The newest archived capture file per page URL (query and trailing slash stripped)."""
    latest = {}
    for f in sorted(folder.glob("*.json")):          # names start with a UTC timestamp: oldest first
        u = _archived_url(f).split("?")[0].rstrip("/")
        if u:
            latest[u] = f
    return latest


def _load_capture(f: Path):
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if d.get("url") and d.get("html") else None


def _hub_shows_dataset(capture_url: str, label: str, token: str) -> bool:
    """Whether the receiving Nest's home page names this dataset (its nav chip) before anything is sent."""
    parts = urlsplit(capture_url)
    home = urlunsplit((parts.scheme, parts.netloc, "/", "", ""))
    req = urllib.request.Request(home, headers={"X-Nest-Token": token, "User-Agent": "nest-link-opener-replay"})
    with urllib.request.urlopen(req, timeout=60) as r:
        page = r.read().decode("utf-8", "replace")
    return html_escape(label, quote=False) in page or label in page


def cmd_replay(args) -> int:
    folder = Path(args.archive)
    if not folder.exists():
        print(f"No archive at {folder}.")
        return 1
    pages = archived_pages(folder)
    if args.from_list:
        wanted = [u.split("?")[0].rstrip("/") for u, _ in parse_list(Path(args.from_list))]
        chosen = [(u, pages[u]) for u in wanted if u in pages]
        missing = [u for u in wanted if u not in pages]
    else:
        chosen = [(u, d) for u, d in pages.items() if is_listing_url(u)]
        missing = []
    print(f"{len(chosen)} archived listing pages to send to {args.to}"
          + (f"; {len(missing)} listed pages have no archived copy" if missing else "") + ".", flush=True)
    if args.dry_run or not chosen:
        for u, _ in chosen[:10]:
            print("  ", u)
        return 0
    token = (os.environ.get(args.token_env) or "").strip()
    if not token:
        print(f"No token in the environment variable {args.token_env}.")
        return 1
    if args.expect_dataset:
        try:
            if not _hub_shows_dataset(args.to, args.expect_dataset, token):
                print(f"  ! The receiving Nest is not showing the dataset '{args.expect_dataset}'; nothing sent.")
                return 1
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            print(f"  ! Could not check the receiving Nest's dataset ({exc!r}); nothing sent.")
            return 1
    pace = max(0.6, args.pace)                         # a Nest takes 120 captures a minute per address
    sent = added = enriched = failed = 0
    for k, (u, f) in enumerate(chosen, 1):
        d = _load_capture(f)
        if d is None:
            failed += 1
            print(f"[{k}/{len(chosen)}] unreadable archive file {f.name}  {u}", flush=True)
            continue
        body = json.dumps({"url": d["url"], "title": d.get("title", ""), "kind": d.get("kind", "auto"),
                           "html": d["html"]}).encode("utf-8")
        req = urllib.request.Request(args.to, data=body, method="POST", headers={
            "Content-Type": "application/json", "X-Nest-Token": token, "User-Agent": "nest-link-opener-replay"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                j = json.loads(r.read() or b"{}")
            sent += 1
            added += int(j.get("added") or 0)
            enriched += int(j.get("enriched") or 0)
            if args.expect_dataset and j.get("database") and j.get("database") != args.expect_dataset:
                print(f"  ! It went into '{j.get('database')}', not '{args.expect_dataset}'; stopping.")
                failed += 1
                break
            print(f"[{k}/{len(chosen)}] ok, {j.get('added', 0)} added, {j.get('enriched', 0)} enriched  {u}",
                  flush=True)
        except urllib.error.HTTPError as exc:
            failed += 1
            print(f"[{k}/{len(chosen)}] HTTP {exc.code}  {u}", flush=True)
            if exc.code in (401, 403):
                print("  ! The receiving Nest refused the token; stopping.")
                break
            if exc.code == 429:
                time.sleep(30)
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
            failed += 1                                # also a dropped or reset connection
            print(f"[{k}/{len(chosen)}] failed ({exc!r})  {u}", flush=True)
        if failed >= 5 and sent == 0:
            print("  ! Nothing is getting through; stopping.")
            break
        time.sleep(pace)
    print(f"Sent {sent}, failed {failed}: the receiving Nest added {added} and enriched {enriched} listings.")
    return 0 if failed == 0 else 1


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="Open StreetEasy pages in your own Chrome, a click at a time.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="generate urls.txt + links.html from the listing databases")
    b.add_argument("--db", default="active", help="'active' (default), 'all', or a database id")
    b.add_argument("--data-dir", default=str(DEFAULT_DATA))
    b.add_argument("--out", default=str(DEFAULT_OUT))
    b.add_argument("--show", action="store_true", help="open links.html when done")
    b.set_defaults(func=cmd_build)

    def browser_args(p) -> None:
        p.add_argument("--browser", default="chrome",
                       help="'chrome' (default), a browser executable path, or a webbrowser name")
        p.add_argument("--profile", default="auto",
                       help="Chrome profile directory, e.g. 'Profile 5'; 'auto' (default) picks the one "
                            "whose capture extension sends to a local Nest")
        p.add_argument("--port", type=int, default=8975, help="local port for the controller page")
        p.add_argument("--batch", type=int, default=MAX_BATCH, help=f"pages per click (1-{MAX_BATCH})")
        p.add_argument("--queue", action="store_true",
                       help=f"one click starts a timed queue: a page every --dwell seconds, up to {QUEUE_CAP} "
                            "pages, slowing down when captures fail (DATA_COLLECTION_NORTH_STAR section 6)")
        p.add_argument("--dwell", type=float, default=DEFAULT_DWELL,
                       help=f"seconds on each page (at least {MIN_DWELL:g})")

    o = sub.add_parser("open", help="walk a URL list in one viewer tab, a batch of pages per click")
    o.add_argument("list", nargs="?", default=str(DEFAULT_OUT / "urls.txt"))
    o.add_argument("--start", type=int, help="1-based position to start at (default: resume)")
    browser_args(o)
    o.set_defaults(func=cmd_open)

    h = sub.add_parser("harvest", help="search pages, then every matching listing page, checked against Nest")
    h.add_argument("search", nargs="*", help="StreetEasy search URL(s), instead of --area")
    h.add_argument("--area", action="append",
                   help="borough or neighborhood, e.g. queens or 'long island city'; repeat or comma-separate")
    h.add_argument("--min-rent", type=float)
    h.add_argument("--max-rent", type=float)
    h.add_argument("--max-beds", type=float, help="0 = studio only, 1 = studio or 1 bedroom, ...")
    h.add_argument("--max-pages", type=int, default=63, help="search pages per search")
    h.add_argument("--skip-days", type=float, default=7, help="skip listings captured this recently")
    h.add_argument("--skip-neighborhoods", default="",
                   help="comma-separated neighborhoods whose listing pages are not opened (e.g. 'Bayonne, Fort Lee')")
    h.add_argument("--search-only", action="store_true", help="stop after the search pages")
    h.add_argument("--listings-only", action="store_true",
                   help="skip the search: open the listing pages of listings already in the database")
    h.add_argument("--out", default=str(DEFAULT_OUT / "harvest.txt"), help="where to write the matching list")
    h.add_argument("--data-dir", default=str(DEFAULT_DATA))
    h.add_argument("--db-path", help="watch this Nest database file instead of the registry's active one")
    h.add_argument("--status-file", help="keep a JSON progress file here (the Nest Harvest page reads it)")
    browser_args(h)
    h.set_defaults(func=cmd_harvest)

    pr = sub.add_parser("profiles", help="Chrome profiles that have the Nest capture extension (JSON)")
    pr.set_defaults(func=cmd_profiles)

    rp = sub.add_parser("replay", help="send archived captures to another Nest's /capture")
    rp.add_argument("archive", help="the NEST_CAPTURE_ARCHIVE_DIR folder of the Nest that captured them")
    rp.add_argument("--to", required=True, help="the receiving Nest's capture endpoint, e.g. https://…/capture")
    rp.add_argument("--from-list", help="only the pages on this URL list (e.g. a harvest's matching list)")
    rp.add_argument("--token-env", default="NEST_HUB_TOKEN", help="environment variable holding its access token")
    rp.add_argument("--expect-dataset", help="refuse unless the receiving Nest shows this dataset")
    rp.add_argument("--pace", type=float, default=1.0, help="seconds between pages (at least 0.6)")
    rp.add_argument("--dry-run", action="store_true", help="say what would be sent, send nothing")
    rp.set_defaults(func=cmd_replay)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
