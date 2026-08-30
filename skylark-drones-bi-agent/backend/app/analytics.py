"""Deterministic business-intelligence analytics computed in Python.

All numbers the agent reports come from these functions — NOT from the LLM.
The LLM only phrases the narrative around pre-computed facts. Every function
tolerates missing data and returns structured dicts.
"""
from typing import Any, Dict, List, Optional

import pandas as pd


def _fmt_money(v: Optional[float]) -> str:
    if v is None or pd.isna(v):
        return "N/A"
    if abs(v) >= 1_000_000:
        return f"${v/1_000_000:.2f}M"
    if abs(v) >= 1_000:
        return f"${v/1_000:.1f}K"
    return f"${v:,.0f}"


# --------------------------------------------------------------------------- #
# Deals analytics
# --------------------------------------------------------------------------- #
def deals_overview(df: pd.DataFrame) -> Dict[str, Any]:
    if df.empty:
        return {"total": 0, "note": "No deals available."}
    total = len(df)
    by_stage = df["stage_norm"].value_counts().to_dict()
    open_df = df[df["stage_norm"] == "open"]
    won_df = df[df["stage_norm"] == "won"]
    lost_df = df[df["stage_norm"] == "lost"]

    open_value = open_df["value"].dropna().sum() if "value" in df else 0
    won_value = won_df["value"].dropna().sum() if "value" in df else 0
    total_value = df["value"].dropna().sum() if "value" in df else 0
    values_known = int(df["value"].notna().sum()) if "value" in df else 0

    return {
        "total": total,
        "open": int(by_stage.get("open", 0)),
        "won": int(by_stage.get("won", 0)),
        "lost": int(by_stage.get("lost", 0)),
        "unknown": int(by_stage.get("unknown", 0)),
        "open_pipeline_value": float(open_value),
        "open_pipeline_value_fmt": _fmt_money(open_value),
        "won_value": float(won_value),
        "won_value_fmt": _fmt_money(won_value),
        "total_value": float(total_value),
        "total_value_fmt": _fmt_money(total_value),
        "values_known": values_known,
        "values_missing": total - values_known,
        "win_rate": round(len(won_df) / (len(won_df) + len(lost_df)) * 100, 1)
        if (len(won_df) + len(lost_df)) > 0 else None,
    }


def highest_value_deals(df: pd.DataFrame, n: int = 5, open_only: bool = False) -> List[Dict[str, Any]]:
    if df.empty or "value" not in df:
        return []
    sub = df[df["stage_norm"] == "open"] if open_only else df
    sub = sub.dropna(subset=["value"]).sort_values("value", ascending=False).head(n)
    return [
        {
            "deal": r.get("deal_name") or "Unnamed",
            "sector": r.get("sector") or "Unknown",
            "value": _fmt_money(r.get("value")),
            "stage": r.get("stage_raw") or r.get("stage_norm"),
            "owner": r.get("owner") or "Unassigned",
            "probability": (f"{r.get('probability'):.0f}%" if pd.notna(r.get("probability")) else "N/A"),
        }
        for _, r in sub.iterrows()
    ]


def sector_performance(df: pd.DataFrame) -> List[Dict[str, Any]]:
    if df.empty or "sector" not in df:
        return []
    d = df.copy()
    d["sector"] = d["sector"].fillna("Unknown")
    rows = []
    for sector, g in d.groupby("sector"):
        open_g = g[g["stage_norm"] == "open"]
        rows.append({
            "sector": sector,
            "deals": int(len(g)),
            "open_deals": int(len(open_g)),
            "open_value": float(open_g["value"].dropna().sum()) if "value" in g else 0.0,
            "open_value_fmt": _fmt_money(open_g["value"].dropna().sum() if "value" in g else 0),
            "won": int((g["stage_norm"] == "won").sum()),
        })
    return sorted(rows, key=lambda x: x["open_value"], reverse=True)


