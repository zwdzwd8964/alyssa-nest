"""G17 — several databases ("datasets"), ONE global active one.

The Human's decisions (2026-10-05): several databases live side by side and none is ever
deleted (I6); ONE global active database serves every page, score, capture and maker tool,
and a switch changes it for everyone; "archive" / "working" are labels only — every database
is readable and writable and the labels can be swapped at any time; Alyssa can switch too;
the navigation always names the active database; a new database starts with a copy of the
active one's preferences and settings.

Layout, all under ``DATA_DIR``::

    nest.db              the original database, registered as id 'main'
    databases/<id>.db    databases created later
    databases.json       the registry: {"version": 1, "active": <id>, "databases": [entry, ...]}
                         entry = {id, label, file (relative to DATA_DIR), created_at, note}

No registry file means exactly the pre-G17 behaviour: one database, ``DB_PATH``.
``NEST_DB_PATH`` (tests, demos) pins one database: the registry is ignored, switching is off.

``db.connect()`` asks ``db.active_path()`` on every call; inside a web request the path is
pinned once at the start (``db.pinned``), so a request never straddles a switch.

Hardening from the G17 adversarial review (2026-10-05):
- Listing / suggestion / photo ids never repeat across datasets: every database's id
  sequences are raised above the highest id of every registered database when it is
  created or becomes active, so a page left open from another dataset misses instead of
  acting on a different apartment (``align_sequences``).
- The registry cache is an immutable snapshot read without the lock; writers work on a deep
  copy, and a failed save changes nothing (memory included). A read error is never cached.
- Every multi-step action checks everything first, then acts; a database is opened for
  reading without ever creating a file, and a new one is built as ``.partial`` and only
  renamed into place once complete.
- Each database has its own never-copied identity (``dataset_uid``) and a hub-sync floor
  (``sync_not_before``), so a new dataset never pulls the hub's history by accident.

Round 2 (2026-10-05): ids are aligned with a 1,000-id headroom (and again just before a
switch is saved), so captures still in flight into the old dataset cannot reach the new one's
next ids; a switch (and an archive's switch + rename) is ONE registry save; a registry read
that collides with a save falls back to the last good copy, a BOM is accepted and a non-UTF-8
file is reported, never a crash; every switch records the outgoing dataset's highest ids so
writes that reach it later (an older Nest build, a second server) are reported.
English-only (I8).
"""
from __future__ import annotations

import copy
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .models import utcnow_iso

REGISTRY_NAME = "databases.json"
DIR_NAME = "databases"
MAIN_ID = "main"
MAIN_LABEL = "Main"
LABEL_MAX = 60
UNREADABLE_LABEL = "nest.db (dataset registry unreadable)"
# Settings that describe ONE database's own history or identity, never copied into a new
# database: the one-time migration markers, the vision corpus measurement, the database's
# identity, its hub-sync floor and the hub dataset its sync cursor was taken against.
PER_DATABASE_SETTINGS = frozenset({
    "g9_no_fee_backfilled", "g15_3_signals_derived", "g15_3_rescore_pending",
    "g16_unit_identity", "vision_corpus_report",
    # G18: its one-time pass marker / rescore flag, the dataset's own LLM switch, and the
    # automatic LLM readings' daily cap and today's count (S6).
    "g18_note_evidence", "g18_rescore_pending", "note_evidence_llm",
    "note_evidence_daily_cap", "note_evidence_auto_count",
    "dataset_uid", "sync_not_before", "sync_hub_dataset_uid", "sync_hub_dataset_label",
    "sync_hub_paused", "sync_cursors",
    # Tidy: this database's own sweep times (when it was last swept, which Harvest run it followed).
    "tidy_state",
})
# Tables whose ids appear in page URLs and forms (listings, notes to the maker, photos):
# their sequences are kept disjoint across datasets (``align_sequences``).
ALIGNED_TABLES = ("listings", "suggestions", "listing_media")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_REPLACE_TRIES = 6
_READ_TRIES = 5
# Ids of a dataset that becomes active start at least this far above every other dataset's
# highest id (rounded up to a multiple of it).
ID_GAP = 1000

_lock = threading.RLock()
# Switches and archives in progress. A vision job never starts during one: between an
# archive's create and its activation the lock is free, and a job started there would make
# the activation refuse, leaving the archive half done.
_changing = 0
# An immutable snapshot (key, data, problem): readers never take the lock.
_snapshot: tuple = (None, None, None)
# The last registry that parsed cleanly (path, data): used only when a READ fails for a moment.
_last_good: tuple = (None, None)


class DatasetError(Exception):
    """A dataset action that was refused, with a message a person can act on."""


# --------------------------------------------------------------------------- #
#  Paths and the registry                                                       #
# --------------------------------------------------------------------------- #
def data_dir() -> Path:
    # Read through ``db`` so the long-standing test seam (patching db.DATA_DIR / db.DB_PATH)
    # keeps working; by default these are config.DATA_DIR / config.DB_PATH.
    from . import db
    return Path(db.DATA_DIR)


