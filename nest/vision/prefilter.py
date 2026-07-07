"""G12 cost-controlled vision pre-filter (Track A).

The tournament's verified lesson: on this corpus StreetEasy photos are genuinely
DISTINCT rooms/angles (a 28-photo listing had zero near-duplicates; min pairwise
Hamming 23), so any aggressive photo-drop buys cost by discarding a distinct space —
losing coverage. So the pre-filter drops almost nothing and the real cost lever is the
MODEL (gpt-5-mini) + the image-hash cache. This module:

- **Drops only what is provably safe:** byte-identical re-uploads (same content-hash).
  Perceptual near-dedup (tiny Hamming) is opt-in and OFF by default (it fires ~0% here).
- **Caps at K per listing SOFTLY** via farthest-point sampling (keep the K most visually
  DIFFERENT), so if a cap must bite (a photo-rich listing) the KEPT set is maximally
  diverse and every drop is the most-redundant one — and it is DEFERRED, never forbidden:
  each skip is logged with a reason + the kept photo it was nearest to, and "analyze
  remaining" re-runs the full set. The listing profile records "analyzed K of N".
- **Coverage guard:** an undecodable photo (no hash) is NEVER dropped; a listing never
  goes below its one photo.

Honesty (I2): the pre-filter saves cost, it does not hide information — thinness is
visible (K of N), reversible (deferred), and it never claims dedup savings it did not make.
"""
from __future__ import annotations

import io
import os
import urllib.request

from ..models import utcnow_iso

DEFAULT_K = 8
PERCEPTUAL_T = 6            # opt-in near-dedup Hamming threshold (« the ~23 distinct-room gap)


def hamming(a, b):
    return bin(a ^ b).count("1")


def _read_bytes(image_ref):
    """Bytes for a local path (preferred) or a CDN url. None on failure."""
    if not image_ref:
        return None
    try:
        if os.path.exists(image_ref):
            with open(image_ref, "rb") as f:
                return f.read()
        if str(image_ref).startswith("http"):
            with urllib.request.urlopen(image_ref, timeout=15) as r:
                return r.read()
    except Exception:
        return None
    return None


def _dhash_from_gray(img):
    small = img.resize((9, 8))
    px = list(small.getdata())
    bits, w = 0, 9
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (1 if px[r * w + c] < px[r * w + c + 1] else 0)
    return bits


def phash_signals(image_ref):
    """(dhash, gray_std, min_dim, white_frac) for one image, decoded once. dhash=None when
    undecodable (Pillow missing / bad bytes) — the caller then NEVER drops that photo."""
    data = _read_bytes(image_ref)
    if data is None:
        return {"dhash": None, "gray_std": None, "min_dim": None, "white_frac": None}
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data)).convert("L")
        w, h = img.size
        dh = _dhash_from_gray(img)
        small = img.resize((32, 32))
        px = list(small.getdata())
        n = len(px) or 1
        mean = sum(px) / n
        std = (sum((p - mean) ** 2 for p in px) / n) ** 0.5
        white = sum(1 for p in px if p >= 245) / n
        return {"dhash": dh, "gray_std": round(std, 2), "min_dim": min(w, h),
                "white_frac": round(white, 3)}
    except Exception:
        return {"dhash": None, "gray_std": None, "min_dim": None, "white_frac": None}


def get_or_compute_phash(conn, content_hash, image_ref):
    """Persisted perceptual signals keyed by the image content-hash (decode once ever).
    Falls back to an in-memory compute when there is no content_hash."""
    if content_hash:
        row = conn.execute("SELECT dhash, gray_std, min_dim, white_frac FROM media_phash "
                           "WHERE content_hash = ?", (content_hash,)).fetchone()
        if row is not None:
            return {"dhash": int(row["dhash"]) if row["dhash"] is not None else None,
                    "gray_std": row["gray_std"], "min_dim": row["min_dim"],
                    "white_frac": row["white_frac"]}
    sig = phash_signals(image_ref)
    if content_hash:
        # dhash is a 64-bit unsigned int -> store as TEXT (exceeds SQLite's signed INTEGER)
        conn.execute("INSERT OR IGNORE INTO media_phash (content_hash, dhash, gray_std, min_dim, "
                     "white_frac, created_at) VALUES (?,?,?,?,?,?)",
                     (content_hash, str(sig["dhash"]) if sig["dhash"] is not None else None,
                      sig["gray_std"], sig["min_dim"], sig["white_frac"], utcnow_iso()))
        conn.commit()
    return sig


