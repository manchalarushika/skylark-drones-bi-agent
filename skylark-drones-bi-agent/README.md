# Skylark Drones BI Agent

A conversational **AI Business Intelligence Agent** for founders and executives. It answers natural-language business questions using **live monday.com data** from two boards (Deals and Work Orders), computes all metrics deterministically in Python, and uses an LLM only to phrase founder-friendly narratives.

> **monday.com is strictly READ-ONLY.** The application only issues GraphQL *queries* — it never creates, updates, or deletes any board data. Board data is never hardcoded; it is always fetched live.

---

## Table of contents
- [Project overview](#project-overview)
- [Problem statement](#problem-statement)
- [Architecture](#architecture)
- [Technology choices](#technology-choices)
- [monday.com integration](#mondaycom-integration)
- [Environment variables](#environment-variables)
- [Run locally](#run-locally)
- [Example questions](#example-questions)
- [Data normalization strategy](#data-normalization-strategy)
- [Error handling](#error-handling)
- [Testing](#testing)
- [Deployment](#deployment)
- [Security considerations](#security-considerations)
- [Limitations](#limitations)
- [Future improvements](#future-improvements)

---

## Project overview

Founders spend time manually pulling data from monday.com, cleaning inconsistent formats, and stitching insights across boards. This agent collapses that into a single chat box: ask *"How is our pipeline looking?"* or *"Which work orders are delayed?"* and get a clear conclusion, the key numbers, a short explanation, relevant caveats, and a useful insight — backed by the live boards.

## Problem statement

Business data is messy and spread across boards. Someone must interpret a founder's question, find the relevant data across Work Orders and Deals, clean it, and produce meaningful insight for each ad-hoc query. This agent automates that interpretation → retrieval → cleaning → analysis → explanation loop.

## Architecture

```
User
 │
 ▼
React + Vite conversational UI  ── KPI cards · tables · charts · loading/error states
 │  (HTTPS, JSON)
 ▼
FastAPI backend
 │
 ▼
Agent layer  ── deterministic intent classification
 │
 ▼
monday.com API client  ── GraphQL v2, read-only, pagination + cache
 │
 ▼
Data normalizer  ── fuzzy column matching · date/money parsing · status vocab · caveats
 │
 ▼
Deterministic analytics (pandas)  ── all numbers computed here
 │
 ▼
LLM narration  ── phrases founder-friendly answer around PRE-COMPUTED facts only
 │
 ▼
Structured response  ── answer + KPIs + table + chart + caveats
```

Key principle: **numbers are computed in Python, never by the LLM.** The LLM receives a small JSON of pre-computed facts (not raw records) and only writes the prose. If the LLM key is absent or the call fails, a deterministic template narrative is used, so the app always works end-to-end.

## Technology choices

| Layer | Choice | Why |
|---|---|---|
| Frontend | React + Vite | Fast dev/build, modern, trivial to host on Vercel/Netlify |
| Charts | Recharts | Lightweight, declarative |
| Backend | Python + FastAPI | Async, typed, auto OpenAPI docs at `/docs` |
| Data | pandas | Robust cleaning + aggregation of messy tabular data |
| AI | Anthropic or OpenAI (configurable) | Provider-agnostic; key stays server-side only |
| monday.com | GraphQL v2 API | Official read path with pagination |

## monday.com integration

- Uses the GraphQL v2 endpoint (`https://api.monday.com/v2`).
- Authenticates via the `MONDAY_API_TOKEN` env var (a personal API token).
- Reads **columns + items** from both boards using `items_page` and follows the `cursor` for **pagination** (boards of any size).
- Results are cached in-memory for `CACHE_TTL_SECONDS` to limit API calls.
- **Read-only guarantee:** the client contains only query strings — no mutations.

### Getting a monday.com token
1. Log into monday.com.
2. Click your avatar → **Developers** → **My Access Tokens** (or Admin → API).
3. Copy the token into `MONDAY_API_TOKEN` in your `.env`.

### Board IDs
Configured via env vars, defaulting to the assignment boards:
- Deals: `5030964337`
- Work Orders: `5030965488`

## Environment variables

Backend (`.env` in project root, based on `.env.example`):

| Variable | Required | Description |
|---|---|---|
| `MONDAY_API_TOKEN` | yes | monday.com personal API token (read scope) |
| `DEALS_BOARD_ID` | no | defaults to `5030964337` |
| `WORK_ORDERS_BOARD_ID` | no | defaults to `5030965488` |
| `AI_PROVIDER` | no | `anthropic` (default) or `openai` |
| `AI_API_KEY` | no* | LLM key; without it, deterministic templates are used |
| `AI_MODEL` | no | provider-appropriate default chosen automatically |
| `CORS_ORIGINS` | no | comma-separated allowed origins |
| `CACHE_TTL_SECONDS` | no | board cache TTL (default 120) |

Frontend (`frontend/.env`):

| Variable | Description |
|---|---|
| `VITE_API_BASE_URL` | Base URL of the backend (e.g. `http://localhost:8000` or your hosted URL) |

> `*` The app runs without an AI key — it falls back to clean template answers. An AI key produces more natural narratives.

## Run locally

**Backend**
```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp ../.env.example ../.env        # then edit ../.env with your token(s)
# load env from project root:
export $(grep -v '^#' ../.env | xargs)   # or use python-dotenv (auto-loaded)
uvicorn app.main:app --reload --port 8000
```
Backend runs at `http://localhost:8000` (docs at `/docs`).

**Frontend**
```bash
cd frontend
npm install
cp .env.example .env              # set VITE_API_BASE_URL if backend isn't on localhost:8000
npm run dev
```
Frontend runs at `http://localhost:5173`.

## Example questions

- How is our pipeline looking?
- Which deals are at risk?
- What are our highest-value open deals?
- Which sectors have the strongest pipeline?
- Which work orders are delayed?
- What are our operational risks?
- Compare deals and work orders.
- Give me a leadership update.

## Data normalization strategy

Real-world messy data is handled without inventing values:

- **Fuzzy column matching** — headers like `Deal Value`, `Amount`, `Revenue` all map to a canonical `value` field, so inconsistent naming across boards is tolerated.
- **Dates** — many formats parsed (`2024-03-15`, `15/03/2024`, `March 15, 2024`, …). Unparseable/missing → `NaT` (flagged, never guessed).
- **Money** — strips `$`, commas, and expands `1.2M` / `500k`. Missing → `None`.
- **Status vocabulary** — deal stages normalized to `open/won/lost/unknown`; work-order statuses to `completed/ongoing/not_started/unknown` (with careful ordering so "Not Started" isn't mistaken for "Started").
- **Text** — trimmed, collapsed whitespace, title-cased for grouping (`energy` + `ENERGY` → `Energy`).
- **Caveats** — the normalizer emits data-quality notes (e.g. "33% of deals are missing a value") that the UI surfaces so leaders know the confidence of each answer.

## Error handling

Handled gracefully, never leaking secrets or stack traces:
- Missing API token → clear config message.
- Invalid credentials (401) / rate limit (429) / server (5xx) / timeouts → user-safe messages.
- Board not found / empty boards / missing columns / missing values / invalid dates → analysis proceeds with caveats.
- AI API failure/timeout → deterministic template narrative.
- Invalid or ambiguous queries → the agent routes to the closest intent or asks for clarification.

## Testing

```bash
cd backend
pytest -q
```
Covers date/money parsing, status classification, normalization with missing values, empty boards, analytics (including delayed/at-risk), intent routing, and monday client error paths. Tests use synthetic messy data (no assignment CSV content hardcoded).

## Deployment

The app is designed for public hosting with no local setup required.

**Backend → Render (or Railway)**
1. Push the repo to GitHub.
2. New **Web Service** → point at the repo, root = `backend/`.
3. Build: `pip install -r requirements.txt`
4. Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
5. Add env vars: `MONDAY_API_TOKEN`, `AI_PROVIDER`, `AI_API_KEY`, and `CORS_ORIGINS` (set to your frontend URL).

**Frontend → Vercel (or Netlify)**
1. New project → repo, root = `frontend/`.
2. Build: `npm run build`, output dir: `dist`.
3. Env var: `VITE_API_BASE_URL` = your Render backend URL.
4. Deploy → you get a public URL.

Set the backend `CORS_ORIGINS` to include the deployed frontend origin.

## Security considerations

- Secrets live only in `.env` (git-ignored); `.env.example` never contains real keys.
- No API keys in frontend code — the LLM and monday calls happen server-side.
- monday.com operations are **read-only**.
- Backend validates inputs (length-bounded chat messages via pydantic).
- No arbitrary code execution from user prompts — prompts only select among fixed analytics; the LLM only phrases pre-computed facts.

## Limitations

- Insight quality depends on board completeness; missing fields reduce confidence (surfaced as caveats).
- Column mapping is heuristic; very unusual header names may need alias tuning in `data_normalizer.py`.
- In-memory cache is per-process (fine for a single instance; use Redis for multi-instance).
- The LLM narration is optional and stylistic; correctness comes from the deterministic layer.

## Future improvements

- Redis-backed cache and rate limiting.
- Richer time-series/quarter-over-quarter analytics.
- Board-schema auto-discovery UI to confirm column mappings.
- Auth on the hosted app; per-user monday tokens.
- Streaming responses and downloadable PDF leadership briefs.