def registry_path() -> Path:
    return data_dir() / REGISTRY_NAME


def env_pinned() -> bool:
    """True when ``NEST_DB_PATH`` pins one database (tests, demos): no switching."""
    return bool((os.environ.get("NEST_DB_PATH") or "").strip())


def default_path() -> Path:
    from . import db
    return Path(db.DB_PATH)


def _relative(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(data_dir().resolve()).as_posix()
    except ValueError:
        return Path(path).name


def _resolve_file(rel: str) -> Path:
    return (data_dir() / rel).resolve()


def _valid_file(rel) -> bool:
    """A registry ``file`` must stay inside DATA_DIR: relative, no '..', a .db file."""
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "\\")) or ":" in rel:
        return False
    parts = Path(rel).parts
    return ".." not in parts and rel.endswith(".db")


def _problem_of(data) -> Optional[str]:
    if not isinstance(data, dict) or not isinstance(data.get("databases"), list):
        return "the registry has no database list"
    ids = []
    for e in data["databases"]:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not isinstance(e.get("label"), str):
            return "a registry entry has no id or label"
        if not _valid_file(e.get("file")):
            return f"the registry entry '{e.get('id')}' names a file outside the data folder"
        ids.append(e["id"])
    if len(set(ids)) != len(ids):
        return "two registry entries share an id"
    if data.get("active") not in ids:
        return "the registry's active database is not in its list"
    return None


def _load():
    """``(data, problem)``: the registry (None when there is none) and, when it cannot be
    used, a problem message. Parse / validation results are cached by the file's
    modification time and size; a read ERROR (another program holding the file for a
    moment) is reported for this call only and never remembered. Callers must not change
    the returned dict (writers use ``_writable``)."""
    global _snapshot, _last_good
    p = registry_path()

    def last_good(problem):
        # A read that fails for a moment (Windows: another program, or our own save mid-
        # replace) keeps the last registry that parsed cleanly instead of falling back to
        # nest.db; with none, the problem is reported for this call only (never cached).
        if _last_good[0] == str(p):
            return _last_good[1], None
        return None, problem

    try:
        st = p.stat()
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        return last_good(f"the registry could not be read ({exc.__class__.__name__})")
    key = (str(p), st.st_mtime_ns, st.st_size)
    snap = _snapshot
    if snap[0] == key:
        return snap[1], snap[2]
    raw, err = None, None
    for attempt in range(_READ_TRIES):
        try:
            raw = p.read_bytes()
            break
        except OSError as exc:
            err = exc
            time.sleep(0.002)
    if raw is None:
        return last_good(f"the registry could not be read ({err.__class__.__name__})")
    try:
        text = raw.decode("utf-8-sig")                 # a BOM (PowerShell's UTF-8) is fine
    except UnicodeDecodeError:
        data, problem = None, "the registry is not UTF-8 text (saved as UTF-16 or ANSI?)"
    else:
        try:
            data = json.loads(text)
            problem = _problem_of(data)
        except ValueError as exc:
            data, problem = None, f"the registry is not valid JSON ({getattr(exc, 'msg', exc)})"
    if problem:
        data = None
    else:
        _last_good = (str(p), data)
    _snapshot = (key, data, problem)
    return data, problem


def _writable(data):
    return copy.deepcopy(data)


def _save(data) -> None:
    """Write the registry atomically: a temporary file in the same folder, then replace.
    ``os.replace`` is retried briefly (another program may hold the file for a moment on
    Windows); a save that still fails raises DatasetError, removes the temporary file and
    leaves the registry — and this process's view of it — exactly as it was."""
    global _snapshot
    problem = _problem_of(data)
    if problem:
        raise DatasetError(f"refused to write an invalid registry: {problem}")
    p = registry_path()
    tmp = p.with_name(p.name + ".tmp")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for attempt in range(_REPLACE_TRIES):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:
                if attempt == _REPLACE_TRIES - 1:
                    raise
                time.sleep(0.05)
        try:                                             # a last good copy, for a hand repair
            p.with_name(p.name + ".bak").write_bytes(p.read_bytes())
        except OSError:
            pass
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise DatasetError(f"the dataset registry could not be saved ({exc.__class__.__name__}); "
                           "this change was not saved — try again") from None
    finally:
        _snapshot = (None, None, None)


def _entry(data, db_id):
    return next((e for e in (data or {}).get("databases", []) if e["id"] == db_id), None)


# --------------------------------------------------------------------------- #
#  Opening a database without ever creating one                                #
# --------------------------------------------------------------------------- #
def open_readonly(path) -> sqlite3.Connection:
    """A read-only connection to an EXISTING database file (plain path + query_only, so a
    UNC / network data folder works too). Raises DatasetError for a missing file."""
    p = Path(path)
    if not p.is_file():
        raise DatasetError(f"{p.name} is missing")
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def open_existing(path) -> sqlite3.Connection:
    """A writable connection to an EXISTING database file; never creates one."""
    from . import db
    p = Path(path)
    if not p.is_file():
        raise DatasetError(f"{p.name} is missing")
    return db.connect(p)