def owner_performance(df: pd.DataFrame) -> List[Dict[str, Any]]:
    if df.empty or "owner" not in df:
        return []
    d = df.copy()
    d["owner"] = d["owner"].fillna("Unassigned")
    rows = []
    for owner, g in d.groupby("owner"):
        open_g = g[g["stage_norm"] == "open"]
        rows.append({
            "owner": owner,
            "deals": int(len(g)),
            "open_deals": int(len(open_g)),
            "open_value": float(open_g["value"].dropna().sum()) if "value" in g else 0.0,
            "open_value_fmt": _fmt_money(open_g["value"].dropna().sum() if "value" in g else 0),
            "won": int((g["stage_norm"] == "won").sum()),
        })
    return sorted(rows, key=lambda x: x["open_value"], reverse=True)


def deals_at_risk(df: pd.DataFrame) -> Dict[str, Any]:
    """A deal is 'at risk' if open AND (low probability OR past/near close date
    OR stale). We only flag on evidence present in the data — risk is never
    invented from missing fields.

    Because messy boards may lack probability/close/created entirely, we also
    report *assessability*: how many open deals could actually be evaluated for
    risk vs. how many can't be assessed for lack of signal data. This lets the
    agent say "N open deals can't be reliably assessed" instead of a misleading
    "0 at risk"."""
    if df.empty:
        return {
            "count": 0, "deals": [], "open_count": 0,
            "assessable": 0, "unassessable": 0,
            "has_probability": 0, "has_close_date": 0, "has_created_date": 0,
            "signals_available": False,
        }
    today = pd.Timestamp.today().normalize()
    open_df = df[df["stage_norm"] == "open"].copy()
    open_count = int(len(open_df))

    # Which risk-signal fields are populated for open deals?
    has_prob = int(open_df["probability"].notna().sum()) if "probability" in open_df else 0
    has_close = int(open_df["close_date"].notna().sum()) if "close_date" in open_df else 0
    has_created = int(open_df["created_date"].notna().sum()) if "created_date" in open_df else 0

    at_risk = []
    assessable = 0
    for _, r in open_df.iterrows():
        prob = r.get("probability")
        cd = r.get("close_date")
        created = r.get("created_date")
        # A deal is "assessable" if at least one risk signal is present.
        if pd.notna(prob) or pd.notna(cd) or pd.notna(created):
            assessable += 1

        reasons = []
        if pd.notna(prob) and prob < 30:
            reasons.append(f"low win probability ({prob:.0f}%)")
        if pd.notna(cd) and cd < today:
            reasons.append(f"close date passed ({cd.date()})")
        elif pd.notna(cd) and (cd - today).days <= 14:
            reasons.append("close date within 14 days")
        if pd.notna(created) and (today - created).days > 120:
            reasons.append(f"stale ({(today-created).days} days old)")
        if reasons:
            at_risk.append({
                "deal": r.get("deal_name") or "Unnamed",
                "value": _fmt_money(r.get("value")),
                "owner": r.get("owner") or "Unassigned",
                "reasons": ", ".join(reasons),
            })
    at_risk.sort(key=lambda x: x["value"], reverse=True)
    return {
        "count": len(at_risk),
        "deals": at_risk,
        "open_count": open_count,
        "assessable": assessable,
        "unassessable": open_count - assessable,
        "has_probability": has_prob,
        "has_close_date": has_close,
        "has_created_date": has_created,
        # True if ANY open deal has ANY risk signal to work with.
        "signals_available": assessable > 0,
    }


# --------------------------------------------------------------------------- #
# Work-order analytics
# --------------------------------------------------------------------------- #
def work_orders_overview(df: pd.DataFrame) -> Dict[str, Any]:
    if df.empty:
        return {"total": 0, "note": "No work orders available."}
    total = len(df)
    dist = df["status_norm"].value_counts().to_dict()
    return {
        "total": total,
        "completed": int(dist.get("completed", 0)),
        "ongoing": int(dist.get("ongoing", 0)),
        "not_started": int(dist.get("not_started", 0)),
        "unknown": int(dist.get("unknown", 0)),
        "completion_rate": round(dist.get("completed", 0) / total * 100, 1) if total else 0,
        "status_distribution": {k: int(v) for k, v in dist.items()},
    }


