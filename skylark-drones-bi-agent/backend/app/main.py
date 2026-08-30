"""FastAPI application entrypoint for the Skylark Drones BI Agent."""
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .agent import Agent
from .config import settings
from .models import ChatRequest, ChatResponse, HealthResponse, KPI
from .monday_client import MondayClient, MondayError

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("skylark-bi")

app = FastAPI(title="Skylark Drones BI Agent", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_agent = Agent()


@app.get("/")
def root():
    return {"service": "Skylark Drones BI Agent", "status": "ok", "docs": "/docs"}


@app.get("/api/health", response_model=HealthResponse)
def health():
    return HealthResponse(
        status="ok",
        monday_configured=settings.monday_configured,
        ai_configured=settings.ai_configured,
        deals_board_id=settings.DEALS_BOARD_ID,
        work_orders_board_id=settings.WORK_ORDERS_BOARD_ID,
    )


@app.get("/api/connection")
def connection_test():
    """Verify monday.com auth without exposing the token."""
    if not settings.monday_configured:
        return {"connected": False, "reason": "MONDAY_API_TOKEN not configured."}
    try:
        MondayClient().ping()
        return {"connected": True}
    except MondayError as e:
        return {"connected": False, "reason": str(e)}


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    # Input validation is handled by pydantic; add a safety guard.
    message = (req.message or "").strip()
    if not message:
        return ChatResponse(answer="Please enter a question.", intent="empty")
    if not settings.monday_configured:
        return ChatResponse(
            answer="The monday.com API token is not configured on the server, so I can't read live data yet. "
                   "Please set MONDAY_API_TOKEN and try again.",
            intent="config_error",
        )
    try:
        result = _agent.answer(message, req.history)
        return ChatResponse(
            answer=result["answer"],
            intent=result["intent"],
            kpis=[KPI(**k) for k in result.get("kpis", [])],
            table=result.get("table"),
            chart=result.get("chart"),
            caveats=result.get("caveats", []),
        )
    except MondayError as e:
        logger.warning("Monday error: %s", e)
        return ChatResponse(answer=f"I couldn't read the monday.com data: {e}", intent="monday_error")
    except Exception as e:  # never leak stack traces to the client
        logger.exception("Unexpected error")
        return ChatResponse(
            answer="Something went wrong while analyzing the data. Please try again.",
            intent="server_error",
        )


@app.get("/api/examples")
def examples():
    return {
        "questions": [
            "How is our pipeline looking?",
            "Which deals are at risk?",
            "What are our highest-value open deals?",
            "Which sectors have the strongest pipeline?",
            "Which work orders are delayed?",
            "What are our operational risks?",
            "Compare deals and work orders.",
            "Give me a leadership update.",
        ]
    }