def is_nest_database(path) -> bool:
    try:
        conn = open_readonly(path)
    except DatasetError:
        return False
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'listings'"
                            ).fetchone() is not None
    except sqlite3.Error:
        return False
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
#  Which database is active                                                     #
# --------------------------------------------------------------------------- #
def active_path() -> Path:
    """The file every un-pinned connection opens: ``NEST_DB_PATH`` when set; else the
    registry's active database; else (no registry, an unreadable one, or a missing active
    file) ``DB_PATH`` — the pre-G17 database, with the problem shown on every page."""
    if env_pinned():
        return default_path()
    data, _ = _load()
    if data is None:
        return default_path()
    path = _resolve_file(_entry(data, data["active"])["file"])
    return path if path.exists() else default_path()


def problem_state() -> dict:
    """``{kind, text}`` — kind 'registry' (unreadable: every action is refused) or 'missing'
    (the active file is gone: switching to another dataset still works) — or {} when fine."""
    if env_pinned():
        return {}
    data, prob = _load()
    if prob:
        return {"kind": "registry", "text": prob + "; Nest is using nest.db until it is fixed"}
    if data is None:
        stray = _unregistered_files()
        if stray:
            return {"kind": "registry",
                    "text": (f"{REGISTRY_NAME} is missing while {len(stray)} dataset file(s) sit in "
                             f"data/{DIR_NAME} ({', '.join(stray[:3])}); Nest is using nest.db — "
                             f"{_restore_hint()}")}
    if data is not None:
        e = _entry(data, data["active"])
        if not _resolve_file(e["file"]).exists():
            return {"kind": "missing",
                    "text": f"the active dataset's file '{e['file']}' is missing; Nest is using nest.db"}
    return {}


def _restore_hint() -> str:
    bak = data_dir() / (REGISTRY_NAME + ".bak")
    if bak.exists():
        return f"fix {REGISTRY_NAME} by hand or restore it from {bak.name} (its last good copy)"
    return f"fix or restore {REGISTRY_NAME} by hand"


def _unregistered_files() -> list:
    d = data_dir() / DIR_NAME
    return sorted(p.name for p in d.glob("*.db")) if d.is_dir() else []


def problem() -> Optional[str]:
    """Why the registry is not being followed (shown as a banner), or None."""
    return problem_state().get("text")


def entry_for_path(path) -> Optional[dict]:
    """The registry entry whose file is ``path`` (None when unregistered)."""
    data, _ = _load()
    target = Path(path).resolve()
    for e in (data or {}).get("databases", []):
        if _resolve_file(e["file"]) == target:
            return e
    return None


def label_for_id(db_id) -> Optional[str]:
    """The current label of a registered dataset id (None when unknown)."""
    data, _ = _load()
    e = _entry(data, db_id) if data else None
    if e:
        return e["label"]
    return MAIN_LABEL if db_id == MAIN_ID and data is None else None


def label_for_path(path) -> str:
    e = entry_for_path(path)
    if e:
        return e["label"]
    if Path(path).resolve() == default_path().resolve():
        return UNREADABLE_LABEL if problem_state().get("kind") == "registry" else MAIN_LABEL
    return Path(path).name


def current_label() -> str:
    """The label of the database THIS request / thread uses."""
    from . import db
    return label_for_path(db.active_path())


def current_id() -> str:
    """The registry id of the database this request / thread uses ('main' when unregistered)."""
    from . import db
    e = entry_for_path(db.active_path())
    return e["id"] if e else MAIN_ID


def nav_state() -> dict:
    """What the navigation chip shows on every page (R6)."""
    from . import db
    path = db.active_path()
    return {"label": label_for_path(path), "id": current_id(), "pinned": env_pinned(),
            "problem": problem()}


def registered_paths() -> list:
    """Every database file this Nest knows (just the active one without a registry)."""
    data, _ = _load()
    if data is None or env_pinned():
        from . import db
        return [db.active_path()]
    return [_resolve_file(e["file"]) for e in data["databases"]]


def sum_over_datasets(sql, params=()) -> float:
    """Sum one scalar query over every known database, read-only; an unreadable database
    counts 0 (used where a bound must hold across datasets, e.g. the Google call cap)."""
    total = 0.0
    for p in registered_paths():
        try:
            conn = open_readonly(p)
        except DatasetError:
            continue
        try:
            row = conn.execute(sql, params).fetchone()
            total += float((row[0] if row else 0) or 0)
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    return total


