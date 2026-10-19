"""Opt-in raw capture archive.

When ``NEST_CAPTURE_ARCHIVE_DIR`` names a folder, every page POSTed to ``/capture`` is also kept
whole there — ``{url, title, kind, html, captured_at, dataset}``, one JSON file per capture. That is
the raw payload DATA_COLLECTION_NORTH_STAR §1.2 and §7 ask to retain, and it is what lets a local
harvest be replayed into another Nest (the hub) through that Nest's own ``/capture``
(``tools/link-opener/open_links.py replay``), so the receiving Nest ingests it with its own code
and ids. Off unless the variable is set; saving never breaks a capture.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ENV = "NEST_CAPTURE_ARCHIVE_DIR"
log = logging.getLogger(__name__)


def folder() -> Optional[Path]:
    value = (os.environ.get(ENV) or "").strip()
    return Path(value) if value else None


def save(url: str, title: str, kind: str, html: str, dataset: Optional[str] = None) -> Optional[Path]:
    """Keep one capture whole. Returns the file written, or None (archive off, or it failed)."""
    root = folder()
    if root is None or not html:
        return None
    try:
        root.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        digest = hashlib.sha1(f"{url}\n{html}".encode("utf-8", "replace")).hexdigest()[:12]
        path = root / f"{now:%Y%m%d-%H%M%S}-{digest}.json"
        payload = {"url": url, "title": title or "", "kind": kind or "auto", "html": html,
                   "captured_at": now.isoformat(timespec="seconds"), "dataset": dataset}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path
    except Exception:                       # the capture itself already succeeded; never undo it
        log.exception("capture archive: could not save %s", url)
        return None
