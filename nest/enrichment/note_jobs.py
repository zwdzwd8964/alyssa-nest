"""G18 §3.11 — the note job: reads listing descriptions with the LLM in the background.

Modelled on ``vision/jobs.py`` (one job at a time, a daemon thread, ``status()`` / ``stop()``
for the maker's page), with four differences the design requires:

- **Durable per-row state, not an in-memory queue.** A LIVE detail capture marks its row
  ``attributes.note_evidence.llm = {status: 'owed', text_hash}`` in its own committed write
  (``after_live_capture``, called by ``services.ingest_capture`` after its commit). The job
  re-queries the owed rows of its dataset on every pass and stops on a pass that finds none
  (the vision mine's live-refresh pattern). Owed rows survive a restart; nothing resumes
  billing at start-up — the next live capture (or the maker's button) starts the job again.
  Hub pulls, archive replays, the one-time pass and dataset switches never mark a row owed;
  rows never read are counted as "not yet read" and only the maker's confirmed button reads
  them (``mode='maker'``).
- **Non-blocking start.** The capture path calls ``start(blocking=False)``: it never waits on
  ``databases._lock``; "busy" or "dataset-changed" are harmless because the row stays owed
  (a running job is "poked" so it re-queries once more before it ends).
- **Pinned to its dataset, never blocking a switch.** The job runs under ``db.pinned`` of the
  file it started on and stops at the next listing boundary once that file is no longer the
  active one (unfinished rows stay owed). Switches, archives and creates never wait for it.
- **Bounded spend.** Automatic readings are capped per dataset per day (setting
  ``note_evidence_daily_cap``, default 50; reaching it logs ONE decision_log entry and the
  rest stay owed); a text over 4,000 characters waits for the maker; a failed attempt is
  retried with backoff, at most 3 times, then shown on /develop as "reading failed — retry".
  The dataset's ``note_evidence_llm`` setting switches the LLM half off entirely.

Tests set ``AUTO_START = False`` (conftest) so a capture never starts a thread; job tests call
``run_once(ids)`` synchronously with a fake provider.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import note_evidence as ne
from . import note_llm

AUTO_START = True                         # tests turn it off (tests/conftest.py)
DAILY_CAP = 50
DAILY_CAP_SETTING = "note_evidence_daily_cap"          # per dataset; absent = DAILY_CAP
AUTO_COUNT_SETTING = "note_evidence_auto_count"        # per dataset: {day, count, cap_logged}
MAX_WAIT_S = max(note_llm.BACKOFF_S) + 5               # the longest in-run wait for a retry
MODES = ("auto", "maker")

_lock = threading.Lock()
_job = None                               # the current / last job dict, or None
_thread = None


# --- status ---------------------------------------------------------------------------------- #
_PRIVATE = ("cancel", "poke", "closing")


def _snapshot():
    if not _job:
        return None
    snap = {k: v for k, v in _job.items() if k not in _PRIVATE}
    snap["elapsed"] = round((_job.get("ended") or time.time()) - _job.get("started", time.time()))
    return snap


def status():
    """A JSON-safe snapshot of the current / last note job, or None."""
    with _lock:
        return _snapshot()


def running() -> bool:
    with _lock:
        return bool(_job and _job["status"] == "running")


def dataset_label():
    """The dataset the running note job reads (None when no job runs)."""
    with _lock:
        return _job.get("dataset") if (_job and _job["status"] == "running") else None


def stop() -> bool:
    """Ask the running job to stop (between listings). Returns True if one was signalled."""
    with _lock:
        if _job and _job["status"] == "running":
            _job["cancel"].set()
            return True
        return False


def join(timeout=10.0) -> bool:
    """Wait for the job thread to end (tests, scripts). True when no thread is left running."""
    t = _thread
    if t is not None and t.is_alive():
        t.join(timeout)
        return not t.is_alive()
    return True


def reset(timeout=10.0) -> None:
    """Stop and join any job, then forget it (the test teardown)."""
    global _job
    stop()
    join(timeout)
    with _lock:
        if not (_job and _job["status"] == "running"):
            _job = None


# --- the per-dataset settings ---------------------------------------------------------------- #
def _get_setting(conn, key):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return row[0]


def _set_setting(conn, key, value) -> None:
    conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))


def daily_cap(conn) -> int:
    val = _get_setting(conn, DAILY_CAP_SETTING)
    try:
        cap = int(val)
    except (TypeError, ValueError):
        return DAILY_CAP
    return cap if cap >= 0 and not isinstance(val, bool) else DAILY_CAP


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def auto_count(conn) -> dict:
    st = _get_setting(conn, AUTO_COUNT_SETTING)
    if not isinstance(st, dict) or st.get("day") != _today():
        return {"day": _today(), "count": 0, "cap_logged": False}
    return st


def _reserve_auto_call(repo) -> bool:
    """Count ONE automatic reading against today's cap (before the call). At the cap: False,
    and ONE decision_log entry the first time it is reached that day."""
    from .. import data_foundation as df
    from ..models import utcnow_iso

    conn = repo._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cap = daily_cap(conn)
        st = auto_count(conn)
        if st["count"] >= cap:
            if not st.get("cap_logged"):
                st["cap_logged"] = True
                waiting = sum(1 for c in _classify_all(conn).values() if c["state"] == "owed")
                conn.execute(
                    "INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                    "VALUES (?,?,?,?,?)",
                    (df.NOTE_EVENT,
                     (f"Daily limit reached: {cap} automatic description readings today ({st['day']}) "
                      f"in this dataset. {waiting} listing(s) stay queued for tomorrow or the maker's "
                      "'Read descriptions' button; rules results are shown meanwhile.")[:500],
                     None, json.dumps({"cap": cap, "day": st["day"], "waiting": waiting,
                                       "setting": DAILY_CAP_SETTING}), utcnow_iso()))
            _set_setting(conn, AUTO_COUNT_SETTING, st)
            conn.commit()
            return False
        st["count"] = int(st.get("count") or 0) + 1
        _set_setting(conn, AUTO_COUNT_SETTING, st)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --- which rows need a reading ---------------------------------------------------------------- #
def _classify(attrs, model, now) -> dict:
    """One row's reading state: ``{state, wait, chars}``; state is one of no_text, skipped,
    read (a reading under the current prompt and model), read_old (an earlier prompt or
    model), owed, failed, not_read (never read, or 'unavailable' here)."""
    text, thash = note_llm.readable_text(attrs)
    if text is None:
        return {"state": "no_text", "wait": 0.0, "chars": 0}
    ne_ = attrs.get("note_evidence") or {}
    if ne_.get("skipped"):
        return {"state": "skipped", "wait": 0.0, "chars": len(text)}
    st = note_llm.llm_state(attrs)
    same = st.get("text_hash") == thash
    out = {"chars": len(text), "wait": 0.0, "hash": thash, "error": st.get("error") if same else None,
           "attempts": int(st.get("attempts") or 0) if same else 0}
    if note_llm.cache_hit(st, thash, model):
        return {**out, "state": "read"}
    status = st.get("status") if same else None
    if status == "read":
        retry = st.get("retry") if isinstance(st.get("retry"), dict) else {}
        return {**out, "state": "read_old", "wait": note_llm.wait_seconds(retry, now)}
    if status == "owed":
        return {**out, "state": "owed", "wait": note_llm.wait_seconds(st, now)}
    if status == "failed":
        return {**out, "state": "failed", "wait": note_llm.wait_seconds(st, now)}
    return {**out, "state": "not_read"}


def _classify_all(conn, model=None, now=None) -> dict:
    from .. import data_foundation as df
    from ..sources import llm

    if model is None:
        model = _get_setting(conn, llm.MODEL_SETTING) or llm.DEFAULT_MODEL
    now = now or datetime.now(timezone.utc)
    out = {}
    for r in conn.execute("SELECT id, attributes FROM listings WHERE attributes LIKE '%note_evidence%' "
                          "ORDER BY id").fetchall():
        attrs = df._load_attrs(r["attributes"])
        if attrs is None:
            continue
        c = _classify(attrs, model, now)
        if c["state"] != "no_text":
            c["text"] = (attrs.get("note_evidence") or {}).get("text") or ""
            out[int(r["id"])] = c
    return out


def _candidates(conn, mode, model, tried, ids=None, now=None):
    """(eligible ``[(id, text_hash)]`` now, seconds until the next backoff-waiting one or None).
    auto: owed rows of at most MAX_CHARS; maker: every readable row without a current reading.
    A row already tried MAX_ATTEMPTS times in this run is left for a later run."""
    rows = _classify_all(conn, model, now)
    eligible, waits = [], []
    for lid, c in rows.items():
        if ids is not None and lid not in ids:
            continue
        if tried.get((lid, c.get("hash")), 0) >= note_llm.MAX_ATTEMPTS:
            continue
        if mode == "auto":
            ok = c["state"] == "owed" and c["chars"] <= note_llm.MAX_CHARS
        else:
            ok = c["state"] in ("owed", "failed", "not_read", "read_old")
        if not ok:
            continue
        if c["wait"] > 0:
            waits.append(c["wait"])
            continue
        eligible.append((lid, c["hash"]))
    return eligible, (min(waits) if waits else None)


def counts(conn, settings=None) -> dict:
    """What the maker's page shows: per state, the rows the button would read and their
    ESTIMATED cost, and the failures (``failures`` = [{id, error, attempts}])."""
    from .. import data_foundation as df
    from ..sources import llm

    settings = settings or {}
    model = settings.get(llm.MODEL_SETTING) or llm.DEFAULT_MODEL
    rows = _classify_all(conn, model)
    by = {k: 0 for k in ("read", "read_old", "owed", "failed", "not_read", "skipped")}
    for c in rows.values():
        by[c["state"]] = by.get(c["state"], 0) + 1
    todo = [c for c in rows.values() if c["state"] in ("owed", "failed", "not_read", "read_old")]
    est = note_llm.estimate_cost([c["text"] for c in todo], model, settings)
    return {**by, "with_text": len(rows), "not_yet_read": len(todo), "model": model,
            "estimate": est, "too_long": sum(1 for c in todo if c["chars"] > note_llm.MAX_CHARS),
            "failures": [{"id": lid, "error": c.get("error"), "attempts": c.get("attempts")}
                         for lid, c in rows.items() if c["state"] == "failed"][:50],
            "enabled": df.note_llm_enabled(conn), "cap": daily_cap(conn),
            "auto_today": auto_count(conn)["count"]}


# --- the run ------------------------------------------------------------------------------------- #
def _still_active(db_path) -> bool:
    from .. import databases
    try:
        return Path(databases.active_path()).resolve() == Path(db_path).resolve()
    except Exception:
        return False


def _new_tally(mode):
    return {"mode": mode, "read": 0, "failed": 0, "calls": 0, "cached": 0, "skipped": 0,
            "text_changed": 0, "passes": 0, "stopped": None}


def _process(repo, provider, settings, model, mode, lid, h, tried, tally):
    gate = (lambda: _reserve_auto_call(repo)) if mode == "auto" else None
    res = note_llm.read_listing(repo, lid, provider, settings, auto=(mode == "auto"), gate=gate,
                                model=model)
    st = res["status"]
    # An attempt counts toward this run's limit; any other outcome is final for this run.
    tried[(lid, h)] = tried.get((lid, h), 0) + 1 if st in ("read", "failed") else note_llm.MAX_ATTEMPTS
    tally["calls"] += 1 if res.get("called") else 0
    if st in ("read", "failed", "cached", "text_changed"):
        tally[st] += 1
    elif st in ("skipped", "too_long", "not_owed", "no_text", "gone", "off"):
        tally["skipped"] += 1
    return st


def run(mode="auto", *, cancel=None, progress=None, new_pass=None, provider=None, settings=None,
        require_active=True, db_path=None, ids=None, on_empty=None, wait=True) -> dict:
    """The note job's run function, synchronous: the job thread, the archive-run script (under
    ``db.pinned``, ``require_active=False``) and tests call it. See ``_run`` for when it ends; a
    maker run that called the model logs ONE decision_log summary. Returns the tally."""
    tally = _run(mode, cancel=cancel, progress=progress, new_pass=new_pass, provider=provider,
                 settings=settings, require_active=require_active, db_path=db_path, ids=ids,
                 on_empty=on_empty, wait=wait)
    if mode == "maker" and tally["calls"]:
        _log_run(tally)
    return tally


def _log_run(tally) -> None:
    """ONE decision_log entry for a maker run that called the model (best-effort)."""
    from .. import data_foundation as df
    from ..models import DecisionLog
    from ..repository import Repository

    try:
        Repository().log_decision(DecisionLog(
            event_type=df.NOTE_EVENT,
            summary=(f"Read descriptions with the LLM (maker's button): {tally['read']} read, "
                     f"{tally['failed']} failed attempt(s), {tally['calls']} call(s)"
                     + (f"; stopped: {tally['stopped']}" if tally.get("stopped") else "") + ".")[:500],
            payload={k: v for k, v in tally.items()}))
    except Exception:
        pass


def _run(mode="auto", *, cancel=None, progress=None, new_pass=None, provider=None, settings=None,
         require_active=True, db_path=None, ids=None, on_empty=None, wait=True) -> dict:
    """The passes. Each re-queries the rows (``mode`` 'auto': owed rows; 'maker': every
    readable row without a current reading). The run ends on a pass that finds none (after
    waiting, cancel-aware, for a retry due within ``MAX_WAIT_S`` when ``wait``), on ``cancel``,
    at the daily cap ('auto'), without a key, with the dataset's LLM switch off, or — with
    ``require_active`` — at the first listing boundary after its file stopped being the active
    dataset. ``on_empty()`` (the thread's poke check) may ask for one more pass."""
    from .. import data_foundation as df
    from .. import db
    from ..repository import Repository
    from ..sources import llm

    if mode not in MODES:
        raise ValueError(f"unknown note-job mode {mode!r}")
    repo = Repository()
    settings = settings if settings is not None else repo.get_settings()
    provider = provider if provider is not None else llm.get_provider(settings)
    model = note_llm.model_for(provider, settings)
    db_path = db_path or db.active_path()
    tally = _new_tally(mode)
    tried: dict = {}

    def stopped(why):
        tally["stopped"] = why
        return tally

    while True:
        if cancel is not None and cancel.is_set():
            return stopped("stopped")
        if require_active and not _still_active(db_path):
            return stopped("dataset changed")
        if not provider.available(settings):
            return stopped("no key")
        conn = repo._conn()
        try:
            if not df.note_llm_enabled(conn):
                return stopped("off")
            cands, pending = _candidates(conn, mode, model, tried, ids)
        finally:
            conn.close()
        if not cands:
            if wait and pending is not None and pending <= MAX_WAIT_S:
                if cancel is not None:
                    if cancel.wait(pending + 0.5):
                        return stopped("stopped")
                else:
                    time.sleep(pending + 0.5)
                continue
            if on_empty is not None and on_empty():
                continue
            return tally
        tally["passes"] += 1
        if new_pass is not None:
            new_pass(len(cands))
        for lid, h in cands:
            if cancel is not None and cancel.is_set():
                return stopped("stopped")
            if require_active and not _still_active(db_path):
                return stopped("dataset changed")
            st = _process(repo, provider, settings, model, mode, lid, h, tried, tally)
            if progress is not None:
                progress()
            if st == "capped":
                return stopped("daily limit")
            if st == "no_key":
                return stopped("no key")


def run_once(ids=None, *, mode="maker", provider=None, settings=None) -> dict:
    """ONE synchronous pass over ``ids`` (or every current candidate): no waiting, no re-query
    — the tests' entry point. Same per-listing protocol and caps as ``run``."""
    from .. import db
    from ..repository import Repository
    from ..sources import llm

    repo = Repository()
    settings = settings if settings is not None else repo.get_settings()
    provider = provider if provider is not None else llm.get_provider(settings)
    model = note_llm.model_for(provider, settings)
    tally = _new_tally(mode)
    tried: dict = {}
    conn = db.connect()
    try:
        cands, _ = _candidates(conn, mode, model, tried, set(ids) if ids is not None else None)
    finally:
        conn.close()
    tally["passes"] = 1
    for lid, h in cands:
        st = _process(repo, provider, settings, model, mode, lid, h, tried, tally)
        if st in ("capped", "no_key"):
            tally["stopped"] = "daily limit" if st == "capped" else "no key"
            break
    return tally


# --- start / the capture hook -------------------------------------------------------------------- #
def start(mode="auto", *, blocking=True, provider=None, label=None, total=0):
    """Run the note job in a daemon thread unless one already runs. ``blocking=False`` (the
    capture path) never waits on ``databases._lock``. Returns ``(True, snapshot)`` or
    ``(False, 'busy' | 'dataset-changed')`` — both harmless: owed rows stay owed, and a busy
    job is poked to re-query once more before it ends."""
    global _job, _thread
    from .. import databases, db

    if mode not in MODES:
        raise ValueError(f"unknown note-job mode {mode!r}")
    db_path = db.active_path()
    if not databases._lock.acquire(blocking=blocking):
        with _lock:
            if _job and _job["status"] == "running":
                _job["poke"] = True
        return False, "busy"
    try:
        if databases.changing() or Path(db_path).resolve() != Path(databases.active_path()).resolve():
            return False, "dataset-changed"           # changed, or a switch / archive is under way
        db_label = databases.label_for_path(db_path)
    finally:
        databases._lock.release()
    with _lock:
        if _job and _job["status"] == "running" and not _job.get("closing"):
            _job["poke"] = True                       # it re-queries once more before it ends
            return False, "busy"
        cancel = threading.Event()
        job = {"kind": mode, "label": label or ("reading new captures" if mode == "auto"
                                                 else "reading descriptions (maker)"),
               "total": int(total or 0), "done": 0, "status": "running", "error": None,
               "note": None, "started": time.time(), "ended": None, "cancel": cancel,
               "dataset": db_label, "poke": False, "closing": False, "tally": None}
        _job = job

    def bump(n=1):
        with _lock:
            if job["status"] == "running":
                job["done"] += n

    def new_pass(total_):
        with _lock:
            if job["status"] == "running":
                job["total"], job["done"] = int(total_ or 0), 0

    def on_empty():
        # Atomic with start(): either a capture's poke is seen (one more pass), or the job is
        # marked closing so the next start() runs a fresh job instead of poking this one.
        with _lock:
            if job.get("poke"):
                job["poke"] = False
                return True
            job["closing"] = True
            return False

    def worker():
        fin = "error"
        try:
            with db.pinned(db_path):
                tally = run(mode, cancel=cancel, progress=bump, new_pass=new_pass, provider=provider,
                            require_active=True, db_path=db_path, on_empty=on_empty)
            with _lock:
                job["tally"] = tally
                job["note"] = tally.get("stopped")
            fin = "stopped" if (cancel.is_set() or tally.get("stopped")) else "done"
        except Exception as exc:        # surface any failure on /develop, never crash the thread
            with _lock:
                job["error"] = str(exc)[:240]
        finally:                        # ALWAYS a terminal status — never stuck 'running'
            with _lock:
                job["status"] = fin
                job["ended"] = time.time()

    try:
        t = threading.Thread(target=worker, daemon=True, name=f"nest-note-job-{mode}")
        t.start()
        _thread = t
    except BaseException:
        with _lock:
            job["status"] = "error"
            job["error"] = "could not start worker thread"
            job["ended"] = time.time()
        raise
    with _lock:
        return True, _snapshot()


def mark_owed(repo, listing_id, description, settings=None) -> str:
    """After a LIVE detail capture's commit: ask for an LLM reading of the description it
    just recorded, in the row's own committed write. Returns what was done: 'owed' |
    'unavailable' (no key here) | 'read' (this text is already read) | 'already' | 'off' |
    'too_long' | 'skipped' | 'no_text' (no readable description from THIS capture)."""
    from .. import data_foundation as df
    from ..sources import llm

    if not isinstance(description, str) or ne.source_excluded(None, description) is not None:
        return "no_text"
    thash = ne.text_hash(description)
    settings = settings if settings is not None else repo.get_settings()
    try:
        available = llm.get_provider(settings).available(settings)
    except Exception:
        available = False
    conn = repo._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT attributes FROM listings WHERE id = ?", (listing_id,)).fetchone()
        attrs = df._load_attrs(row["attributes"]) if row is not None else None
        text, h = note_llm.readable_text(attrs) if attrs is not None else (None, None)
        if text is None or h != thash:
            conn.rollback()
            return "no_text"                          # this capture's text was not the one recorded
        if (attrs.get("note_evidence") or {}).get("skipped"):
            conn.rollback()
            return "skipped"
        if not df.note_llm_enabled(conn):
            conn.rollback()
            return "off"
        if len(text) > note_llm.MAX_CHARS:
            conn.rollback()
            return "too_long"                         # rules only; the maker's button reads it
        st = note_llm.llm_state(attrs)
        if st.get("text_hash") == thash and st.get("status") == "read":
            conn.rollback()
            return "read"                             # read already (a new prompt/model: the maker re-reads)
        if st.get("text_hash") == thash and st.get("status") == "owed" and int(st.get("attempts") or 0) == 0:
            conn.rollback()
            return "already"
        if not available:
            if st.get("text_hash") == thash and st.get("status") == "unavailable":
                conn.rollback()
                return "unavailable"
            df.apply_note_evidence(conn, listing_id, llm={"status": "unavailable", "text_hash": thash},
                                   log=True)
            conn.commit()
            return "unavailable"
        df.apply_note_evidence(conn, listing_id, llm={"status": "owed", "text_hash": thash}, log=True)
        conn.commit()
        return "owed"
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def arrived_state(attrs) -> dict:
    """A row that ARRIVED from elsewhere (a hub pull) is never owed here: only a live capture in
    THIS dataset queues an automatic reading. Any LLM state but a cached reading becomes
    'not_read' (the maker's button reads it); a cached reading is kept ($0, re-gated here).
    Returns the (possibly) rewritten attributes."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    st = ne_.get("llm") if isinstance(ne_, dict) else None
    if not isinstance(st, dict) or st.get("status") == "read":
        return attrs
    return {**attrs, "note_evidence": {**ne_, "llm": {"status": "not_read",
                                                     "text_hash": st.get("text_hash")}}}


def after_live_capture(repo, listing_id, description) -> dict:
    """The capture path's hook (``services.ingest_capture``, after its commit): mark the row
    owed, then try a NON-BLOCKING start of the automatic job (when ``AUTO_START``). Never
    raises and never waits: a failure here costs only the automatic reading (logged)."""
    import logging

    out = {"marked": None, "started": None}
    try:
        out["marked"] = mark_owed(repo, listing_id, description)
    except Exception:
        logging.getLogger("nest").exception("G18 could not queue the LLM reading of listing %s", listing_id)
        return out
    if out["marked"] in ("owed", "already") and AUTO_START:
        try:
            ok, why = start("auto", blocking=False)
            out["started"] = True if ok else why
        except Exception:
            logging.getLogger("nest").exception("G18 note job did not start")
    return out