def delayed_work_orders(df: pd.DataFrame) -> Dict[str, Any]:
    """Delayed = not completed AND end/due date in the past."""
    if df.empty:
        return {"count": 0, "orders": [], "total": 0, "with_end_date": 0, "missing_end_date": 0}
    today = pd.Timestamp.today().normalize()
    total = int(len(df))
    with_end_date = int(df["end_date"].notna().sum()) if "end_date" in df else 0
    delayed = []
    for _, r in df.iterrows():
        if r.get("status_norm") == "completed":
            continue
        ed = r.get("end_date")
        if pd.notna(ed) and ed < today:
            delayed.append({
                "work_order": r.get("work_order") or "Unnamed",
                "customer": r.get("customer") or "Unknown",
                "status": r.get("status_raw") or r.get("status_norm"),
                "due": str(ed.date()),
                "days_overdue": int((today - ed).days),
                "owner": r.get("owner") or "Unassigned",
            })
    delayed.sort(key=lambda x: x["days_overdue"], reverse=True)
    return {
        "count": len(delayed),
        "orders": delayed,
        "total": total,
        "with_end_date": with_end_date,
        "missing_end_date": total - with_end_date,
    }


def customer_workload(df: pd.DataFrame) -> List[Dict[str, Any]]:
    if df.empty or "customer" not in df:
        return []
    d = df.copy()
    d["customer"] = d["customer"].fillna("Unknown")
    rows = []
    for cust, g in d.groupby("customer"):
        rows.append({
            "customer": cust,
            "work_orders": int(len(g)),
            "ongoing": int((g["status_norm"] == "ongoing").sum()),
            "completed": int((g["status_norm"] == "completed").sum()),
        })
    return sorted(rows, key=lambda x: x["work_orders"], reverse=True)


# --------------------------------------------------------------------------- #
# Cross-board
# --------------------------------------------------------------------------- #
def cross_board_summary(deals: pd.DataFrame, wos: pd.DataFrame) -> Dict[str, Any]:
    d = deals_overview(deals)
    w = work_orders_overview(wos)
    risks = []
    opportunities = []

    if d.get("open", 0) > 0 and w.get("ongoing", 0) >= 0:
        ratio = d.get("open", 0) / max(w.get("ongoing", 1), 1)
        if ratio > 3:
            opportunities.append(
                "Strong sales pipeline relative to current operational load — capacity to win more."
            )
        elif ratio < 0.5 and w.get("ongoing", 0) > 0:
            risks.append(
                "Operational workload is high relative to new pipeline — delivery may be under pressure."
            )

    at_risk = deals_at_risk(deals)
    if at_risk["count"] > 0:
        risks.append(f"{at_risk['count']} open deal(s) flagged at risk.")
    delayed = delayed_work_orders(wos)
    if delayed["count"] > 0:
        risks.append(f"{delayed['count']} work order(s) are overdue.")

    return {
        "deals": d,
        "work_orders": w,
        "risks": risks,
        "opportunities": opportunities,
        "at_risk_deals": at_risk,
        "delayed_work_orders": delayed,
    }


def leadership_update(deals: pd.DataFrame, wos: pd.DataFrame) -> Dict[str, Any]:
    """Assemble the executive-summary payload (all deterministic)."""
    d = deals_overview(deals)
    w = work_orders_overview(wos)
    return {
        "snapshot": {
            "total_deals": d.get("total", 0),
            "open_deals": d.get("open", 0),
            "open_pipeline": d.get("open_pipeline_value_fmt", "N/A"),
            "won_value": d.get("won_value_fmt", "N/A"),
            "total_work_orders": w.get("total", 0),
            "ongoing_work_orders": w.get("ongoing", 0),
            "completion_rate": w.get("completion_rate", 0),
        },
        "pipeline_top_sectors": sector_performance(deals)[:3],
        "top_open_deals": highest_value_deals(deals, n=3, open_only=True),
        "at_risk": deals_at_risk(deals),
        "delayed": delayed_work_orders(wos),
        "top_customers": customer_workload(wos)[:3],
    }