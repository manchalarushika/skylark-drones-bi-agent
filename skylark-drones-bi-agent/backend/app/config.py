"""Application configuration loaded from environment variables.

All secrets and environment-specific values live here. Nothing is hardcoded
except sensible fallbacks for the two known board IDs (still overridable).
"""
import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    # --- Monday.com ---
    MONDAY_API_TOKEN: str = os.getenv("MONDAY_API_TOKEN", "")
    MONDAY_API_URL: str = os.getenv("MONDAY_API_URL", "https://api.monday.com/v2")
    # Board IDs are configurable but default to the assignment boards.
    DEALS_BOARD_ID: str = os.getenv("DEALS_BOARD_ID", "5030964337")
    WORK_ORDERS_BOARD_ID: str = os.getenv("WORK_ORDERS_BOARD_ID", "5030965488")

    # --- AI / LLM ---
    # Provider-agnostic. Supports "anthropic" or "openai".
    AI_PROVIDER: str = os.getenv("AI_PROVIDER", "anthropic").lower()
    AI_API_KEY: str = os.getenv("AI_API_KEY", "")
    AI_MODEL: str = os.getenv(
        "AI_MODEL",
        "claude-3-5-sonnet-20241022" if os.getenv("AI_PROVIDER", "anthropic").lower() == "anthropic"
        else "gpt-4o-mini",
    )

    # --- Server ---
    # Comma-separated list of allowed CORS origins.
    CORS_ORIGINS: list = [
        o.strip()
        for o in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:3000").split(",")
        if o.strip()
    ]

    # In-memory cache TTL for board data (seconds). Reduces API calls.
    CACHE_TTL_SECONDS: int = int(os.getenv("CACHE_TTL_SECONDS", "120"))

    HTTP_TIMEOUT: int = int(os.getenv("HTTP_TIMEOUT", "30"))

    @property
    def monday_configured(self) -> bool:
        return bool(self.MONDAY_API_TOKEN)

    @property
    def ai_configured(self) -> bool:
        return bool(self.AI_API_KEY)


settings = Settings()
