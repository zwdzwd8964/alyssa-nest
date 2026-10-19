"""Harvest, from the Add group: set up a StreetEasy harvest and run the link-opener script.

The script (``tools/link-opener/open_links.py``) does the work in the maker's own Chrome, and the
capture extension records every page into the active dataset, exactly as if it had been opened by
hand. Pacing follows DATA_COLLECTION_NORTH_STAR §6: a click per batch of at most 5 pages, or (as
amended by the maker on 2026-10-14) a timed queue the maker starts with one click — a page every
few seconds, slower by itself when captures fail, stopping after 3 failures or 600 pages. This module only turns the form into
a request, starts the script as a local child process (one run at a time), and reads its status
file back for the page. Nothing here fetches StreetEasy.

A run is local-only: a deployed Nest has no Chrome to drive, so there the page offers the command
to run on the maker's own machine instead. The method and its lessons: docs/HARVEST.md.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import databases
from .config import BASE_DIR

TOOL = BASE_DIR / "tools" / "link-opener" / "open_links.py"
TOOL_DISPLAY = "tools/link-opener/open_links.py"

FIVE_BOROUGHS = ["manhattan", "brooklyn", "queens", "bronx", "staten island"]
# StreetEasy's own "New Jersey" area (its nav links /for-rent/new-jersey): everything it lists in NJ,
# mostly Hudson County — Jersey City, Hoboken, Weehawken, Union City, West New York, North Bergen.
NEW_JERSEY = "new jersey"
BOROUGHS = [("all", "All five boroughs"), ("nyc+nj", "Five boroughs + New Jersey"),
            ("queens", "Queens"), ("brooklyn", "Brooklyn"), ("manhattan", "Manhattan"),
            ("bronx", "Bronx"), ("staten island", "Staten Island"),
            (NEW_JERSEY, "New Jersey (all of StreetEasy's NJ)")]
BEDS_CHOICES = [("0", "Studio only"), ("1", "Studio or 1 bedroom"), ("2", "Up to 2 bedrooms"),
                ("3", "Up to 3 bedrooms"), ("", "Any size")]
DEFAULTS = {"borough": "queens", "neighborhoods": "", "min_rent": None, "max_rent": 2000,
            "max_beds": 1, "search_urls": [], "profile": "auto", "dwell": 5.0, "batch": 5, "queue": True,
            "skip_days": 7.0, "mode": "full",
            "skip_neighborhoods": ""}
MODES = [("full", "Search, then each listing's own page"),
         ("search", "Search pages only \u2014 record every result now, open the listing pages later"),
         ("listings", "Listing pages only \u2014 for the listings already in this dataset (no search)")]
LOG_TAIL = 14

_lock = threading.Lock()
_run: Optional[dict] = None     # the run this server started: {"id", "proc", "paths", ...}
_tool_module = None


def tool():
    """The link-opener script as a module (loaded once): its search-URL builder, its limits and
    its Chrome-profile detection are the single source of truth for both the script and this page."""
    global _tool_module
    if _tool_module is None:
        spec = importlib.util.spec_from_file_location("nest_link_opener", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _tool_module = module
    return _tool_module


def runs_dir() -> Path:
    return databases.data_dir() / "link-opener" / "runs"


def on_railway() -> bool:
    return any(os.environ.get(k) for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME",
                                           "RAILWAY_PROJECT_ID"))


def unavailable_reason() -> Optional[str]:
    """Why this server can't start a run itself (None = it can)."""
    if not TOOL.exists():
        return f"the link-opener script is missing ({TOOL_DISPLAY})"
    if on_railway():
        return ("this Nest runs on Railway, which has no Chrome to drive. Run the harvest from your "
                "local Nest, or with the command below on your own computer")
    if not any(Path(p).exists() for p in tool().CHROME_PATHS):
        return "Google Chrome was not found on this computer"
    return None


# --------------------------------------------------------------------------- #
#  The request                                                                  #
# --------------------------------------------------------------------------- #
def _number(value, kind=float):
    try:
        return kind(str(value).strip()) if str(value or "").strip() != "" else None
    except ValueError:
        return None


