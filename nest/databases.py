"""G17 — several databases ("datasets"), ONE global active one.

The Human's decisions (2026-10-05): several databases live side by side and none is ever
deleted (I6); ONE global active database serves every page, score, capture and maker tool,
and a switch changes it for everyone; "archive" / "working" are labels only — every database
is readable and writable and the labels can be swapped at any time; Alyssa can switch too;
the navigation always names the active database; a new database starts with a copy of the
active one's preferences and settings.

Layout, all under ``config.DATA_DIR``::

    nest.db              the original database, registered as id 'main'
    databases/<id>.db    databases created later
    databases.json       the registry: {"version": 1, "active": <id>, "databases": [entry, ...]}
                         entry = {id, label, file (relative to DATA_DIR), created_at, note}

No registry file means exactly the pre-G17 behaviour: one database, ``config.DB_PATH``.
``NEST_DB_PATH`` (tests, demos) pins one database: the registry is ignored, switching is off.

``db.connect()`` asks ``db.active_path()`` on every call; inside a web request the path is
pinned once at the start (``db.pinned``), so a request never straddles a switch. The
registry is rewritten atomically (temporary file + ``os.replace``). English-only (I8).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .models import utcnow_iso

REGISTRY_NAME = "databases.json"
DIR_NAME = "databases"
MAIN_ID = "main"
MAIN_LABEL = "Main"
LABEL_MAX = 60
# Settings that describe ONE database's own history, never copied into a new database:
# the one-time migration markers and the vision corpus measurement. (The hub-sync position
# IS copied, so a new database does not pull the hub's old listings again.)
PER_DATABASE_SETTINGS = frozenset({
    "g9_no_fee_backfilled", "g15_3_signals_derived", "g15_3_rescore_pending",
    "g16_unit_identity", "vision_corpus_report",
})
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_lock = threading.RLock()
_cache: dict = {"key": None, "data": None, "problem": None}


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
    used, a problem message. Cached by the file's modification time and size."""
    p = registry_path()
    try:
        st = p.stat()
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        return None, f"the registry could not be read ({exc.__class__.__name__})"
    key = (st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache["key"] == key:
            return _cache["data"], _cache["problem"]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        problem = _problem_of(data)
    except (OSError, ValueError) as exc:
        data, problem = None, f"the registry could not be read ({exc.__class__.__name__})"
    if problem:
        data = None
    with _lock:
        _cache.update(key=key, data=data, problem=problem)
    return data, problem


def _save(data) -> None:
    """Write the registry atomically: a temporary file in the same folder, then replace."""
    problem = _problem_of(data)
    if problem:
        raise DatasetError(f"refused to write an invalid registry: {problem}")
    p = registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    with _lock:
        _cache.update(key=None, data=None, problem=None)


def _entry(data, db_id):
    return next((e for e in (data or {}).get("databases", []) if e["id"] == db_id), None)


# --------------------------------------------------------------------------- #
#  Which database is active                                                     #
# --------------------------------------------------------------------------- #
def active_path() -> Path:
    """The file every un-pinned connection opens: ``NEST_DB_PATH`` when set; else the
    registry's active database; else (no registry, an unreadable one, or a missing active
    file) ``config.DB_PATH`` — the pre-G17 database, with the problem shown on every page."""
    if env_pinned():
        return default_path()
    data, problem = _load()
    if data is None:
        return default_path()
    path = _resolve_file(_entry(data, data["active"])["file"])
    return path if path.exists() else default_path()


def problem() -> Optional[str]:
    """Why the registry is not being followed (shown as a banner), or None."""
    if env_pinned():
        return None
    data, prob = _load()
    if prob:
        return prob + "; Nest is using nest.db until it is fixed"
    if data is not None:
        e = _entry(data, data["active"])
        if not _resolve_file(e["file"]).exists():
            return f"the active database file '{e['file']}' is missing; Nest is using nest.db"
    return None


def entry_for_path(path) -> Optional[dict]:
    """The registry entry whose file is ``path`` (None when unregistered)."""
    data, _ = _load()
    target = Path(path).resolve()
    for e in (data or {}).get("databases", []):
        if _resolve_file(e["file"]) == target:
            return e
    return None


def label_for_path(path) -> str:
    e = entry_for_path(path)
    if e:
        return e["label"]
    if Path(path).resolve() == default_path().resolve():
        return MAIN_LABEL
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
    return {"label": label_for_path(path), "pinned": env_pinned(), "problem": problem()}


# --------------------------------------------------------------------------- #
#  Reading a database without changing it                                       #
# --------------------------------------------------------------------------- #
def _ro_uri(path) -> str:
    return Path(path).resolve().as_uri() + "?mode=ro"


def stats(path) -> dict:
    """Listing counts, last capture and size of one database, read-only."""
    p = Path(path)
    out = {"exists": p.exists(), "size_mb": None, "listings": None, "active_listings": None,
           "last_seen": None, "first_seen": None, "spend": None}
    if not out["exists"]:
        return out
    out["size_mb"] = round(p.stat().st_size / 1_048_576, 1)
    try:
        conn = sqlite3.connect(_ro_uri(p), uri=True)
        try:
            out["listings"] = conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
            out["active_listings"] = conn.execute(
                "SELECT COUNT(*) FROM listings WHERE status <> 'rejected'").fetchone()[0]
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
    except sqlite3.Error:
        out["unreadable"] = True
    return out


def listing() -> dict:
    """Everything the Datasets page shows: the registry's databases (or the single
    unregistered one) with their stats, which is active, and why switching is off."""
    from . import db
    active = db.active_path().resolve()
    data, _ = _load()
    rows = []
    if data is None:
        rows.append({"id": MAIN_ID, "label": MAIN_LABEL, "file": _relative(default_path()),
                     "created_at": None, "note": "", "path": default_path()})
    else:
        for e in data["databases"]:
            rows.append({**e, "path": _resolve_file(e["file"])})
    for r in rows:
        r["active"] = Path(r["path"]).resolve() == active
        r.update(stats(r["path"]))
    return {"databases": rows, "registered": data is not None, "pinned": env_pinned(),
            "problem": problem()}


# --------------------------------------------------------------------------- #
#  Labels                                                                       #
# --------------------------------------------------------------------------- #
def clean_label(label) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]", "", str(label or ""))
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        raise DatasetError("a database needs a name")
    if len(s) > LABEL_MAX:
        raise DatasetError(f"a database name is at most {LABEL_MAX} characters")
    return s