# --------------------------------------------------------------------------- #
#  Reading a database without changing it                                       #
# --------------------------------------------------------------------------- #
def stats(path) -> dict:
    """Listing counts, last capture and size of one database, read-only."""
    p = Path(path)
    out = {"exists": p.is_file(), "size_mb": None, "listings": None, "active_listings": None,
           "last_seen": None, "first_seen": None, "spend": None, "unreadable": False}
    if not out["exists"]:
        return out
    out["size_mb"] = round(p.stat().st_size / 1_048_576, 1)
    try:
        conn = open_readonly(p)
        try:
            out["listings"] = conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
            out["active_listings"] = conn.execute(       # rejected and shelved (Tidy) are not on the list
                "SELECT COUNT(*) FROM listings WHERE status NOT IN ('rejected', 'off_market', 'replaced')"
            ).fetchone()[0]
            cols = {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
            seen = "COALESCE(last_seen_at, created_at)" if "last_seen_at" in cols else "created_at"
            first = "COALESCE(first_seen_at, created_at)" if "first_seen_at" in cols else "created_at"
            out["last_seen"] = conn.execute(f"SELECT MAX({seen}) FROM listings").fetchone()[0]
            out["first_seen"] = conn.execute(f"SELECT MIN({first}) FROM listings").fetchone()[0]
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'api_usage'").fetchone():
                row = conn.execute("SELECT COALESCE(SUM(estimated_cost), 0), COUNT(*) FROM api_usage").fetchone()
                out["spend"] = {"cost": float(row[0] or 0), "calls": int(row[1] or 0)}
        finally:
            conn.close()
    except (sqlite3.Error, DatasetError):
        out["unreadable"] = True
    return out


def listing() -> dict:
    """Everything the Datasets page shows: the registry's databases (or the single
    unregistered one) with their stats, which one the registry names active, which one is
    serving as a fallback, and why switching is off."""
    from . import db
    serving = db.active_path().resolve()
    data, _ = _load()
    rows = []
    if data is None:
        rows.append({"id": MAIN_ID, "label": label_for_path(default_path()),
                     "file": _relative(default_path()), "created_at": None, "note": "",
                     "path": default_path()})
    else:
        for e in data["databases"]:
            rows.append({**e, "path": _resolve_file(e["file"])})
    labels = {r["id"]: r["label"] for r in rows}
    warnings = []
    for r in rows:
        r["active"] = (r["id"] == data["active"]) if data is not None else True
        r["serving"] = Path(r["path"]).resolve() == serving
        r.update(stats(r["path"]))
        if r.get("source_id") in labels:                 # the source's CURRENT name
            r["note"] = (f"preferences and settings copied from '{labels[r['source_id']]}'"
                         + (f"; created by {r['created_by']}" if r.get("created_by") else ""))
        grew = _grew_since_left(r) if not r["active"] else 0
        if grew:
            r["grew"] = grew
            warnings.append(f"{grew} listing(s) were added to '{r['label']}' after it stopped being "
                            "active (captures still being saved during the switch are not counted) — an "
                            "older Nest build or a second server may be writing to it")
    state = problem_state()
    return {"databases": rows, "registered": data is not None, "pinned": env_pinned(),
            "problem": state.get("text"), "problem_kind": state.get("kind"), "warnings": warnings}


def _own_max_ids(path) -> dict:
    try:
        conn = open_readonly(path)
    except DatasetError:
        return {}
    try:
        out = {}
        for t in ALIGNED_TABLES:
            try:
                out[t] = int(conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {t}").fetchone()[0] or 0)
            except sqlite3.Error:
                pass
        return out
    finally:
        conn.close()


GROW_GRACE_S = 120


def _grew_since_left(entry) -> int:
    """Listings added to an INACTIVE dataset after it stopped being active (0 when none, or
    when it has no recorded high-water mark). A capture that was still being saved during the
    switch (created within GROW_GRACE_S of it) is expected and not counted; anything else is —
    including a row whose time is unreadable or far older (e.g. a hub sync by an older build)."""
    mark = (entry.get("max_ids") or {}).get("listings")
    left = _parse_time(entry.get("left_at"))
    if mark is None or not entry.get("exists"):
        return 0
    try:
        conn = open_readonly(entry["path"])
    except DatasetError:
        return 0
    try:
        rows = conn.execute("SELECT created_at FROM listings WHERE id > ?", (int(mark),)).fetchall()
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
    if left is None:
        return len(rows)
    def in_flight(value):
        t = _parse_time(value)
        return t is not None and abs(t - left) <= GROW_GRACE_S
    return sum(1 for r in rows if not in_flight(r[0]))


def _parse_time(value) -> Optional[float]:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


# --------------------------------------------------------------------------- #
#  Labels                                                                       #
# --------------------------------------------------------------------------- #
def clean_label(label) -> str:
    """A safe, visibly distinct name: NFKC-normalized, control and invisible format
    characters (zero-width, bidi) removed, whitespace collapsed, 1..60 characters."""
    s = unicodedata.normalize("NFKC", str(label or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf"))
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        raise DatasetError("a database needs a name")
    if len(s) > LABEL_MAX:
        raise DatasetError(f"a database name is at most {LABEL_MAX} characters")
    return s


def _same_label(a, b) -> bool:
    return a.casefold() == b.casefold()


def _slug(label, taken) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "dataset"
    slug, n = base, 2

    def used(s):
        d = data_dir() / DIR_NAME
        return (s in taken or s == MAIN_ID or (d / f"{s}.db").exists()
                or (d / f"{s}.db.partial").exists())

    while used(slug):
        slug, n = f"{base}-{n}", n + 1
    return slug


def _month(iso) -> Optional[tuple]:
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.year, t.month


def default_labels(path=None) -> dict:
    """Suggested names: 'Archive · Jul–Oct 2026' from the database's own capture dates, and
    'Working · from Oct 2026' for the new one (this month, UTC) — suffixed when taken."""
    from . import db
    st = stats(path or db.active_path())
    a, b = _month(st.get("first_seen")), _month(st.get("last_seen"))
    now = datetime.now(timezone.utc)
    if a and b:
        if a == b:
            span = f"{_MONTHS[a[1] - 1]} {a[0]}"
        elif a[0] == b[0]:
            span = f"{_MONTHS[a[1] - 1]}–{_MONTHS[b[1] - 1]} {b[0]}"
        else:
            span = f"{_MONTHS[a[1] - 1]} {a[0]}–{_MONTHS[b[1] - 1]} {b[0]}"
        archive = f"Archive · {span}"
    else:
        archive = f"Archive · until {_MONTHS[now.month - 1]} {now.year}"
    new = f"Working · from {_MONTHS[now.month - 1]} {now.year}"
    data, _ = _load()
    taken = [e["label"] for e in (data or {}).get("databases", [])]
    base, n = new, 2
    while any(_same_label(new, t) for t in taken):
        new, n = f"{base} ({n})", n + 1
    return {"archive": archive, "new": new}


# --------------------------------------------------------------------------- #
#  Changing the registry                                                        #
# --------------------------------------------------------------------------- #
def _refuse_if_pinned():
    if env_pinned():
        raise DatasetError("this Nest runs on one fixed database (NEST_DB_PATH), so datasets cannot change")


def ensure_registry() -> dict:
    """A writable COPY of the registry, creating the file on the first dataset action by
    registering today's database as 'main'. An unreadable registry is never overwritten."""
    with _lock:
        _refuse_if_pinned()
        data, prob = _load()
        if prob:
            raise DatasetError(f"{prob} — {_restore_hint()}; Nest will not overwrite it")
        if data is None and _unregistered_files():
            raise DatasetError(f"{REGISTRY_NAME} is missing but dataset files exist in data/{DIR_NAME} — "
                               f"{_restore_hint()}; Nest will not start a new one over them")
        if data is None:
            _save({"version": 1, "active": MAIN_ID, "databases": [{
                "id": MAIN_ID, "label": MAIN_LABEL, "file": _relative(default_path()),
                "created_at": _first_date(default_path()), "registered_at": utcnow_iso(),
                "note": "the original database"}]})
            data, prob = _load()
            if data is None:
                raise DatasetError(f"the new registry could not be read back ({prob})")
        return _writable(data)


def _first_date(path) -> Optional[str]:
    """When a database's history begins: its first listing, else its first logged decision."""
    try:
        conn = open_readonly(path)
    except DatasetError:
        return None
    try:
        for sql in ("SELECT MIN(COALESCE(first_seen_at, created_at)) FROM listings",
                    "SELECT MIN(created_at) FROM listings", "SELECT MIN(created_at) FROM decision_log"):
            try:
                v = conn.execute(sql).fetchone()[0]
            except sqlite3.Error:
                continue
            if v:
                return v
        return None
    finally:
        conn.close()


def _log(path, summary, payload=None) -> None:
    """One append-only decision_log entry in the EXISTING database at ``path`` (I6)."""
    conn = open_existing(path)
    try:
        conn.execute("INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                     "VALUES (?,?,?,?,?)", ("dataset", summary[:500], None,
                                            json.dumps(payload or {}), utcnow_iso()))
        conn.commit()
    finally:
        conn.close()


def _get_setting(conn, key):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return row[0]


def _set_setting(conn, key, value) -> None:
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, json.dumps(value)))


def read_config(src) -> dict:
    """The preferences and copyable settings of database ``src`` (read-only)."""
    conn = open_readonly(src)
    try:
        prefs = [dict(r) for r in conn.execute("SELECT * FROM preferences ORDER BY id")]
        settings = [(r["key"], r["value"]) for r in conn.execute("SELECT key, value FROM settings")
                    if r["key"] not in PER_DATABASE_SETTINGS]
    finally:
        conn.close()
    return {"preferences": prefs, "settings": settings}


def write_config(dst_conn, config) -> dict:
    cols = [r["name"] for r in dst_conn.execute("PRAGMA table_info(preferences)")]
    for p in config["preferences"]:
        use = [c for c in cols if c in p]
        dst_conn.execute(f"INSERT OR REPLACE INTO preferences ({', '.join(use)}) VALUES "
                         f"({', '.join('?' for _ in use)})", [p[c] for c in use])
    dst_conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", config["settings"])
    return {"preferences": len(config["preferences"]), "settings": len(config["settings"])}


def copy_config(src, dst) -> dict:
    """Copy preferences and settings from database ``src`` into the existing ``dst`` (R7),
    except the settings that record ``src``'s own history (PER_DATABASE_SETTINGS)."""
    cfg = read_config(src)
    conn = open_existing(dst)
    try:
        out = write_config(conn, cfg)
        conn.commit()
    finally:
        conn.close()
    return out


def _max_ids(exclude=None) -> dict:
    """The highest id (or reserved sequence) of each ALIGNED_TABLES table across every
    known database. Each activation therefore moves a dataset's sequence about ID_GAP above
    all the others: ids climb by roughly 1,000 per switch, which is fine."""
    out = {t: 0 for t in ALIGNED_TABLES}
    seen = set()
    for p in registered_paths() + [default_path()]:
        rp = Path(p).resolve()
        if rp in seen or (exclude is not None and rp == Path(exclude).resolve()):
            continue
        seen.add(rp)
        try:
            conn = open_readonly(p)
        except DatasetError:
            continue
        try:
            for t in ALIGNED_TABLES:
                try:
                    row = conn.execute(f"SELECT MAX(id) FROM {t}").fetchone()
                    out[t] = max(out[t], int(row[0] or 0))
                    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (t,)).fetchone()
                    out[t] = max(out[t], int(seq[0]) if seq else 0)   # its reserved block too
                except sqlite3.Error:
                    pass
        finally:
            conn.close()
    return out