def settings_from(form) -> tuple[dict, list[str]]:
    """The form (or query string) as a validated request, plus the problems to show."""
    t = tool()
    get = form.get
    errors = []
    s = {
        "borough": (get("borough") or "").strip().lower(),
        "neighborhoods": (get("neighborhoods") or "").strip(),
        "min_rent": _number(get("min_rent"), int),
        "max_rent": _number(get("max_rent"), int),
        "max_beds": _number(get("max_beds"), int),
        "search_urls": [u.strip() for u in (get("search_urls") or "").splitlines() if u.strip()],
        "profile": (get("profile") or "auto").strip() or "auto",
        "dwell": _number(get("dwell")) or t.DEFAULT_DWELL,
        "batch": _number(get("batch"), int) or t.MAX_BATCH,
        "skip_days": _number(get("skip_days")),
        "mode": (get("mode") or "").strip().lower(),
        "queue": str(get("queue") or "").lower() in ("1", "on", "true", "yes"),
        "skip_neighborhoods": ", ".join(n.strip() for n in (get("skip_neighborhoods") or "").split(",")
                                        if n.strip()),
    }
    if s["mode"] not in dict(MODES):
        # an older form (or a hand-written query) says search_only=1
        legacy = str(get("search_only") or "").lower() in ("1", "on", "true", "yes")
        s["mode"] = "search" if legacy else "full"
    if s["skip_days"] is None:
        s["skip_days"] = DEFAULTS["skip_days"]
    bad = [u for u in s["search_urls"] if not u.startswith("https://streeteasy.com/for-rent/")]
    if bad:
        errors.append("a pasted search URL must start with https://streeteasy.com/for-rent/")
    if (s["mode"] != "listings" and not s["search_urls"] and not s["neighborhoods"]
            and s["borough"] not in dict(BOROUGHS)):
        errors.append("choose a borough or name a neighborhood")
    for key in ("min_rent", "max_rent"):
        if s[key] is not None and s[key] <= 0:
            errors.append("rents must be positive numbers")
            break
    if s["min_rent"] and s["max_rent"] and s["min_rent"] > s["max_rent"]:
        errors.append("the minimum rent is above the maximum")
    if s["max_beds"] is not None and not 0 <= s["max_beds"] <= 6:
        errors.append("bedrooms must be between 0 (studio) and 6")
    if s["skip_days"] < 0:
        errors.append("the skip window can't be negative")
    s["dwell"] = t.clamp_dwell(s["dwell"])
    s["batch"] = t.clamp_batch(s["batch"])
    return s, errors


def areas_of(s: dict) -> list[str]:
    hoods = tool().split_areas([s.get("neighborhoods") or ""])
    if hoods:
        return hoods
    if s.get("borough") == "all":
        return list(FIVE_BOROUGHS)
    if s.get("borough") == "nyc+nj":
        return FIVE_BOROUGHS + [NEW_JERSEY]
    return [s["borough"]] if s.get("borough") else []


def search_urls(s: dict) -> list[str]:
    if s.get("mode") == "listings":
        return []
    if s.get("search_urls"):
        return list(s["search_urls"])
    return [tool().build_search_url(a, s.get("min_rent"), s.get("max_rent"), s.get("max_beds"))
            for a in areas_of(s)]


def command(s: dict, *, status_file=None, out=None, db_path=None, python=None) -> list:
    """The script's command line for this request."""
    cmd = [python or sys.executable, "-u", str(TOOL), "harvest"]
    if s.get("mode") == "listings":
        cmd += ["--listings-only"]
    elif s.get("search_urls"):
        cmd += list(s["search_urls"])
    else:
        for area in areas_of(s):
            cmd += ["--area", area]
    for flag, key in (("--min-rent", "min_rent"), ("--max-rent", "max_rent"), ("--max-beds", "max_beds")):
        if s.get(key) is not None:
            cmd += [flag, f"{s[key]:g}" if isinstance(s[key], float) else str(s[key])]
    cmd += ["--batch", str(s["batch"]), "--dwell", f"{s['dwell']:g}", "--skip-days", f"{s['skip_days']:g}",
            "--profile", s.get("profile") or "auto"]
    if s.get("mode") == "search":
        cmd += ["--search-only"]
    if s.get("queue"):
        cmd += ["--queue"]
    if s.get("skip_neighborhoods"):
        cmd += ["--skip-neighborhoods", s["skip_neighborhoods"]]
    if db_path:
        cmd += ["--db-path", str(db_path)]
    if status_file:
        cmd += ["--status-file", str(status_file)]
    if out:
        cmd += ["--out", str(out)]
    return cmd


def command_text(s: dict) -> str:
    """The same command, to copy into a terminal opened in the repository folder."""
    parts = command(s, python="python")
    parts[2] = TOOL_DISPLAY
    return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)


# --------------------------------------------------------------------------- #
#  Runs                                                                         #
# --------------------------------------------------------------------------- #
def _paths(run_id: str) -> dict:
    d = runs_dir()
    return {"meta": d / f"{run_id}.json", "status": d / f"{run_id}.status.json",
            "log": d / f"{run_id}.log", "list": d / f"{run_id}.list.txt"}


def _read_json(path: Path) -> dict:
    # The script replaces its status file while this reads it; on Windows a read can land in that
    # instant and fail, so try a few times before reporting "nothing yet".
    for attempt in range(4):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            time.sleep(0.05 * (attempt + 1))
    return {}


def _tail(path: Path, n: int = LOG_TAIL) -> list:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


def running() -> bool:
    with _lock:
        return bool(_run and _run["proc"].poll() is None)