def _slug(label, taken) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "dataset"
    slug, n = base, 2
    while slug in taken or slug == MAIN_ID or (data_dir() / DIR_NAME / f"{slug}.db").exists():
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
    'Working · from Oct 2026' for the new one (this month, UTC)."""
    from . import db
    st = stats(path or db.active_path())
    a, b = _month(st.get("first_seen")), _month(st.get("last_seen"))
    now = datetime.now(timezone.utc)
    if a and b:
        span = (f"{_MONTHS[a[1] - 1]}–{_MONTHS[b[1] - 1]} {b[0]}" if a[0] == b[0]
                else f"{_MONTHS[a[1] - 1]} {a[0]}–{_MONTHS[b[1] - 1]} {b[0]}")
        if a == b:
            span = f"{_MONTHS[a[1] - 1]} {a[0]}"
        archive = f"Archive · {span}"
    else:
        archive = f"Archive · until {_MONTHS[now.month - 1]} {now.year}"
    return {"archive": archive, "new": f"Working · from {_MONTHS[now.month - 1]} {now.year}"}


# --------------------------------------------------------------------------- #
#  Changing the registry (all under one lock)                                   #
# --------------------------------------------------------------------------- #
def _refuse_if_pinned():
    if env_pinned():
        raise DatasetError("this Nest runs on one fixed database (NEST_DB_PATH), so datasets cannot change")


def ensure_registry() -> dict:
    """The registry, creating it on the first dataset action by registering today's
    database as 'main'. An unreadable registry is never overwritten (nothing is lost)."""
    with _lock:
        _refuse_if_pinned()
        data, prob = _load()
        if prob:
            raise DatasetError(f"{prob} — fix or move {REGISTRY_NAME} by hand; Nest will not overwrite it")
        if data is None:
            data = {"version": 1, "active": MAIN_ID, "databases": [{
                "id": MAIN_ID, "label": MAIN_LABEL, "file": _relative(default_path()),
                "created_at": utcnow_iso(), "note": "the original database"}]}
            _save(data)
            data, _ = _load()
        return data


def _log(path, summary, payload=None) -> None:
    """One append-only decision_log entry in the database at ``path`` (I6)."""
    from . import db
    conn = db.connect(path)
    try:
        conn.execute("INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                     "VALUES (?,?,?,?,?)", ("dataset", summary[:500], None,
                                            json.dumps(payload or {}), utcnow_iso()))
        conn.commit()
    finally:
        conn.close()


def copy_config(src, dst) -> dict:
    """Copy preferences and settings from database ``src`` into ``dst`` (R7), except the
    settings that record ``src``'s own history (PER_DATABASE_SETTINGS). ``src`` is opened
    read-only. Returns the counts copied."""
    from . import db
    s = sqlite3.connect(_ro_uri(src), uri=True)
    s.row_factory = sqlite3.Row
    try:
        prefs = [dict(r) for r in s.execute("SELECT * FROM preferences ORDER BY id")]
        settings = [(r["key"], r["value"]) for r in s.execute("SELECT key, value FROM settings")
                    if r["key"] not in PER_DATABASE_SETTINGS]
    finally:
        s.close()
    d = db.connect(dst)
    try:
        cols = [r["name"] for r in d.execute("PRAGMA table_info(preferences)")]
        for p in prefs:
            use = [c for c in cols if c in p]
            d.execute(f"INSERT OR REPLACE INTO preferences ({', '.join(use)}) VALUES "
                      f"({', '.join('?' for _ in use)})", [p[c] for c in use])
        d.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", settings)
        d.commit()
    finally:
        d.close()
    return {"preferences": len(prefs), "settings": len(settings)}


def create_database(label, actor="the maker", make_active=False, source=None) -> dict:
    """A new, empty database with the active database's preferences and settings (R7),
    registered under a fresh id in ``databases/``; optionally made active. Never
    overwrites a file. Returns the new registry entry."""
    from . import db
    with _lock:
        _refuse_if_pinned()
        label = clean_label(label)
        data = ensure_registry()
        if any(e["label"].lower() == label.lower() for e in data["databases"]):
            raise DatasetError(f"a database named '{label}' already exists")
        src = Path(source) if source else db.active_path()
        new_id = _slug(label, {e["id"] for e in data["databases"]})
        path = data_dir() / DIR_NAME / f"{new_id}.db"
        if path.exists():
            raise DatasetError(f"{path.name} already exists; nothing was changed")
        path.parent.mkdir(parents=True, exist_ok=True)
        db.init_db(path)
        copied = copy_config(src, path)
        src_label = label_for_path(src)
        entry = {"id": new_id, "label": label, "file": _relative(path), "created_at": utcnow_iso(),
                 "note": f"created by {actor}; preferences and settings copied from '{src_label}'"}
        data = ensure_registry()
        data["databases"].append(entry)
        _save(data)
        _log(path, f"Dataset '{label}' created by {actor}; {copied['preferences']} preferences and "
                   f"{copied['settings']} settings copied from '{src_label}'. No listings.",
             {"action": "create", "id": new_id, "copied": copied, "source": src_label})
        _log(src, f"Dataset '{label}' was created by {actor} from this database's preferences and settings.",
             {"action": "created-from-here", "id": new_id})
    if make_active:
        switch_database(new_id, actor=actor)
    return entry


def rename_database(db_id, label, actor="the maker") -> dict:
    """Change a database's label (R4: 'archive' and 'working' are labels only)."""
    with _lock:
        label = clean_label(label)
        data = ensure_registry()
        e = _entry(data, db_id)
        if e is None:
            raise DatasetError("no such database")
        if any(o["label"].lower() == label.lower() and o["id"] != db_id for o in data["databases"]):
            raise DatasetError(f"a database named '{label}' already exists")
        old = e["label"]
        if old == label:
            return e
        e["label"] = label
        _save(data)
        path = _resolve_file(e["file"])
        if path.exists():
            _log(path, f"Dataset renamed by {actor}: '{old}' -> '{label}'.",
                 {"action": "rename", "id": db_id, "from": old, "to": label})
        return e


