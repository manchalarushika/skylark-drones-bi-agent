"""Agent orchestration.

Flow:
  1. Fetch + normalize both boards (cached).
  2. Classify the user's intent (rule-based, deterministic).
  3. Run the matching analytics function(s) in Python (numbers are exact).
  4. Ask the LLM to phrase a founder-friendly narrative around the computed
     facts ONLY — we never send raw records nor ask it to do math.
  5. Return a structured payload (answer + KPIs + table + chart + caveats).

If the LLM key is missing or the call fails, we fall back to a clean
template-based narrative so the app still works end-to-end.
"""
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from . import analytics
from .config import settings
from .data_normalizer import normalize_deals, normalize_work_orders
from .monday_client import MondayClient, MondayError


INTENTS = {
    "pipeline": ["pipeline", "how is our pipeline", "pipeline looking", "sales health", "pipeline health"],
    "at_risk": ["at risk", "risky deals", "deals at risk", "stuck", "stalled"],
    "top_deals": ["highest value", "highest-value", "top deals", "biggest deals",
                  "largest deals", "high value", "high-value", "most valuable",
                  "best deals", "top open deals", "biggest open deals"],
    "sector": ["sector", "industry", "vertical", "sectors"],
    "owner": ["owner", "rep", "salesperson", "who is performing", "owner performance"],
    "work_orders": ["work order", "operations", "operational", "delivery", "execution"],
    "delayed": ["delayed", "overdue", "late", "behind schedule", "slipping"],
    "operational_risk": ["operational risk", "operations risk", "delivery risk"],
    "compare": ["compare", "vs", "versus", "deals and work orders", "sales and operations", "cross"],
    "leadership": ["leadership update", "executive summary", "exec update", "leadership", "board update", "summary for leadership"],
}


