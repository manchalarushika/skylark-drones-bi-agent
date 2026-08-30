"""Pydantic request/response models for the API."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    # Optional conversation history for multi-turn context.
    history: List[Dict[str, str]] = Field(default_factory=list)


class KPI(BaseModel):
    label: str
    value: str
    hint: Optional[str] = None


class ChatResponse(BaseModel):
    answer: str
    intent: str
    kpis: List[KPI] = Field(default_factory=list)
    table: Optional[Dict[str, Any]] = None  # {columns: [...], rows: [[...]]}
    chart: Optional[Dict[str, Any]] = None  # {type, labels, series}
    caveats: List[str] = Field(default_factory=list)
    data_source: str = "monday.com (read-only)"


class HealthResponse(BaseModel):
    status: str
    monday_configured: bool
    ai_configured: bool
    deals_board_id: str
    work_orders_board_id: str