def select(entries, k=DEFAULT_K, perceptual_dedup=False, t=PERCEPTUAL_T, low_info=False):
    """Choose which photos to analyze. ``entries`` = ordered list of dicts with
    ``media_id, content_hash, dhash, gray_std, min_dim, white_frac``. Returns
    ``(keep_ids, skipped)`` where skipped = [{media_id, reason, nearest_kept}]. Pure."""
    skipped = []
    # STAGE 1 — lossless byte-identical dedup (the only always-on drop).
    seen_hash, stage1 = {}, []
    for e in entries:
        ch = e.get("content_hash")
        if ch and ch in seen_hash:
            skipped.append({"media_id": e["media_id"], "reason": "byte_duplicate",
                            "nearest_kept": seen_hash[ch]})
            continue
        if ch:
            seen_hash[ch] = e["media_id"]
        stage1.append(e)

    # STAGE 1b — opt-in perceptual near-dedup (average-linkage; OFF by default).
    if perceptual_dedup:
        kept, stage1b = [], []
        for e in stage1:
            dh = e.get("dhash")
            if dh is not None:
                near = next((kk for kk in kept if kk.get("dhash") is not None
                             and hamming(dh, kk["dhash"]) <= t), None)
                if near is not None:
                    skipped.append({"media_id": e["media_id"], "reason": "perceptual_duplicate",
                                    "nearest_kept": near["media_id"]})
                    continue
            kept.append(e)
            stage1b.append(e)
        stage1 = stage1b

    # STAGE 1c — opt-in conservative low-info drop (OFF by default; when-in-doubt keep).
    if low_info:
        keep_li = []
        for e in stage1:
            md, gs, wf = e.get("min_dim"), e.get("gray_std"), e.get("white_frac")
            if (md is not None and md < 200) or (gs is not None and gs < 6) or \
               (wf is not None and wf > 0.92):
                skipped.append({"media_id": e["media_id"], "reason": "low_info", "nearest_kept": None})
            else:
                keep_li.append(e)
        stage1 = keep_li or stage1        # coverage guard: never empty a listing

    # STAGE 2 — soft cap at K via farthest-point sampling (keep the K most DIFFERENT).
    if len(stage1) <= k:
        return [e["media_id"] for e in stage1], skipped

    hashed = [e for e in stage1 if e.get("dhash") is not None]
    unhashed = [e for e in stage1 if e.get("dhash") is None]   # undecodable -> always keep (coverage guard)
    chosen = list(unhashed)
    remaining = k - len(chosen)                                # fill the rest via farthest-point
    if hashed and remaining > 0:
        chosen.append(hashed[0])                               # seed = hero (position 0)
        pool, remaining = hashed[1:], remaining - 1
        while remaining > 0 and pool:
            picked = [c for c in chosen if c.get("dhash") is not None]
            best, best_d = None, -1
            for e in pool:
                d = min(hamming(e["dhash"], c["dhash"]) for c in picked) if picked else 999
                if d > best_d:
                    best, best_d = e, d
            chosen.append(best)
            pool.remove(best)
            remaining -= 1
    chosen_ids = {c["media_id"] for c in chosen}
    for e in stage1:
        if e["media_id"] not in chosen_ids:                    # a deferred (never forbidden) drop
            picked = [c for c in chosen if c.get("dhash") is not None]
            nearest = (min(picked, key=lambda c: hamming(e["dhash"], c["dhash"]))
                       if (e.get("dhash") is not None and picked) else None)
            skipped.append({"media_id": e["media_id"], "reason": "over_cap_deferred",
                            "nearest_kept": nearest["media_id"] if nearest else None})
    keep_ids = [e["media_id"] for e in stage1 if e["media_id"] in chosen_ids]   # original order
    return keep_ids, skipped
