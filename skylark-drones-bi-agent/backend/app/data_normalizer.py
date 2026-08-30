"""Normalize messy monday.com board data into clean pandas DataFrames.

Design goals:
- Never invent data. Missing stays missing (NaN / None).
- Be tolerant of inconsistent column naming (fuzzy header matching).
- Parse many date formats; unparseable dates become NaT (flagged, not guessed).
- Standardize status/text casing without changing meaning.
- Track data-quality issues so the agent can surface caveats.
"""
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import pandas as pd

# Canonical field -> list of possible header aliases (lowercased, loose match).
DEAL_FIELD_ALIASES = {
    "deal_name": ["deal", "deal name", "name", "opportunity", "title"],
    "sector": ["sector", "industry", "vertical", "segment"],
    "value": ["value", "amount", "deal value", "revenue", "deal size", "price", "worth"],
    "stage": ["stage", "deal stage", "status", "pipeline stage"],
    "owner": ["owner", "sales owner", "account owner", "rep", "assigned", "salesperson"],
    "probability": ["probability", "close probability", "win probability", "confidence", "likelihood"],
    "close_date": ["close date", "expected close", "closing date", "close", "target date"],
    "created_date": ["created", "created date", "start date", "date created", "open date"],
    "customer": ["customer", "client", "company", "account", "organization"],
}

WORK_ORDER_FIELD_ALIASES = {
    "work_order": ["work order", "wo", "order", "work order id", "wo id", "project", "task", "name"],
    "customer": ["customer", "client", "company", "account", "organization"],
    "status": ["status", "state", "progress", "work status"],
    "start_date": ["start date", "start", "begin", "kickoff", "created"],
    "end_date": ["end date", "end", "completion date", "completed", "due date", "deadline", "finish"],
    "owner": ["owner", "assigned", "operator", "pilot", "team", "responsible"],
    "location": ["location", "site", "region", "area", "place"],
    "value": ["value", "amount", "cost", "price", "budget"],
}

# Status vocabulary normalization.
OPEN_DEAL_STAGES = {
    "lead", "qualified", "proposal", "negotiation", "open", "active",
    "contacted", "prospecting", "demo", "discovery", "quote sent", "pending",
}
WON_DEAL_STAGES = {"won", "closed won", "closed-won", "complete", "completed", "signed"}
LOST_DEAL_STAGES = {"lost", "closed lost", "closed-lost", "dead", "cancelled", "canceled", "declined"}

WO_COMPLETED = {"completed", "done", "complete", "closed", "finished", "delivered"}
WO_ONGOING = {"ongoing", "in progress", "in-progress", "active", "working", "started", "wip"}
WO_NOT_STARTED = {"not started", "not-started", "pending", "new", "open", "backlog", "to do", "todo"}


def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9 ]", " ", str(h).lower()).strip()


def _match_columns(columns: List[str], aliases: Dict[str, List[str]]) -> Dict[str, str]:
    """Map canonical field -> actual board column title (best match).

    Only headers present in `columns` are considered, and each is mapped at most
    once. Callers must still verify the chosen header exists as an actual key in
    the item rows before indexing (monday.com surfaces the item title as the
    top-level item name, not always as a column value)."""
    mapping: Dict[str, str] = {}
    norm_cols = {c: _norm_header(c) for c in columns}
    for field, opts in aliases.items():
        best = None
        best_score = 0
        for col, ncol in norm_cols.items():
            if col in mapping.values():
                continue
            for opt in opts:
                if ncol == opt:
                    score = 3
                elif ncol.startswith(opt) or opt in ncol.split():
                    score = 2
                elif opt in ncol:
                    score = 1
                else:
                    score = 0
                if score > best_score:
                    best_score, best = score, col
        if best is not None and best_score > 0:
            mapping[field] = best
    return mapping


def _series(df: pd.DataFrame, cmap: Dict[str, str], field: str, fn, default=None):
    """Safely fetch a mapped column from df, transform each value with `fn`, and
    return a Series aligned to df's index.

    Robust to the mapped header being absent from the actual rows (returns a
    Series of `default`), the field being unmapped, or the column being missing.
    This is the core fix for the KeyError: we never index df with a header that
    isn't an actual column."""
    col = cmap.get(field)
    if col is not None and col in df.columns:
        return df[col].map(fn)
    return pd.Series([default] * len(df), index=df.index)


