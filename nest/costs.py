"""G12 — API usage & spend estimation (Track B).

One place that turns recorded token/call usage into an ESTIMATED dollar figure and
writes it to the append-only ``api_usage`` ledger. Two honesty rules (I2):

- **Every figure is an ESTIMATE** — usage x a published-price table, NEVER the
  provider's real bill. The dashboard labels it so everywhere.
- **Prices live in ONE place** (``PRICING``), stamped with a version + "updated" date, and
  are overridable from the settings table (``pricing_overrides``) so a price change is a
  one-liner. Because raw tokens/calls are stored, the dashboard can RE-PRICE history from
  the current table without rewriting the past (I6 append-only).

The ledger is written at RESPONSE time (real usage), complementing the existing
send-time ``decision_log`` audit (I3). A reply that comes back is recorded with its real
usage even when the caller then cannot use it (a reply that is not JSON). A text-LLM request
that raises before any reply (timeout, network, API error) is recorded too (G18), with zero
tokens and ``status='failed'``: its cost is unknown and is never invented. Vision and Google
calls are recorded only when a reply comes back.
"""
from __future__ import annotations

from .models import DecisionLog, utcnow_iso

# --- the price table (ESTIMATE — edit here or override via the `pricing_overrides` setting) ---
# USD per 1K tokens (OpenAI bills image tiles as INPUT tokens, so tokens_in already covers
# vision images — token x price is a faithful vision estimate). Google is $/call per endpoint.
# These are best-effort published estimates; correct them here or in settings and RE-PRICE.
PRICING = {
    "version": "2026-07-07",
    "updated": "2026-07-07",
    "note": "Estimates from published list prices; not the provider's actual bill. Edit in one place.",
    "openai": {
        "gpt-5":       {"in_per_1k": 0.00125, "out_per_1k": 0.010},
        "gpt-5-mini":  {"in_per_1k": 0.00025, "out_per_1k": 0.002},
        "_default":    {"in_per_1k": 0.00125, "out_per_1k": 0.010},
    },
    "google": {
        "geocode":    0.005,
        "matrix":     0.005,
        "directions": 0.005,
        "_default":   0.005,
    },
}


def get_pricing(settings=None):
    """PRICING merged with any ``pricing_overrides`` from settings (one-place edit)."""
    if not settings:
        return PRICING
    override = settings.get("pricing_overrides")
    if not isinstance(override, dict):
        return PRICING
    merged = {**PRICING, **override}
    for k in ("openai", "google"):
        if isinstance(override.get(k), dict):
            merged[k] = {**PRICING[k], **override[k]}
    return merged


def estimate_cost(provider, model, tokens_in=0, tokens_out=0, images=0, google_calls=0, pricing=None):
    """USD estimate for one call. OpenAI = tokens x per-1k rate; Google = $/call. Never raises."""
    p = pricing or PRICING
    try:
        if provider == "openai":
            rates = p["openai"].get(model) or p["openai"]["_default"]
            return round((tokens_in or 0) / 1000.0 * rates["in_per_1k"]
                         + (tokens_out or 0) / 1000.0 * rates["out_per_1k"], 6)
        if provider == "google":
            return round((google_calls or 0) * p["google"].get(model or "_default", p["google"]["_default"]), 6)
    except Exception:
        return 0.0
    return 0.0


def record_usage(repo, *, provider, step, model="", tokens_in=0, tokens_out=0, images=0,
                 google_calls=0, purpose="", listing_id=None, decision_log_id=None,
                 status="ok", settings=None):
    """Write one append-only ``api_usage`` row with an estimated cost. Best-effort — a
    monitoring write must never break the call it measures (swallows its own errors)."""
    if repo is None:
        return None
    try:
        pricing = get_pricing(settings if settings is not None else repo.get_settings())
        cost = estimate_cost(provider, model, tokens_in, tokens_out, images, google_calls, pricing)
        conn = repo._conn()
        try:
            cur = conn.execute(
                "INSERT INTO api_usage (provider, step, model, tokens_in, tokens_out, images, "
                "google_calls, estimated_cost, pricing_version, status, purpose, listing_id, "
                "decision_log_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (provider, step, model or "", int(tokens_in or 0), int(tokens_out or 0),
                 int(images or 0), int(google_calls or 0), cost, pricing.get("version", ""),
                 status, purpose, listing_id, decision_log_id, utcnow_iso()))
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()
    except Exception:
        return None


def usage_from_openai(resp):
    """(tokens_in, tokens_out) from an OpenAI response's usage. ``completion_tokens`` already
    includes the reasoning tokens (``completion_tokens_details`` only breaks them out), so the
    output count is not an undercount. (0,0) if absent."""
    u = getattr(resp, "usage", None)
    if u is None:
        return (0, 0)
    tin = getattr(u, "prompt_tokens", 0) or 0
    tout = getattr(u, "completion_tokens", 0) or 0
    return (int(tin), int(tout))


def dashboard(conn, settings=None):
    """Aggregate the ledger for /develop/costs. Totals + by provider/step/day + counts +
    tokens + an unpriced counter. All labelled 'estimated' in the template (I2)."""
    def rows(sql, args=()):
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    total = conn.execute("SELECT COALESCE(SUM(estimated_cost),0) c, COUNT(*) n, "
                         "COALESCE(SUM(tokens_in),0) ti, COALESCE(SUM(tokens_out),0) to_ "
                         "FROM api_usage").fetchone()
    return {
        "pricing": get_pricing(settings),
        "total_cost": round(total["c"], 4),
        "total_calls": total["n"],
        "tokens_in": total["ti"],
        "tokens_out": total["to_"],
        "unpriced": conn.execute("SELECT COUNT(*) FROM api_usage WHERE estimated_cost = 0 "
                                 "AND status='ok'").fetchone()[0],
        "errors": conn.execute("SELECT COUNT(*) FROM api_usage WHERE status='error'").fetchone()[0],
        # G18: requests that raised before any reply (zero tokens; cost unknown, not estimated)
        "failed": conn.execute("SELECT COUNT(*) FROM api_usage WHERE status='failed'").fetchone()[0],
        "by_provider": rows("SELECT provider, COUNT(*) calls, ROUND(SUM(estimated_cost),4) cost "
                            "FROM api_usage GROUP BY provider ORDER BY cost DESC"),
        "by_step": rows("SELECT step, model, COUNT(*) calls, SUM(tokens_in) ti, SUM(tokens_out) tout, "
                        "ROUND(SUM(estimated_cost),4) cost FROM api_usage GROUP BY step, model ORDER BY cost DESC"),
        "by_day": rows("SELECT substr(created_at,1,10) day, COUNT(*) calls, ROUND(SUM(estimated_cost),4) cost "
                       "FROM api_usage GROUP BY day ORDER BY day DESC LIMIT 30"),
    }


def reprice(repo):
    """Recompute every row's estimated_cost from its stored raw usage x the CURRENT price
    table (a price change never rewrites the tokens — only the estimate). Returns the count."""
    settings = repo.get_settings()
    pricing = get_pricing(settings)
    conn = repo._conn()
    try:
        n = 0
        for r in conn.execute("SELECT id, provider, model, tokens_in, tokens_out, images, google_calls "
                              "FROM api_usage").fetchall():
            cost = estimate_cost(r["provider"], r["model"], r["tokens_in"], r["tokens_out"],
                                 r["images"], r["google_calls"], pricing)
            conn.execute("UPDATE api_usage SET estimated_cost=?, pricing_version=? WHERE id=?",
                         (cost, pricing.get("version", ""), r["id"]))
            n += 1
        conn.commit()
        return n
    finally:
        conn.close()
