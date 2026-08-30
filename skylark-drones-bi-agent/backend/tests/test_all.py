"""Unit tests: normalization, date/money parsing, analytics, intent routing,
and error handling. Uses synthetic messy data (not the real board content) so
no data is hardcoded from the assignment CSVs."""
import pandas as pd
import pytest

from app.data_normalizer import (
    normalize_deals, normalize_work_orders, parse_date, parse_money,
    _classify_deal_stage, _classify_wo_status,
)
from app import analytics
from app.agent import Agent
from app.monday_client import MondayClient, MondayError


# --------------------------- parsing --------------------------- #
def test_parse_date_formats():
    assert parse_date("2024-03-15").year == 2024
    assert parse_date("15/03/2024") is not pd.NaT
    assert parse_date("March 15, 2024").month == 3
    assert pd.isna(parse_date(""))
    assert pd.isna(parse_date("N/A"))
    assert pd.isna(parse_date(None))
    assert pd.isna(parse_date("not a date"))


def test_parse_money():
    assert parse_money("$1,250,000") == 1250000.0
    assert parse_money("1.2M") == 1200000.0
    assert parse_money("500k") == 500000.0
    assert parse_money("N/A") is None
    assert parse_money("") is None
    assert parse_money(None) is None
    assert parse_money("USD 45000") == 45000.0


def test_stage_classification():
    assert _classify_deal_stage("Closed Won") == "won"
    assert _classify_deal_stage("Negotiation") == "open"
    assert _classify_deal_stage("Dead") == "lost"
    assert _classify_deal_stage(None) == "unknown"
    assert _classify_deal_stage("Xyz") == "unknown"


def test_wo_status_classification():
    assert _classify_wo_status("Completed") == "completed"
    assert _classify_wo_status("In Progress") == "ongoing"
    assert _classify_wo_status("Not Started") == "not_started"
    assert _classify_wo_status(None) == "unknown"


# --------------------------- normalization --------------------------- #
def _deals_board():
    return {
        "columns": ["Deal Name", "Sector", "Deal Value", "Stage", "Owner", "Close Date", "Probability"],
        "items": [
            {"__id": "1", "__name": "Alpha", "Deal Name": "Alpha", "Sector": "energy",
             "Deal Value": "$1,000,000", "Stage": "Negotiation", "Owner": "jane", "Close Date": "2024-06-01", "Probability": "60"},
            {"__id": "2", "__name": "Beta", "Deal Name": "Beta", "Sector": "ENERGY",
             "Deal Value": "", "Stage": "Closed Won", "Owner": "john", "Close Date": "bad", "Probability": ""},
            {"__id": "3", "__name": "Gamma", "Deal Name": "Gamma", "Sector": None,
             "Deal Value": "250k", "Stage": "", "Owner": None, "Close Date": None, "Probability": "0.2"},
        ],
    }


def test_normalize_deals_handles_missing():
    df, caveats = normalize_deals(_deals_board())
    assert len(df) == 3
    # energy/ENERGY normalized to same title-case sector
    assert (df["sector"] == "Energy").sum() == 2
    assert df["value"].isna().sum() == 1  # Beta missing
    assert (df["stage_norm"] == "unknown").sum() >= 1  # Gamma empty stage
    assert isinstance(caveats, list)


def test_normalize_empty_board():
    df, caveats = normalize_deals({"columns": [], "items": []})
    assert df.empty
    assert caveats


def test_normalize_deals_name_column_declared_but_title_in_item_name():
    """Regression: a board that declares a 'Name' column while monday.com returns
    the item title as the top-level item name (surfaced as __name) must NOT raise
    KeyError. This mirrors the actual 'Deals - Skylark Drones' board structure."""
    board = {
        "columns": ["Name", "Sector", "Amount", "Stage", "Owner"],
        "items": [
            {"__id": "1", "__name": "Solar Farm A", "Sector": "energy",
             "Amount": "$1,000,000", "Stage": "Negotiation", "Owner": "jane"},
            {"__id": "2", "__name": "Mine Survey", "Sector": "Mining",
             "Amount": "800k", "Stage": "Closed Won", "Owner": "john"},
        ],
    }
    df, caveats = normalize_deals(board)  # must not raise
    assert len(df) == 2
    # Name resolves from the item title, not the (empty) declared 'Name' column.
    assert df["deal_name"].tolist() == ["Solar Farm A", "Mine Survey"]
    assert df["value"].tolist() == [1_000_000.0, 800_000.0]
    assert set(df["stage_norm"]) == {"open", "won"}


def test_normalize_deals_no_name_and_no_item_title():
    """If neither a usable name column nor __name exists, deal_name is None
    (never a crash, never invented)."""
    board = {"columns": ["Sector", "Amount"],
             "items": [{"__id": "9", "Sector": "Energy", "Amount": "50000"}]}
    df, _ = normalize_deals(board)
    assert df["deal_name"].tolist() == [None]
    assert df["value"].tolist() == [50000.0]


