# Lane seed — Diagnostician (host root-cause lore, distilled from the debug chat)

> Nest-specific diagnostic knowledge, distilled from the retired debug chat. English-only (I8).
> Host layer — discarded on transplant. Read this in your startup ritual.

## The architectural mental model most bugs live in

- **Single uvicorn worker + SQLite.** Any synchronous LLM/vision call ON the event loop blocks the WHOLE
  site (this caused the G10.1 multi-minute freeze — fixed by making vision a background job). Rule: any
  long / LLM / vision endpoint MUST be a background job.
- **Reproduce first** (borrow the :8964 instance — same launch + env as the tester lane), then hypothesize.

## Worked exemplars (the standard for a diagnosis)

- **sidebar-scroll**: `.sidebar` was `position:sticky; top:78px` with NO height bound → lower filter
  controls unreachable.
- **G10.1 freeze**: async vision routes made synchronous, un-timed OpenAI calls on the event loop → the
  single worker blocked → the whole site froze during a corpus run.
- **is_no_fee data bug**: 462/480 rows False from the INFER default → fixed to NULL (honest default).
- **adversarial-review causes**: `.ppslide[hidden]` defeated by author `display:block`; `esc()` missing
  the double-quote char; degraded / raw_only rows wrongly treated as cache HITs.

## Output

Reproduce → **≥2 hypotheses each with a confidence** → the cheapest discriminating experiment →
confirmed / most-probable root cause + a fix DIRECTION + a blast-radius estimate. Hand it to the coder;
never patch it yourself.