def prepare(path) -> dict:
    """Bring a database up to date before it becomes active: the schema plus the
    marker-gated G15.3 and G16 migrations, each with its own safety backup, run exactly as
    on the live database at start-up; missing default settings are seeded. Never raises
    for a migration (they log and retry next time)."""
    from . import db, services
    from .repository import Repository
    from .seed import ensure_seeded

    with db.pinned(path):
        repo = Repository()
        ensure_seeded(repo)
        g153 = services.run_g15_3_startup(repo)
        g16 = services.run_g16_startup(repo)
    return {"g15_3": g153, "g16": g16}


def switch_database(db_id, actor="the maker") -> dict:
    """Make ``db_id`` the ONE active database for everyone (R2). Refused while a background
    vision job runs (it is writing to the current database), for a missing file, or when
    NEST_DB_PATH pins the database. The target is prepared first; the switch is logged in
    BOTH databases. Returns ``{from, to, prepared}``."""
    from .vision import jobs

    with _lock:
        _refuse_if_pinned()
        data = ensure_registry()
        target = _entry(data, db_id)
        if target is None:
            raise DatasetError("no such database")
        path = _resolve_file(target["file"])
        if not path.exists():
            raise DatasetError(f"the file of '{target['label']}' is missing; it cannot be switched to")
        if data["active"] == db_id:
            return {"from": target["label"], "to": target["label"], "prepared": None, "noop": True}
        if jobs.running():
            raise DatasetError("a background vision job is running on the current database — "
                               "stop it or let it finish, then switch")
        current = _entry(data, data["active"])
        prepared = prepare(path)
        data = ensure_registry()
        data["active"] = db_id
        _save(data)
        summary = f"Active dataset switched by {actor}: '{current['label']}' -> '{target['label']}'."
        payload = {"action": "switch", "from": current["id"], "to": db_id}
        _log(path, summary, payload)
        cur_path = _resolve_file(current["file"])
        if cur_path.exists():
            _log(cur_path, summary, payload)
        return {"from": current["label"], "to": target["label"], "prepared": prepared}


def archive_and_start_new(archive_label, new_label, actor="the maker") -> dict:
    """R8 in one step: a safety backup of the active database, its label changed to
    ``archive_label``, then a new database (``new_label``) with the copied preferences and
    settings made active. Nothing is moved or deleted."""
    from . import db, services

    with _lock:
        _refuse_if_pinned()
        archive_label, new_label = clean_label(archive_label), clean_label(new_label)
        data = ensure_registry()
        current = _entry(data, data["active"])
        cur_path = _resolve_file(current["file"])
        conn = db.connect(cur_path)
        try:
            backup = services.backup_database(conn, f"{current['id']}-archive")
        finally:
            conn.close()
        rename_database(current["id"], archive_label, actor=actor)
        entry = create_database(new_label, actor=actor, make_active=True, source=cur_path)
        _log(cur_path, f"Archived by {actor} as '{archive_label}'; '{new_label}' is now active. "
                       f"Safety backup first: {backup['path']} ({backup['bytes']:,} bytes).",
             {"action": "archive", "new": entry["id"], "backup": backup})
        return {"archived": archive_label, "new": entry, "backup": backup}