def align_sequences(conn, path) -> dict:
    """Raise this database's id sequences above every other known database's highest id
    (never lowers one), so ids stay unique across datasets and a page from another dataset
    can never act on a different listing here. Returns the sequences set."""
    tops = _max_ids(exclude=path)
    changed = {}
    for t in ALIGNED_TABLES:
        own = conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {t}").fetchone()[0]
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (t,)).fetchone()
        current = max(int(own or 0), int(seq[0]) if seq else 0)
        # Headroom: rows still being written into another dataset (a capture in flight
        # across a switch) stay below this dataset's next ids — also when the other datasets
        # have no such rows yet (they would start at 1).
        need = tops[t] + ID_GAP
        if current >= need:
            continue                                   # already well above every other dataset
        target = -(-need // ID_GAP) * ID_GAP
        if target > current:
            if seq:
                conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (target, t))
            else:
                conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (t, target))
            changed[t] = target
    return changed


def ensure_identity(conn) -> str:
    """This database's own, never-copied identity (used by the hub-sync feed)."""
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('dataset_uid', ?)",
                 (json.dumps(uuid.uuid4().hex),))                 # first writer wins
    return _get_setting(conn, "dataset_uid")


def _refuse_if_changed(data, expect_active, doing):
    if expect_active and data["active"] != expect_active:
        now = (_entry(data, data["active"]) or {}).get("label", data["active"])
        raise DatasetError(f"the active dataset changed to '{now}' since this page was loaded; "
                           f"nothing was {doing} — reload the page")