def test_normalize_work_orders_name_column_declared():
    """Same KeyError regression on the Work Orders side."""
    board = {
        "columns": ["Name", "Customer", "Status", "End Date"],
        "items": [
            {"__id": "1", "__name": "WO-1", "Customer": "Acme",
             "Status": "In Progress", "End Date": "2020-01-01"},
        ],
    }
    df, _ = normalize_work_orders(board)  # must not raise
    assert df["work_order"].tolist() == ["WO-1"]
    assert df["status_norm"].tolist() == ["ongoing"]


def test_normalize_work_orders():
    board = {
        "columns": ["Work Order", "Customer", "Status", "End Date"],
        "items": [
            {"__id": "1", "__name": "WO1", "Work Order": "WO1", "Customer": "Acme", "Status": "In Progress", "End Date": "2020-01-01"},
            {"__id": "2", "__name": "WO2", "Work Order": "WO2", "Customer": "acme", "Status": "Completed", "End Date": "2024-01-01"},
        ],
    }
    df, caveats = normalize_work_orders(board)
    assert len(df) == 2
    assert (df["status_norm"] == "ongoing").sum() == 1


# --------------------------- analytics --------------------------- #
def test_deals_overview_and_risk():
    df, _ = normalize_deals(_deals_board())
    ov = analytics.deals_overview(df)
    assert ov["total"] == 3
    assert ov["won"] == 1
    ar = analytics.deals_at_risk(df)
    assert "count" in ar
    assert "open_count" in ar
    assert "assessable" in ar
    assert "signals_available" in ar


def test_at_risk_no_signals_reports_unassessable():
    """Live-data shape: open deals exist but NO probability/close/created fields.
    Must NOT invent risk, and must report the open deals as unassessable."""
    board = {
        "columns": ["Name", "Sector", "Amount", "Stage", "Owner"],
        "items": [
            {"__id": "1", "__name": "D1", "Sector": "Energy", "Amount": "500000", "Stage": "Negotiation", "Owner": "AK"},
            {"__id": "2", "__name": "D2", "Sector": "Mining", "Amount": "1200000", "Stage": "Proposal", "Owner": "JD"},
            {"__id": "3", "__name": "D3", "Sector": "Rail", "Amount": "", "Stage": "Lead", "Owner": ""},
        ],
    }
    df, _ = normalize_deals(board)
    ar = analytics.deals_at_risk(df)
    assert ar["count"] == 0            # no invented risk
    assert ar["open_count"] == 3
    assert ar["assessable"] == 0
    assert ar["unassessable"] == 3
    assert ar["signals_available"] is False


def test_at_risk_narration_no_signals(monkeypatch):
    """The at-risk answer must say open deals can't be reliably assessed rather
    than misleadingly claiming zero risk. Mirrors live shape (49 open, no signals)."""
    from unittest.mock import patch

    items = [{"__id": str(i), "__name": f"Deal {i}", "Sector": "Energy",
              "Amount": "500000", "Stage": "Negotiation", "Owner": "AK"} for i in range(49)]
    items += [{"__id": f"w{i}", "__name": f"Won {i}", "Amount": "100000", "Stage": "Closed Won"} for i in range(5)]
    deals = {"columns": ["Name", "Sector", "Amount", "Stage", "Owner"], "items": items}
    wos = {"columns": ["Name", "Status"], "items": [{"__id": "1", "__name": "WO", "Status": "Completed"}]}

    def fake(self, bid):
        return deals if bid.endswith("64337") else wos

    with patch.object(MondayClient, "get_board_items", fake):
        r = Agent().answer("Which deals are at risk?")

    ans = r["answer"].lower()
    assert r["intent"] == "at_risk"
    assert "49" in r["answer"]
    assert "assess" in ans          # "can't be reliably assessed"
    assert "probability" in ans and ("close-date" in ans or "close date" in ans)
    # Must not present a clean-bill-of-health phrasing.
    assert "no open deals are flagged at risk" not in ans


def test_at_risk_flags_when_signals_present():
    """When probability/close-date signals exist and breach thresholds, deals
    are flagged (existing behaviour preserved)."""
    from unittest.mock import patch

    deals = {"columns": ["Name", "Amount", "Stage", "Owner", "Probability", "Close Date"], "items": [
        {"__id": "1", "__name": "Big Deal", "Amount": "2000000", "Stage": "Negotiation",
         "Owner": "AK", "Probability": "15", "Close Date": "2020-01-01"},
        {"__id": "2", "__name": "Safe Deal", "Amount": "500000", "Stage": "Proposal",
         "Owner": "JD", "Probability": "80", "Close Date": "2027-01-01"},
    ]}
    wos = {"columns": ["Name", "Status"], "items": [{"__id": "1", "__name": "WO", "Status": "Completed"}]}

    def fake(self, bid):
        return deals if bid.endswith("64337") else wos

    with patch.object(MondayClient, "get_board_items", fake):
        r = Agent().answer("Which deals are at risk?")

    assert r["intent"] == "at_risk"
    assert any(k["label"] == "Deals At Risk" and k["value"] == "1" for k in r["kpis"])
    assert "Big Deal" in r["answer"]