def _name_series(df: pd.DataFrame, cmap: Dict[str, str], field: str) -> pd.Series:
    """Resolve the record's display name. Prefer a matched name column that
    actually exists in the rows; otherwise fall back to the monday.com item
    title (`__name`); otherwise None. Never raises if the header is absent."""
    col = cmap.get(field)
    if col is not None and col in df.columns:
        s = df[col].map(_clean_text)
        # If the matched column is entirely empty, fall back to the item title.
        if s.notna().any():
            return s
    if "__name" in df.columns:
        return df["__name"].map(_clean_text)
    return pd.Series([None] * len(df), index=df.index)


def parse_date(raw) -> Optional[pd.Timestamp]:
    """Parse a wide variety of date formats. Return NaT if unparseable/missing.
    Never guesses a date for empty input."""
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return pd.NaT
    s = str(raw).strip()
    if s == "" or s.lower() in {"n/a", "na", "none", "null", "-", "tbd", "unknown"}:
        return pd.NaT
    # Try common explicit formats first for determinism.
    fmts = [
        "%Y-%m-%d", "%d-%m-%Y", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d",
        "%b %d, %Y", "%d %b %Y", "%B %d, %Y", "%d %B %Y",
        "%m-%d-%Y", "%d.%m.%Y", "%Y.%m.%d", "%m/%d/%y", "%d/%m/%y",
    ]
    for f in fmts:
        try:
            return pd.Timestamp(datetime.strptime(s, f))
        except (ValueError, TypeError):
            continue
    # Fallback to pandas' flexible parser (dayfirst False by default).
    try:
        ts = pd.to_datetime(s, errors="coerce")
        return ts if pd.notna(ts) else pd.NaT
    except Exception:
        return pd.NaT


def parse_money(raw) -> Optional[float]:
    """Extract a numeric value from messy currency strings. None if missing."""
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    s = str(raw).strip()
    if s == "" or s.lower() in {"n/a", "na", "none", "null", "-", "tbd"}:
        return None
    # Handle suffixes like 1.2M / 500k.
    mult = 1.0
    low = s.lower()
    m = re.search(r"([\d,.\s]+)\s*([mk])\b", low)
    if m:
        num_part = m.group(1)
        mult = 1_000_000.0 if m.group(2) == "m" else 1_000.0
    else:
        num_part = s
    cleaned = re.sub(r"[^0-9.\-]", "", num_part.replace(",", ""))
    if cleaned in {"", "-", "."}:
        return None
    try:
        return float(cleaned) * mult
    except ValueError:
        return None


def _clean_text(raw) -> Optional[str]:
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    s = str(raw).strip()
    if s == "" or s.lower() in {"n/a", "na", "none", "null", "-"}:
        return None
    return re.sub(r"\s+", " ", s)


def _title(raw) -> Optional[str]:
    t = _clean_text(raw)
    return t.title() if t else None


def normalize_deals(board: Dict) -> Tuple[pd.DataFrame, List[str]]:
    """Return (clean DataFrame, list of data-quality caveats)."""
    items = board.get("items", [])
    columns = board.get("columns", [])
    caveats: List[str] = []
    if not items:
        return pd.DataFrame(), ["The Deals board returned no records."]

    cmap = _match_columns(columns, DEAL_FIELD_ALIASES)
    df = pd.DataFrame(items)

    # A field is "usable" only if its matched header is an actual column in the
    # rows. This drives both extraction and the data-quality caveats.
    def usable(field: str) -> bool:
        col = cmap.get(field)
        return col is not None and col in df.columns

    out = pd.DataFrame(index=df.index)
    out["deal_name"] = _name_series(df, cmap, "deal_name")
    out["sector"] = _series(df, cmap, "sector", _title)
    out["value"] = _series(df, cmap, "value", parse_money)
    out["stage_raw"] = _series(df, cmap, "stage", _clean_text)
    out["owner"] = _series(df, cmap, "owner", _title)
    out["probability"] = _series(df, cmap, "probability", _parse_pct)
    out["close_date"] = _series(df, cmap, "close_date", parse_date, default=pd.NaT)
    out["created_date"] = _series(df, cmap, "created_date", parse_date, default=pd.NaT)
    out["customer"] = _series(df, cmap, "customer", _title)

    out["stage_norm"] = out["stage_raw"].map(_classify_deal_stage)

    # Data-quality caveats (based on truly-usable columns).
    if not usable("value"):
        caveats.append("No recognizable deal-value column was found; revenue metrics are unavailable.")
    elif out["value"].isna().mean() > 0.3:
        caveats.append(
            f"{int(out['value'].isna().mean()*100)}% of deals are missing a value; revenue figures are partial."
        )
    if not usable("stage"):
        caveats.append("No deal-stage/status column detected; open vs closed classification is approximate.")
    unknown = (out["stage_norm"] == "unknown").mean() if len(out) else 0
    if unknown > 0.2:
        caveats.append(f"{int(unknown*100)}% of deals have an unrecognized stage and are treated as 'unknown'.")
    if usable("close_date") and out["close_date"].isna().mean() > 0.3:
        caveats.append("Many deals are missing a valid close date; time-based analysis is limited.")

    return out, caveats