def create_database(label, actor="the maker", make_active=False, source=None, expect_active=None) -> dict:
    """A new, empty database with the active database's preferences and settings (R7),
    registered under a fresh id in ``databases/``; optionally made active. Everything is
    checked before anything is written; the file is built as ``<id>.db.partial`` and renamed
    into place only when complete, so a failure leaves nothing registered or half-made.
    Returns the new registry entry."""
    from . import db
    from .vision import jobs

    with _lock:
        _refuse_if_pinned()
        label = clean_label(label)
        data = ensure_registry()
        _refuse_if_changed(data, expect_active, "created")
        if any(_same_label(e["label"], label) for e in data["databases"]):
            raise DatasetError(f"a database named '{label}' already exists")
        if make_active and jobs.running():
            raise DatasetError("a background vision job is running — create the dataset after it stops")
        src = Path(source) if source else db.active_path()
        cfg = read_config(src)                                  # read before writing anything
        src_label = label_for_path(src)
        new_id = _slug(label, {e["id"] for e in data["databases"]})
        final = data_dir() / DIR_NAME / f"{new_id}.db"
        partial = final.with_name(final.name + ".partial")
        final.parent.mkdir(parents=True, exist_ok=True)
        created_at = utcnow_iso()
        try:
            db.init_db(partial)
            conn = db.connect(partial)
            try:
                copied = write_config(conn, cfg)
                ensure_identity(conn)
                _set_setting(conn, "sync_not_before", created_at)
                align_sequences(conn, partial)
                conn.execute("INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                             "VALUES (?,?,?,?,?)", ("dataset", (
                                 f"Dataset '{label}' created by {actor}; {copied['preferences']} preferences and "
                                 f"{copied['settings']} settings copied from '{src_label}'. No listings; the hub "
                                 f"sync only pulls listings first captured after {created_at}.")[:500], None,
                                 json.dumps({"action": "create", "id": new_id, "copied": copied,
                                             "source": src_label}), created_at))
                conn.commit()
            finally:
                conn.close()
            os.replace(partial, final)
        except BaseException:
            try:
                partial.unlink()
            except OSError:
                pass
            raise
        src_entry = entry_for_path(src)
        entry = {"id": new_id, "label": label, "file": _relative(final), "created_at": created_at,
                 "note": f"created by {actor}; preferences and settings copied from '{src_label}'",
                 "source_id": src_entry["id"] if src_entry else MAIN_ID, "created_by": actor}
        try:
            data = ensure_registry()
            data["databases"].append(entry)
            _save(data)
        except (DatasetError, OSError) as exc:
            try:
                final.unlink()                           # never registered: leave nothing behind
            except OSError:
                pass
            raise DatasetError(f"'{label}' was not created: {exc}") from None
        try:
            _log(src, f"Dataset '{label}' was created by {actor} from this database's preferences and settings.",
                 {"action": "created-from-here", "id": new_id})
        except (DatasetError, sqlite3.Error):
            pass
    if make_active:
        try:
            switch_database(new_id, actor=actor)
        except DatasetError as exc:
            raise DatasetError(f"created '{label}' but did not switch to it: {exc} — use 'Use this one' "
                               "when ready") from None
    return entry


