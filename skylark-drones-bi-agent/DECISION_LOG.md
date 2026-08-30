# Decision Log — Skylark Drones BI Agent

## Key assumptions
- The two boards were imported from the assignment CSVs with reasonable column types; exact headers are unknown, so the normalizer uses **fuzzy column matching** against alias lists rather than fixed names.
- "Deals" carries a value/amount, a stage/status, a sector, an owner, and optionally dates/probability. "Work Orders" carries a status, customer, and optionally start/end dates and owner. Where a field is absent, the agent degrades gracefully and says so.
- A **personal monday.com API token** with read access is available and provided via env var.
- Board IDs default to the assignment values (`5030964337`, `5030965488`) but remain env-configurable.
- "This quarter", "at risk", "stuck", etc. are interpreted with transparent, documented heuristics rather than asking the user each time (the assignment rewards handling ambiguity).

## Architecture decisions
- **Deterministic analytics, LLM only for narration.** All numbers are computed in pandas. The LLM receives a compact JSON of pre-computed facts (never raw records) and only writes prose. This prevents hallucinated figures and keeps token usage low.
- **Graceful LLM fallback.** If `AI_API_KEY` is missing or the call fails, template-based narratives are produced, so the hosted prototype always works.
- **Thin agent, clear layers:** `monday_client` (I/O) → `data_normalizer` (clean) → `analytics` (compute) → `agent` (route + narrate) → `main` (API). Each is independently testable.
- **Intent routing is rule-based**, not LLM-based, for determinism, speed, and zero cost. Specific intents (delayed, at-risk, leadership, compare) are prioritized over the broad work-orders bucket on ties.

## Technology choices
- **FastAPI** for typed, async endpoints and auto docs.
- **React + Vite** for a fast, cleanly hostable UI (Vercel/Netlify).
- **pandas** for robust cleaning/aggregation of messy tabular data.
- **Provider-agnostic AI** (Anthropic or OpenAI via one env var) to avoid lock-in.

## monday.com API approach
- GraphQL v2 with `items_page` + `cursor` pagination to read boards of any size.
- **Read-only by construction:** the client issues only queries; there are no mutation strings anywhere.
- In-memory cache (TTL configurable) reduces repeated API calls during a session.
- Errors mapped to user-safe messages (401 auth, 429 rate limit, 5xx, timeout, board-not-found) with no token or stack-trace leakage.

## Data normalization approach
- Canonical fields mapped from many header aliases (e.g. value ← amount/revenue/deal size).
- Multi-format date parsing; unparseable/missing → `NaT`, **never guessed**.
- Money parsing strips symbols/commas and expands `1.2M`/`500k`.
- Status vocabularies normalized (deals → open/won/lost/unknown; WOs → completed/ongoing/not_started/unknown), with ordering care so "Not Started" ≠ "Started".
- The normalizer emits **data-quality caveats** (missing-value %, unknown-status %, missing dates) that the UI shows with every answer. **Missing information is never invented.**

## AI approach
- System prompt constrains the model to the supplied facts, forbids inventing/recomputing numbers, caps length, and instructs it to note caveats. Only a small facts JSON is sent — not raw board rows.

## Trade-offs
- **Rule-based intent** vs. LLM routing: less flexible phrasing coverage, but deterministic, fast, free, and predictable — the right call for a founder tool where wrong numbers are unacceptable.
- **In-memory cache** vs. Redis: simplest for a single hosted instance; noted as a future upgrade for scale.
- **Heuristic column matching** vs. a manual mapping UI: zero-config and resilient to unknown headers, at the cost of occasional mismatches on very unusual names.
- **Optional LLM**: guarantees a working demo without a key, at the cost of less fluent prose in that mode.

## Missing-data handling
- Nulls stay null; percentages of missingness are computed and surfaced.
- Metrics that can't be supported by present columns are reported as unavailable rather than approximated silently.
- At-risk/delayed detection only fires on evidence actually present (probability, dates), so absence of a signal never fabricates a risk.

## Interpretation of "leadership updates"
I interpreted a **leadership update** as a concise, board-ready executive briefing a founder could read in under a minute, assembled entirely from deterministic metrics across both boards. It contains: (1) **Business snapshot** (deal counts, open pipeline value, won value, work-order volume, completion rate); (2) **Pipeline highlights** (top sectors by open value, top open deals); (3) **Operational highlights** (ongoing vs completed, delays); (4) **Major risks** (at-risk deals, overdue work orders); (5) **Opportunities**; and (6) **Recommended actions** derived from the top deal, most overdue work, and at-risk items. Every figure is computed in `analytics.leadership_update`; the LLM (if present) only phrases it. Data-quality caveats accompany the update so leaders know its confidence.

## Limitations
- Insight quality tracks board completeness.
- Column mapping is heuristic and may need alias tuning for unusual headers.
- Single-process cache; no per-user auth on the hosted demo.

## What I'd do with more time
- Redis cache + rate limiting and multi-instance readiness.
- A schema-confirmation step so users can verify/adjust column mappings.
- Quarter-over-quarter and cohort/time-series analytics; charts for trends.
- Streaming responses, downloadable PDF leadership briefs, and saved query history.
- Auth and per-workspace monday tokens for real multi-tenant use.