def start(s: dict) -> tuple[bool, str]:
    """Start a run for this request. (ok, run id) or (False, why not)."""
    global _run
    reason = unavailable_reason()
    if reason:
        return False, reason
    with _lock:
        if _run and _run["proc"].poll() is None:
            return False, "a harvest is already running; stop it first"
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        paths = _paths(run_id)
        paths["meta"].parent.mkdir(parents=True, exist_ok=True)
        cmd = command(s, status_file=paths["status"], out=paths["list"], db_path=databases.active_path())
        meta = {"id": run_id, "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "settings": s, "searches": search_urls(s), "dataset": databases.current_label()}
        paths["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        with open(paths["log"], "w", encoding="utf-8") as log:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(BASE_DIR),
                                    creationflags=flags, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        _run = {"id": run_id, "proc": proc, "paths": paths}
    return True, run_id


def stop() -> tuple[bool, str]:
    """End the running harvest. The controller tab notices and closes the viewer tab itself."""
    with _lock:
        if not (_run and _run["proc"].poll() is None):
            return False, "no harvest is running"
        _run["proc"].terminate()
        meta = _read_json(_run["paths"]["meta"])
        meta["stopped_from_nest"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _run["paths"]["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return True, _run["id"]


def _summary(run_id: str, alive: bool) -> dict:
    paths = _paths(run_id)
    meta, st = _read_json(paths["meta"]), _read_json(paths["status"])
    phase = st.get("phase") or "starting"
    if not alive and phase not in ("done", "stopped"):
        phase = "stopped"
        st.setdefault("result", "stopped from Nest" if meta.get("stopped_from_nest")
                      else "the run ended without a final report")
    return {
        "id": run_id, "alive": alive, "phase": phase, "waiting": bool(st.get("waiting")) and alive,
        "button": st.get("button"), "message": st.get("message"), "current": st.get("current"),
        "search_pages": st.get("search_pages", 0), "found": st.get("found", 0),
        "matches": st.get("matches"), "todo": st.get("todo"), "done": st.get("done", 0),
        "captured": st.get("captured", 0), "misses": st.get("misses", 0), "result": st.get("result"),
        "started": meta.get("started"), "dataset": meta.get("dataset"),
        "searches": meta.get("searches") or [], "settings": meta.get("settings") or {},
    }


def status() -> dict:
    """The run this server started (or else the most recent one on disk), for the page's poll."""
    with _lock:
        current = _run
        alive = bool(current and current["proc"].poll() is None)
    if current:
        out = _summary(current["id"], alive)
        out["log"] = _tail(current["paths"]["log"])
        return out
    past = history(1)
    if past:
        out = dict(past[0])
        out["log"] = _tail(_paths(out["id"])["log"])
        return out
    return {"id": None, "alive": False, "phase": "none", "log": []}


def history(limit: int = 8) -> list:
    d = runs_dir()
    if not d.exists():
        return []
    with _lock:
        live_id = _run["id"] if (_run and _run["proc"].poll() is None) else None
    ids = sorted((p.name[:-len(".json")] for p in d.glob("*.json")
                  if not p.name.endswith(".status.json")), reverse=True)
    return [_summary(i, i == live_id) for i in ids[:limit]]


def last_settings() -> dict:
    """The newest run's request (to prefill the form), else the defaults."""
    past = history(1)
    s = dict(DEFAULTS)
    if past and past[0].get("settings"):
        old = past[0]["settings"]
        s.update({k: v for k, v in old.items() if k in DEFAULTS})
        if "mode" not in old and old.get("search_only"):
            s["mode"] = "search"
    return s


def neighborhoods() -> list:
    """Neighborhood names already in the active dataset, for the form's suggestions."""
    try:
        conn = databases.open_readonly(databases.active_path())
        try:
            rows = conn.execute("SELECT DISTINCT neighborhood FROM listings WHERE neighborhood IS NOT NULL "
                                "AND TRIM(neighborhood) <> '' ORDER BY neighborhood").fetchall()
        finally:
            conn.close()
        return [r[0] for r in rows]
    except Exception:
        return []


def profiles() -> list:
    try:
        return tool().chrome_profiles()
    except Exception:
        return []


def page_context() -> dict:
    t = tool() if TOOL.exists() else None
    s = last_settings()
    return {
        "hv_settings": s, "hv_boroughs": BOROUGHS, "hv_beds": BEDS_CHOICES, "hv_modes": MODES,
        "hv_profiles": profiles(), "hv_neighborhoods": neighborhoods(),
        "hv_unavailable": unavailable_reason(), "hv_status": status(), "hv_history": history(),
        "hv_urls": search_urls(s) if t else [], "hv_command": command_text(s) if t else "",
        "hv_min_dwell": t.MIN_DWELL if t else 5, "hv_max_batch": t.MAX_BATCH if t else 5,
        "hv_queue_cap": t.QUEUE_CAP if t else 600,
        "hv_dataset": databases.current_label(),
    }