def _parse_pct(raw) -> Optional[float]:
    v = parse_money(raw)
    if v is None:
        return None
    # If given as 0-1 fraction, scale to percent.
    if 0 < v <= 1:
        return round(v * 100, 1)
    return round(v, 1)


def _classify_deal_stage(stage: Optional[str]) -> str:
    if stage is None or (isinstance(stage, float) and pd.isna(stage)):
        return "unknown"
    s = str(stage).strip().lower()
    if s == "":
        return "unknown"
    if s in WON_DEAL_STAGES or "won" in s:
        return "won"
    if s in LOST_DEAL_STAGES or any(k in s for k in ["lost", "dead", "cancel", "declin"]):
        return "lost"
    if s in OPEN_DEAL_STAGES or any(
        k in s for k in ["lead", "qualif", "propos", "negoti", "open", "active", "demo", "discover", "prospect", "pending"]
    ):
        return "open"
    return "unknown"


def normalize_work_orders(board: Dict) -> Tuple[pd.DataFrame, List[str]]:
    items = board.get("items", [])
    columns = board.get("columns", [])
    caveats: List[str] = []
    if not items:
        return pd.DataFrame(), ["The Work Orders board returned no records."]

    cmap = _match_columns(columns, WORK_ORDER_FIELD_ALIASES)
    df = pd.DataFrame(items)

    def usable(field: str) -> bool:
        col = cmap.get(field)
        return col is not None and col in df.columns

    out = pd.DataFrame(index=df.index)
    out["work_order"] = _name_series(df, cmap, "work_order")
    out["customer"] = _series(df, cmap, "customer", _title)
    out["status_raw"] = _series(df, cmap, "status", _clean_text)
    out["start_date"] = _series(df, cmap, "start_date", parse_date, default=pd.NaT)
    out["end_date"] = _series(df, cmap, "end_date", parse_date, default=pd.NaT)
    out["owner"] = _series(df, cmap, "owner", _title)
    out["location"] = _series(df, cmap, "location", _title)
    out["value"] = _series(df, cmap, "value", parse_money)

    out["status_norm"] = out["status_raw"].map(_classify_wo_status)

    if not usable("status"):
        caveats.append("No work-order status column detected; completion metrics are approximate.")
    unknown = (out["status_norm"] == "unknown").mean() if len(out) else 0
    if unknown > 0.2:
        caveats.append(f"{int(unknown*100)}% of work orders have an unrecognized status.")
    if usable("end_date") and out["end_date"].isna().mean() > 0.3:
        caveats.append("Many work orders lack a valid end date; delay detection is limited.")

    return out, caveats


def _classify_wo_status(status: Optional[str]) -> str:
    if status is None or (isinstance(status, float) and pd.isna(status)):
        return "unknown"
    s = str(status).strip().lower()
    if s == "":
        return "unknown"
    if s in WO_COMPLETED or any(k in s for k in ["complet", "done", "finish", "deliver", "closed"]):
        return "completed"
    # Check "not started" style BEFORE "started" to avoid substring collisions.
    if s in WO_NOT_STARTED or any(k in s for k in ["not started", "not-started", "pending", "new", "backlog", "todo", "to do", "yet to", "queued"]):
        return "not_started"
    if s in WO_ONGOING or any(k in s for k in ["progress", "ongoing", "active", "working", "wip", "started"]):
        return "ongoing"
    if "open" in s:
        return "not_started"
    return "unknown"