def rename_database(db_id, label, actor="the maker") -> dict:
    """Change a database's label (R4: 'archive' and 'working' are labels only)."""
    with _lock:
        label = clean_label(label)
        data = ensure_registry()
        e = _entry(data, db_id)
        if e is None:
            raise DatasetError("no such database")
        if any(_same_label(o["label"], label) and o["id"] != db_id for o in data["databases"]):
            raise DatasetError(f"a database named '{label}' already exists")
        old = e["label"]
        if old == label:
            return e
        e["label"] = label
        _save(data)
        path = _resolve_file(e["file"])
        if path.exists():
            try:
                _log(path, f"Dataset renamed by {actor}: '{old}' -> '{label}'.",
                     {"action": "rename", "id": db_id, "from": old, "to": label})
            except (DatasetError, sqlite3.Error):
                pass
        return e


def prepare(path) -> dict:
    """Bring a database up to date before it becomes active: the schema plus the
    marker-gated G15.3, G16 and G18 passes, each with its own safety backup, run exactly as
    on the live database at start-up; missing default settings are seeded; its identity is
    set and its id sequences are raised above every other dataset's. Never raises for a
    migration (they log and retry next time); raises DatasetError for a file that is not a
    readable Nest database."""
    from . import db, services
    from .repository import Repository
    from .seed import ensure_seeded

    if not is_nest_database(path):
        raise DatasetError(f"{Path(path).name} is not a readable Nest database")
    with db.pinned(path):
        repo = Repository()
        ensure_seeded(repo)
        g153 = services.run_g15_3_startup(repo)
        g16 = services.run_g16_startup(repo)
        g18 = services.run_g18_startup(repo)          # rules + map estimate, $0; never an LLM call
        conn = db.connect(path)
        try:
            ensure_identity(conn)
            aligned = align_sequences(conn, path)
            conn.commit()
        finally:
            conn.close()
    return {"g15_3": g153, "g16": g16, "g18": g18, "aligned": aligned}


@contextmanager
def _changing_datasets():
    global _changing
    with _lock:
        _changing += 1
    try:
        yield
    finally:
        with _lock:
            _changing -= 1


def changing() -> bool:
    """True while a switch or an archive is in progress (read under ``_lock``)."""
    return _changing > 0


def _activate(db_id, actor, rename=None, expect_active=None) -> dict:
    with _changing_datasets():
        return _activate_now(db_id, actor, rename, expect_active)


def _activate_now(db_id, actor, rename=None, expect_active=None) -> dict:
    """Make ``db_id`` active for everyone, optionally renaming another dataset in the SAME
    registry save (``rename=(id, label)``, used by the archive). Checked under the lock, the
    target is prepared outside it (other requests never wait on its migrations), then
    everything is re-checked, the target's ids are aligned once more (captures that landed in
    the meantime are counted), the outgoing dataset's highest ids are recorded, and the
    registry is saved ONCE. Logged in both databases."""
    from .vision import jobs

    def check():
        _refuse_if_pinned()
        data = ensure_registry()
        _refuse_if_changed(data, expect_active, "switched")
        target = _entry(data, db_id)
        if target is None:
            raise DatasetError("no such database")
        path = _resolve_file(target["file"])
        if not path.is_file():
            raise DatasetError(f"the file of '{target['label']}' is missing; it cannot be switched to")
        if jobs.running():
            raise DatasetError(f"a background vision job is running on '{jobs.dataset_label() or 'a dataset'}' "
                               "— stop it or let it finish, then switch")
        if rename and any(_same_label(e["label"], rename[1]) and e["id"] != rename[0]
                          for e in data["databases"]):
            raise DatasetError(f"a database named '{rename[1]}' already exists")
        return data, target, path

    with _lock:
        data, target, path = check()
        if data["active"] == db_id and not rename:
            return {"from": target["label"], "to": target["label"], "prepared": None, "noop": True}
    prepared = prepare(path)
    with _lock:
        data, target, path = check()
        if data["active"] == db_id and not rename:
            return {"from": target["label"], "to": target["label"], "prepared": prepared, "noop": True}
        conn = open_existing(path)
        try:
            align_sequences(conn, path)
            conn.commit()
        finally:
            conn.close()
        current = _entry(data, data["active"])
        cur_path = _resolve_file(current["file"])
        current["left_at"] = utcnow_iso()
        current["max_ids"] = _own_max_ids(cur_path)
        target.pop("left_at", None)
        target.pop("max_ids", None)
        old_label = None
        if rename:
            renamed = _entry(data, rename[0])
            old_label, renamed["label"] = renamed["label"], rename[1]
        from_label = old_label if (rename and rename[0] == current["id"]) else current["label"]
        data["active"] = db_id
        _save(data)
        summary = f"Active dataset switched by {actor}: '{from_label}' -> '{target['label']}'."
        payload = {"action": "switch", "from": current["id"], "to": db_id}
        for p in (path, cur_path):
            try:
                _log(p, summary, payload)
            except (DatasetError, sqlite3.Error):
                pass
        if rename:
            try:
                _log(_resolve_file(_entry(data, rename[0])["file"]),
                     f"Dataset renamed by {actor}: '{old_label}' -> '{rename[1]}'.",
                     {"action": "rename", "id": rename[0], "from": old_label, "to": rename[1]})
            except (DatasetError, sqlite3.Error):
                pass
        return {"from": from_label, "to": target["label"], "prepared": prepared}