def test_delayed_work_orders():
    board = {
        "columns": ["Work Order", "Status", "End Date"],
        "items": [
            {"__id": "1", "__name": "WO1", "Work Order": "WO1", "Status": "In Progress", "End Date": "2000-01-01"},
        ],
    }
    df, _ = normalize_work_orders(board)
    d = analytics.delayed_work_orders(df)
    assert d["count"] == 1
    assert d["orders"][0]["days_overdue"] > 0
    assert d["total"] == 1
    assert d["with_end_date"] == 1
    assert d["missing_end_date"] == 0


def test_delayed_reports_missing_end_dates_not_no_data():
    """When the board has work orders but none have valid end dates, the delayed
    response must explain that overdue can't be reliably identified due to
    missing end-date info — NOT claim 'No work-order data is available'."""
    from unittest.mock import patch

    items = [{"__id": str(i), "__name": f"WO-{i}", "Customer": "Acme",
              "Status": "In Progress", "End Date": ""} for i in range(175)]
    wos = {"columns": ["Name", "Customer", "Status", "End Date"], "items": items}
    deals = {"columns": ["Name", "Amount", "Stage"],
             "items": [{"__id": "1", "__name": "D", "Amount": "1000", "Stage": "Open"}]}

    def fake(self, bid):
        return deals if bid.endswith("64337") else wos

    with patch.object(MondayClient, "get_board_items", fake):
        r = Agent().answer("Which work orders are delayed?")

    ans = r["answer"].lower()
    assert r["intent"] == "delayed"
    assert "no work-order data is available" not in ans
    assert "reliably identified" in ans
    assert "175" in r["answer"]
    assert "end-date" in ans or "end date" in ans


def test_analytics_empty():
    empty = pd.DataFrame()
    assert analytics.deals_overview(empty)["total"] == 0
    assert analytics.highest_value_deals(empty) == []
    assert analytics.sector_performance(empty) == []
    assert analytics.work_orders_overview(empty)["total"] == 0


# --------------------------- intent routing --------------------------- #
@pytest.mark.parametrize("msg,expected", [
    ("How is our pipeline looking?", "pipeline"),
    ("Which deals are at risk?", "at_risk"),
    ("highest value open deals", "top_deals"),
    ("What are our highest-value open deals?", "top_deals"),
    ("show me our most valuable deals", "top_deals"),
    ("which sectors are strongest", "sector"),
    ("which work orders are delayed", "delayed"),
    ("compare deals and work orders", "compare"),
    ("give me a leadership update", "leadership"),
])
def test_intent_classification(msg, expected):
    assert Agent.classify(msg) == expected


def test_highest_value_open_deals_routes_and_filters():
    """Regression: 'What are our highest-value open deals?' must route to
    top_deals, return ONLY open deals, sorted by value descending, with deal
    name, stage, owner and value present. No hardcoded data — mocked board."""
    from unittest.mock import patch

    deals = {"columns": ["Name", "Sector", "Amount", "Stage", "Owner"], "items": [
        {"__id": "1", "__name": "Solar Farm A", "Sector": "energy", "Amount": "$1,200,000", "Stage": "Negotiation", "Owner": "JD"},
        {"__id": "2", "__name": "Mine Survey", "Sector": "Mining", "Amount": "800k", "Stage": "Closed Won", "Owner": "AK"},
        {"__id": "3", "__name": "Rail Inspect", "Sector": "Rail", "Amount": "2M", "Stage": "Proposal", "Owner": "JD"},
    ]}
    wos = {"columns": ["Name", "Status"], "items": [{"__id": "1", "__name": "WO", "Status": "Completed"}]}

    def fake(self, bid):
        return deals if bid.endswith("64337") else wos

    with patch.object(MondayClient, "get_board_items", fake):
        r = Agent().answer("What are our highest-value open deals?")

    assert r["intent"] == "top_deals"
    rows = r["table"]["rows"]
    deals_returned = [row[0] for row in rows]
    # Won deal excluded; only open deals present.
    assert "Mine Survey" not in deals_returned
    assert deals_returned == ["Rail Inspect", "Solar Farm A"]  # value-desc
    # Value, stage, owner columns are populated.
    assert rows[0][2] == "$2.00M"
    assert rows[0][3] == "Proposal"
    assert rows[0][4]  # owner present


# --------------------------- monday client errors --------------------------- #
def test_monday_client_requires_token():
    c = MondayClient(token="")
    with pytest.raises(MondayError):
        c.get_board_items("123")