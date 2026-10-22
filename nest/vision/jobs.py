"""G10 — single-flight background job runner for vision analysis.

A long GPT-5-vision run must never block the web worker. Routes hand the work to
``start(...)``, which runs it in a daemon thread; the Lab polls ``status()`` for live
progress and can ``stop()`` it. ONE job at a time — a second request is refused
('busy') instead of piling up (which is what froze the single-worker server + ran up
cost). In-process + in-memory is the right size for this local, single-worker app.
"""
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_job = None   # the current/last job dict, or None


def _snapshot():
    if not _job:
        return None
    snap = {k: v for k, v in _job.items() if k != "cancel"}
    snap["elapsed"] = round((_job.get("ended") or time.time()) - _job.get("started", time.time()))
    return snap


def status():
    """A JSON-safe snapshot of the current/last job (without the cancel Event), or None."""
    with _lock:
        return _snapshot()


def running():
    with _lock:
        return bool(_job and _job["status"] == "running")


def dataset_label():
    """G17: the dataset the running job writes to (None when no job runs)."""
    with _lock:
        return _job.get("dataset") if (_job and _job["status"] == "running") else None


def stop():
    """Signal the running job to cancel (it stops between photos). Returns True if signalled."""
    with _lock:
        if _job and _job["status"] == "running":
            _job["cancel"].set()
            return True
        return False


def note(text, error=None):
    """G20: attach a short summary of what the RUNNING job did (``status()`` carries it as ``note``),
    e.g. "3 listings applied, 1 field changed". A run that catches its own per-unit failures (so
    nothing escapes ``run``) passes ``error`` — how many units failed and the first message — and the
    job then ends ``done with errors`` (or ``stopped``) with that text as its ``error``, never a clean
    ``done``. Ignored when no job runs. Returns True when attached."""
    with _lock:
        if _job and _job["status"] == "running":
            _job["note"] = str(text or "")[:400] or None
            if error:
                _job["error"] = str(error)[:240]
            return True
        return False


def new_pass(total):
    """Re-baseline the running job's progress: done -> 0, total -> ``total``.

    The live-refreshing mine re-walks the library once per pass (the Human keeps capturing while it
    runs), so its scope is NOT knowable at start and progress is PER-PASS, not cumulative. Without
    this, pass 2 would re-``bump`` every already-cached photo and drive the bar past 100%.
    """
    with _lock:
        if _job and _job["status"] == "running":
            _job["total"] = int(total or 0)
            _job["done"] = 0


def start(kind, label, total, run):
    """Run ``run(cancel, bump)`` in a daemon thread IF no job is running.

    ``run`` does the work, checking ``cancel.is_set()`` between units and calling
    ``bump(n=1)`` to advance progress (and, optionally, ``note(...)`` to leave a summary). Returns
    ``(True, snapshot)`` or ``(False, 'busy')``. Terminal statuses: ``done``, ``done with errors``
    (``run`` returned after reporting failures through ``note``), ``stopped`` and ``error`` (an
    exception escaped ``run``).
    """
    global _job
    # G17: the job keeps the database it started on, even if the active one changes; and a
    # request that was sent before a switch (its pinned database is no longer the active one)
    # never starts a paid job on the now-inactive dataset.
    from .. import databases, db
    db_path = db.active_path()
    db_label = databases.label_for_path(db_path)
    # Under the dataset lock (the order a switch uses: datasets, then jobs), so a job can never
    # start between a switch's last check and its save.
    with databases._lock:
        if databases.changing() or Path(db_path).resolve() != Path(databases.active_path()).resolve():
            return False, "dataset-changed"           # changed, or a switch/archive is under way
        with _lock:
            if _job and _job["status"] == "running":
                return False, "busy"
            cancel = threading.Event()
            job = {"kind": kind, "label": label, "total": int(total or 0), "done": 0,
                   "status": "running", "error": None, "note": None, "started": time.time(),
                   "ended": None, "cancel": cancel, "dataset": db_label}
            _job = job                  # captured below so a later job can't be clobbered

    def bump(n=1):
        with _lock:
            if job["status"] == "running":
                job["done"] += n

    def worker():
        fin = "error"
        try:
            with db.pinned(db_path):
                run(cancel, bump)
            with _lock:                 # a run that reported failures through note() is not a clean 'done'
                partial = bool(job["error"])
            fin = "stopped" if cancel.is_set() else ("done with errors" if partial else "done")
        except Exception as exc:        # surface any failure to the Lab, never crash the thread
            with _lock:
                job["error"] = str(exc)[:240]
        finally:                        # ALWAYS leave a terminal status — never stuck 'running'
            with _lock:
                job["status"] = fin
                job["ended"] = time.time()

    try:
        threading.Thread(target=worker, daemon=True).start()
    except BaseException:               # a failed launch must not leave the guard stuck 'running'
        with _lock:
            job["status"] = "error"
            job["error"] = "could not start worker thread"
            job["ended"] = time.time()
        raise
    with _lock:
        return True, _snapshot()