def switch_database(db_id, actor="the maker", expect_active=None) -> dict:
    """Make ``db_id`` the ONE active database for everyone (R2). Refused while a background
    vision job runs, for a missing or unreadable file, when NEST_DB_PATH pins the database,
    or (``expect_active``) when the page that asked was rendered from another dataset."""
    return _activate(db_id, actor, expect_active=expect_active)


def archive_and_start_new(archive_label, new_label, actor="the maker", expect_active=None) -> dict:
    with _changing_datasets():
        return _archive_now(archive_label, new_label, actor, expect_active)


def _archive_now(archive_label, new_label, actor="the maker", expect_active=None) -> dict:
    """R8 in one step. Everything is checked FIRST (the page's dataset is still active, names
    distinct and free, no vision job, the active file present); then a safety backup of the
    active database and a new database (``new_label``) with its preferences and settings;
    then ONE registry save makes the new database active AND gives the old one its new name
    (``archive_label``) — both or neither. Nothing is moved or deleted."""
    from . import services
    from .vision import jobs

    with _lock:
        _refuse_if_pinned()
        archive_label, new_label = clean_label(archive_label), clean_label(new_label)
        if _same_label(archive_label, new_label):
            raise DatasetError("the archive and the new dataset need different names")
        data = ensure_registry()
        _refuse_if_changed(data, expect_active, "archived")
        current = _entry(data, data["active"])
        if any(_same_label(e["label"], new_label) for e in data["databases"]):
            raise DatasetError(f"a database named '{new_label}' already exists")
        if any(_same_label(e["label"], archive_label) and e["id"] != current["id"] for e in data["databases"]):
            raise DatasetError(f"a database named '{archive_label}' already exists")
        if jobs.running():
            raise DatasetError("a background vision job is running — archive after it stops")
        cur_path = _resolve_file(current["file"])
        if not cur_path.is_file():
            raise DatasetError(f"the active dataset's file '{current['file']}' is missing; nothing was archived")
        conn = open_existing(cur_path)
        try:
            backup = services.backup_database(conn, f"{current['id']}-archive")
        finally:
            conn.close()
        entry = create_database(new_label, actor=actor, make_active=False, source=cur_path)
    try:
        _activate(entry["id"], actor, rename=(current["id"], archive_label), expect_active=current["id"])
    except DatasetError as exc:
        raise DatasetError(f"created '{new_label}' but did not switch to it ({exc}); nothing was renamed — "
                           "use 'Use this one' when ready") from None
    try:
        _log(cur_path, f"Archived by {actor} as '{archive_label}' (was '{current['label']}'); "
                       f"'{new_label}' is now active. Safety backup first: {backup['path']} "
                       f"({backup['bytes']:,} bytes).",
             {"action": "archive", "new": entry["id"], "backup": backup})
    except (DatasetError, sqlite3.Error):
        pass
    return {"archived": archive_label, "was": current["label"], "new": entry, "backup": backup}


def startup() -> dict:
    """At app start-up: give the active database its identity and, when other datasets
    exist, keep its id sequences above theirs (an older build or another server may have
    written to them). Never raises; returns what it did."""
    from . import db
    if env_pinned():
        return {}
    try:
        path = db.active_path()
        conn = open_existing(path)
        try:
            ensure_identity(conn)
            aligned = align_sequences(conn, path) if len(registered_paths()) > 1 else {}
            conn.commit()
        finally:
            conn.close()
        return {"aligned": aligned}
    except Exception as exc:                      # never keep the app from starting
        return {"error": repr(exc)}