class Agent:
    def __init__(self, client: Optional[MondayClient] = None):
        self.client = client or MondayClient()

    # ------------------------------------------------------------------ #
    def _load(self) -> Tuple[pd.DataFrame, List[str], pd.DataFrame, List[str]]:
        deals_board = self.client.get_board_items(settings.DEALS_BOARD_ID)
        wo_board = self.client.get_board_items(settings.WORK_ORDERS_BOARD_ID)
        deals_df, dc = normalize_deals(deals_board)
        wo_df, wc = normalize_work_orders(wo_board)
        return deals_df, dc, wo_df, wc

    @staticmethod
    def classify(message: str) -> str:
        raw = message.lower().strip()
        # Normalize punctuation so "highest-value" matches "highest value" etc.
        # Hyphens/slashes -> spaces, drop other punctuation, collapse whitespace.
        m = re.sub(r"[-/]", " ", raw)
        m = re.sub(r"[^a-z0-9 ]", " ", m)
        m = re.sub(r"\s+", " ", m).strip()
        scores: Dict[str, int] = {}
        for intent, kws in INTENTS.items():
            for kw in kws:
                # Match each keyword in the same normalized space.
                kwn = re.sub(r"[-/]", " ", kw)
                kwn = re.sub(r"[^a-z0-9 ]", " ", kwn)
                kwn = re.sub(r"\s+", " ", kwn).strip()
                if kwn and kwn in m:
                    scores[intent] = scores.get(intent, 0) + (2 if len(kwn) > 6 else 1)
        if not scores:
            # Heuristic fallbacks.
            if any(k in m for k in ["deal", "revenue", "sales", "close", "won", "lost"]):
                return "pipeline"
            if any(k in m for k in ["order", "operation", "delivery", "customer"]):
                return "work_orders"
            return "general"
        # Specific intents win ties over the broad 'work_orders' bucket.
        priority = {"delayed": 3, "at_risk": 3, "leadership": 3, "compare": 3,
                    "operational_risk": 2, "top_deals": 2, "sector": 2, "owner": 2}
        best = max(scores, key=lambda k: (scores[k] + priority.get(k, 0)))
        return best

    # ------------------------------------------------------------------ #
    def answer(self, message: str, history: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        intent = self.classify(message)
        deals_df, dc, wo_df, wc = self._load()
        caveats = list(dict.fromkeys(dc + wc))  # dedupe, keep order

        facts: Dict[str, Any] = {}
        kpis: List[Dict[str, str]] = []
        table: Optional[Dict[str, Any]] = None
        chart: Optional[Dict[str, Any]] = None

        if intent in ("pipeline", "general"):
            ov = analytics.deals_overview(deals_df)
            wo = analytics.work_orders_overview(wo_df)
            facts = {"deals_overview": ov, "work_orders_overview": wo}
            kpis = [
                {"label": "Total Deals", "value": str(ov.get("total", 0))},
                {"label": "Open Pipeline", "value": ov.get("open_pipeline_value_fmt", "N/A"),
                 "hint": f"{ov.get('open',0)} open deals"},
                {"label": "Won Value", "value": ov.get("won_value_fmt", "N/A")},
                {"label": "Win Rate", "value": f"{ov.get('win_rate')}%" if ov.get("win_rate") is not None else "N/A"},
            ]
            secs = analytics.sector_performance(deals_df)[:6]
            if secs:
                chart = {"type": "bar", "title": "Open pipeline value by sector",
                         "labels": [s["sector"] for s in secs],
                         "series": [round(s["open_value"], 2) for s in secs]}

        elif intent == "at_risk":
            ar = analytics.deals_at_risk(deals_df)
            facts = {"at_risk": ar, "deals_overview": analytics.deals_overview(deals_df)}
            kpis = [
                {"label": "Deals At Risk", "value": str(ar["count"])},
                {"label": "Open Deals", "value": str(ar.get("open_count", 0))},
            ]
            # If nothing can be assessed, surface that explicitly as a KPI.
            if ar.get("open_count", 0) and not ar.get("signals_available", False):
                kpis.append({"label": "Unassessable", "value": str(ar.get("unassessable", 0)),
                             "hint": "missing probability & close-date data"})
            if ar["deals"]:
                table = {"columns": ["Deal", "Value", "Owner", "Why at risk"],
                         "rows": [[d["deal"], d["value"], d["owner"], d["reasons"]] for d in ar["deals"][:15]]}

        elif intent == "top_deals":
            # If the user asked for "open" deals specifically, restrict to open.
            open_only = "open" in message.lower()
            top = analytics.highest_value_deals(deals_df, n=10, open_only=open_only)
            facts = {"top_deals": top, "open_only": open_only}
            if top:
                label = "Top Open Deal" if open_only else "Top Deal"
                table = {"columns": ["Deal", "Sector", "Value", "Stage", "Owner", "Prob."],
                         "rows": [[t["deal"], t["sector"], t["value"], t["stage"], t["owner"], t["probability"]] for t in top]}
                kpis = [{"label": label, "value": top[0]["value"], "hint": top[0]["deal"]}]
            elif open_only:
                facts["note"] = "No open deals with a known value were found."

        elif intent == "sector":
            secs = analytics.sector_performance(deals_df)
            facts = {"sector_performance": secs}
            if secs:
                table = {"columns": ["Sector", "Deals", "Open", "Open Value", "Won"],
                         "rows": [[s["sector"], s["deals"], s["open_deals"], s["open_value_fmt"], s["won"]] for s in secs]}
                chart = {"type": "bar", "title": "Open pipeline value by sector",
                         "labels": [s["sector"] for s in secs[:8]],
                         "series": [round(s["open_value"], 2) for s in secs[:8]]}

        elif intent == "owner":
            owners = analytics.owner_performance(deals_df)
            facts = {"owner_performance": owners}
            if owners:
                table = {"columns": ["Owner", "Deals", "Open", "Open Value", "Won"],
                         "rows": [[o["owner"], o["deals"], o["open_deals"], o["open_value_fmt"], o["won"]] for o in owners]}

        elif intent in ("work_orders", "operational_risk"):
            wo = analytics.work_orders_overview(wo_df)
            delayed = analytics.delayed_work_orders(wo_df)
            facts = {"work_orders_overview": wo, "delayed": delayed}
            kpis = [
                {"label": "Total WOs", "value": str(wo.get("total", 0))},
                {"label": "Ongoing", "value": str(wo.get("ongoing", 0))},
                {"label": "Completed", "value": str(wo.get("completed", 0))},
                {"label": "Overdue", "value": str(delayed["count"])},
            ]
            dist = wo.get("status_distribution", {})
            if dist:
                chart = {"type": "doughnut", "title": "Work-order status distribution",
                         "labels": list(dist.keys()), "series": list(dist.values())}
            if delayed["orders"]:
                table = {"columns": ["Work Order", "Customer", "Status", "Due", "Days Overdue", "Owner"],
                         "rows": [[o["work_order"], o["customer"], o["status"], o["due"], o["days_overdue"], o["owner"]]
                                  for o in delayed["orders"][:15]]}

        elif intent == "delayed":
            delayed = analytics.delayed_work_orders(wo_df)
            facts = {"delayed": delayed, "work_orders_overview": analytics.work_orders_overview(wo_df)}
            kpis = [{"label": "Overdue Work Orders", "value": str(delayed["count"])}]
            if delayed["orders"]:
                table = {"columns": ["Work Order", "Customer", "Status", "Due", "Days Overdue", "Owner"],
                         "rows": [[o["work_order"], o["customer"], o["status"], o["due"], o["days_overdue"], o["owner"]]
                                  for o in delayed["orders"][:20]]}

        elif intent == "compare":
            facts = analytics.cross_board_summary(deals_df, wo_df)
            d, w = facts["deals"], facts["work_orders"]
            kpis = [
                {"label": "Open Pipeline", "value": d.get("open_pipeline_value_fmt", "N/A")},
                {"label": "Open Deals", "value": str(d.get("open", 0))},
                {"label": "Ongoing WOs", "value": str(w.get("ongoing", 0))},
                {"label": "Overdue WOs", "value": str(facts["delayed_work_orders"]["count"])},
            ]

        elif intent == "leadership":
            facts = analytics.leadership_update(deals_df, wo_df)
            snap = facts["snapshot"]
            kpis = [
                {"label": "Open Pipeline", "value": snap["open_pipeline"], "hint": f"{snap['open_deals']} open deals"},
                {"label": "Won Value", "value": snap["won_value"]},
                {"label": "Ongoing Ops", "value": str(snap["ongoing_work_orders"]),
                 "hint": f"{snap['completion_rate']}% completion"},
                {"label": "At-Risk / Overdue", "value": f"{facts['at_risk']['count']} / {facts['delayed']['count']}"},
            ]

        narrative = self._narrate(message, intent, facts, caveats, history)
        return {
            "answer": narrative,
            "intent": intent,
            "kpis": kpis,
            "table": table,
            "chart": chart,
            "caveats": caveats,
        }

    # ------------------------------------------------------------------ #
    def _narrate(self, message, intent, facts, caveats, history) -> str:
        if settings.ai_configured:
            try:
                return self._llm_narrate(message, intent, facts, caveats, history)
            except Exception:
                pass  # fall through to template
        return self._template_narrate(intent, facts, caveats)

    def _llm_narrate(self, message, intent, facts, caveats, history) -> str:
        system = (
            "You are the Skylark Drones BI Agent, a concise business-intelligence "
            "assistant for founders and executives. You are given PRE-COMPUTED facts "
            "as JSON. Base every number strictly on these facts — never invent or "
            "recompute figures. If a figure is 'N/A' or missing, say the data is "
            "unavailable rather than guessing. Answer in a clear, founder-friendly "
            "way: lead with the conclusion, cite the key numbers, add one useful "
            "insight, and note relevant caveats briefly. Keep it under ~180 words. "
            "Use short paragraphs or tight bullets. Do not restate the raw JSON."
        )
        payload = {"question": message, "intent": intent, "facts": facts, "data_quality_caveats": caveats}
        user = "Facts:\n" + json.dumps(payload, default=str)[:8000]

        if settings.AI_PROVIDER == "openai":
            return self._openai(system, user, history)
        return self._anthropic(system, user, history)

    def _anthropic(self, system, user, history) -> str:
        import httpx
        msgs = []
        for h in (history or [])[-4:]:
            role = "user" if h.get("role") == "user" else "assistant"
            msgs.append({"role": role, "content": h.get("content", "")[:1000]})
        msgs.append({"role": "user", "content": user})
        with httpx.Client(timeout=settings.HTTP_TIMEOUT) as c:
            r = c.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": settings.AI_API_KEY,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={"model": settings.AI_MODEL, "max_tokens": 700,
                      "system": system, "messages": msgs},
            )
        r.raise_for_status()
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()

    def _openai(self, system, user, history) -> str:
        import httpx
        msgs = [{"role": "system", "content": system}]
        for h in (history or [])[-4:]:
            role = "user" if h.get("role") == "user" else "assistant"
            msgs.append({"role": role, "content": h.get("content", "")[:1000]})
        msgs.append({"role": "user", "content": user})
        with httpx.Client(timeout=settings.HTTP_TIMEOUT) as c:
            r = c.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.AI_API_KEY}",
                         "Content-Type": "application/json"},
                json={"model": settings.AI_MODEL, "max_tokens": 700,
                      "temperature": 0.3, "messages": msgs},
            )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()

    # ------------------------------------------------------------------ #
    # Deterministic fallback narratives (no LLM required)
    # ------------------------------------------------------------------ #
    def _template_narrate(self, intent, facts, caveats) -> str:
        c = ("\n\n_Data notes: " + " ".join(caveats) + "_") if caveats else ""

        if intent in ("pipeline", "general"):
            d = facts.get("deals_overview", {})
            if not d or d.get("total", 0) == 0:
                return "No deals data is available from monday.com right now." + c
            unclassified = f", {d.get('unknown', 0)} unclassified" if d.get("unknown") else ""
            return (
                f"**Pipeline snapshot.** You have {d.get('total',0)} deals total — "
                f"{d.get('open',0)} open, {d.get('won',0)} won, {d.get('lost',0)} lost"
                f"{unclassified}. "
                f"Open pipeline is worth {d.get('open_pipeline_value_fmt','N/A')} across "
                f"{d.get('values_known',0)} deals with known values. "
                f"Won business to date: {d.get('won_value_fmt','N/A')}. "
                + (f"Win rate is {d.get('win_rate')}%. " if d.get("win_rate") is not None else "")
                + "Focus on the largest open deals to convert pipeline into revenue." + c
            )

        if intent == "at_risk":
            ar = facts.get("at_risk", {})
            open_count = ar.get("open_count", 0)
            if ar.get("count", 0) == 0:
                # Distinguish "no risk signals available" from "assessed, none at risk".
                if open_count and not ar.get("signals_available", False):
                    return (
                        f"**{open_count} open deals can't be reliably assessed for risk.** "
                        f"The board has no probability or close-date data for these deals, "
                        f"so I can't determine which are at risk without inventing information. "
                        f"This is a data-quality gap, not a clean bill of health — to enable "
                        f"risk scoring, add win-probability and/or expected close-date fields "
                        f"to the Deals board." + c
                    )
                if open_count:
                    unassessable = ar.get("unassessable", 0)
                    tail = (
                        f" Note: {unassessable} of {open_count} open deals lack the "
                        f"probability/close-date data needed to assess them, so this only "
                        f"reflects the {ar.get('assessable', 0)} deal(s) that could be evaluated."
                        if unassessable else ""
                    )
                    return (
                        f"**No open deals are flagged at risk** based on probability, close "
                        f"dates, or staleness among the deals that could be assessed." + tail + c
                    )
                return "There are no open deals to assess for risk." + c
            top = ar["deals"][0]
            unassessable = ar.get("unassessable", 0)
            coverage = (
                f" ({unassessable} of {open_count} open deals couldn't be assessed due to "
                f"missing probability/close-date data.)"
                if unassessable else ""
            )
            return (
                f"**{ar['count']} deal(s) at risk.** Highest-value exposure: "
                f"{top['deal']} ({top['value']}, {top['owner']}) — {top['reasons']}. "
                f"See the table for the full list. Prioritise re-engaging the high-value ones."
                + coverage + c
            )

        if intent == "top_deals":
            top = facts.get("top_deals", [])
            if not top:
                return "No deal values are available to rank." + c
            return (
                f"**Highest-value deals.** Top is {top[0]['deal']} at {top[0]['value']} "
                f"({top[0]['sector']}, {top[0]['stage']}). The full ranking is in the table." + c
            )

        if intent == "sector":
            secs = facts.get("sector_performance", [])
            if not secs:
                return "No sector data is available." + c
            return (
                f"**Sector performance.** Strongest open pipeline is in "
                f"{secs[0]['sector']} ({secs[0]['open_value_fmt']} across {secs[0]['open_deals']} open deals). "
                "Full breakdown in the table." + c
            )

        if intent == "owner":
            owners = facts.get("owner_performance", [])
            if not owners:
                return "No owner data is available." + c
            return (
                f"**Owner performance.** {owners[0]['owner']} leads on open pipeline "
                f"({owners[0]['open_value_fmt']}). See the table for everyone." + c
            )

        if intent in ("work_orders", "operational_risk", "delayed"):
            wo = facts.get("work_orders_overview", {})
            delayed = facts.get("delayed", {})
            total_wo = wo.get("total", 0) or delayed.get("total", 0)

            # For an explicit "delayed" question with overdue items, lead with them.
            if delayed.get("count", 0):
                if intent == "delayed":
                    return f"**{delayed['count']} overdue work order(s).** See the table, sorted by days overdue." + c

            # Operations overview (work_orders / operational_risk, or delayed with data).
            if intent in ("work_orders", "operational_risk") and wo and wo.get("total", 0):
                return (
                    f"**Operations snapshot.** {wo.get('total',0)} work orders — "
                    f"{wo.get('ongoing',0)} ongoing, {wo.get('completed',0)} completed, "
                    f"{wo.get('not_started',0)} not started ({wo.get('completion_rate',0)}% complete). "
                    f"{delayed.get('count',0)} are overdue. "
                    + ("Overdue items are in the table — address the most delayed first." if delayed.get("count") else "No overdue items detected.")
                    + c
                )
            if delayed.get("count", 0):
                return f"**{delayed['count']} overdue work order(s).** See the table, sorted by days overdue." + c

            # We DO have work orders, but none could be reliably flagged as overdue
            # because most/all are missing a valid end date.
            if total_wo:
                missing = delayed.get("missing_end_date", 0)
                with_end = delayed.get("with_end_date", 0)
                detail = ""
                if with_end == 0:
                    detail = f" None of the {total_wo} work orders have a usable end date."
                elif missing:
                    detail = f" {missing} of {total_wo} work orders are missing a valid end date."
                return (
                    f"**No overdue work orders could be reliably identified.** "
                    f"The board has {total_wo} work orders, but overdue status can't be "
                    f"determined because many are missing valid end-date information, so I "
                    f"can't confirm which (if any) are past due without inventing dates."
                    + detail + c
                )
            return "No work-order data is available." + c

        if intent == "compare":
            d, w = facts.get("deals", {}), facts.get("work_orders", {})
            risks = facts.get("risks", [])
            opps = facts.get("opportunities", [])
            out = (
                f"**Sales vs operations.** Open pipeline: {d.get('open_pipeline_value_fmt','N/A')} "
                f"across {d.get('open',0)} deals. Operations: {w.get('ongoing',0)} ongoing of "
                f"{w.get('total',0)} work orders ({w.get('completion_rate',0)}% complete). "
            )
            if risks:
                out += "\n\n**Risks:** " + "; ".join(risks)
            if opps:
                out += "\n\n**Opportunities:** " + "; ".join(opps)
            return out + c

        if intent == "leadership":
            return self._leadership_text(facts) + c

        return "I can report on pipeline, deals at risk, sector/owner performance, work orders, delays, cross-board comparisons, and leadership updates. Try one of those." + c

    def _leadership_text(self, f) -> str:
        s = f.get("snapshot", {})
        secs = f.get("pipeline_top_sectors", [])
        top = f.get("top_open_deals", [])
        ar = f.get("at_risk", {})
        dl = f.get("delayed", {})
        lines = ["**Leadership Update**", ""]
        lines.append(
            f"**Business snapshot.** {s.get('total_deals',0)} deals ({s.get('open_deals',0)} open), "
            f"open pipeline {s.get('open_pipeline','N/A')}, won {s.get('won_value','N/A')}. "
            f"{s.get('total_work_orders',0)} work orders, {s.get('ongoing_work_orders',0)} ongoing, "
            f"{s.get('completion_rate',0)}% completion."
        )
        if secs:
            lines.append("**Pipeline highlights.** Top sectors: " +
                         ", ".join(f"{x['sector']} ({x['open_value_fmt']})" for x in secs) + ".")
        if top:
            lines.append("**Top open deals.** " + ", ".join(f"{t['deal']} {t['value']}" for t in top) + ".")
        risks = []
        if ar.get("count"): risks.append(f"{ar['count']} deal(s) at risk")
        if dl.get("count"): risks.append(f"{dl['count']} overdue work order(s)")
        if risks:
            lines.append("**Major risks.** " + "; ".join(risks) + ".")
        elif ar.get("unassessable", 0):
            lines.append(
                f"**Major risks.** No deal risks can be confirmed from the available data; "
                f"{ar['unassessable']} open deal(s) cannot be assessed because probability and close-date data is missing."
            )
        elif dl.get("missing_end_date", 0):
            lines.append(
                f"**Major risks.** No overdue work orders can be confirmed; "
                f"{dl['missing_end_date']} work order(s) are missing usable end-date information."
            )
        else:
            lines.append("**Major risks.** None flagged from available data.")
        lines.append("**Opportunities.** Convert top open deals and reinforce leading sectors.")
        actions = []
        if top: actions.append(f"push {top[0]['deal']} toward close")
        if dl.get("count"): actions.append("clear the most overdue work orders")
        if ar.get("count"): actions.append("re-engage at-risk deals")
        lines.append("**Recommended actions.** " + ("; ".join(actions).capitalize() + "." if actions else "Maintain current momentum."))
        return "\n\n".join(lines)