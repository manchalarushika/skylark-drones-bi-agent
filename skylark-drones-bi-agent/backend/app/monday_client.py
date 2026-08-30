"""Read-only monday.com API client.

Uses the GraphQL v2 API. Handles authentication, pagination (via items_page /
cursor), rate limits, timeouts and error surfaces. This client NEVER issues a
mutation — only queries — so monday.com data is strictly read-only.
"""
import time
from typing import Any, Dict, List, Optional

import httpx

from .config import settings


class MondayError(Exception):
    """Raised for any monday.com integration failure. Message is user-safe
    (never contains the token or raw stack traces)."""


class MondayClient:
    def __init__(self, token: Optional[str] = None, url: Optional[str] = None):
        self.token = token if token is not None else settings.MONDAY_API_TOKEN
        self.url = url or settings.MONDAY_API_URL
        self._cache: Dict[str, Any] = {}
        self._cache_at: Dict[str, float] = {}

    # ------------------------------------------------------------------ #
    # Low-level request
    # ------------------------------------------------------------------ #
    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": self.token,
            "Content-Type": "application/json",
            "API-Version": "2023-10",
        }

    def _post(self, query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        if not self.token:
            raise MondayError(
                "Monday.com API token is not configured. Set MONDAY_API_TOKEN."
            )
        try:
            with httpx.Client(timeout=settings.HTTP_TIMEOUT) as client:
                resp = client.post(
                    self.url,
                    json={"query": query, "variables": variables},
                    headers=self._headers(),
                )
        except httpx.TimeoutException:
            raise MondayError("Monday.com request timed out. Please try again.")
        except httpx.RequestError:
            raise MondayError("Could not reach monday.com. Check connectivity.")

        if resp.status_code == 401:
            raise MondayError("Monday.com authentication failed. Check your API token.")
        if resp.status_code == 429:
            raise MondayError("Monday.com rate limit reached. Please retry shortly.")
        if resp.status_code >= 500:
            raise MondayError("Monday.com service error. Please try again later.")
        if resp.status_code != 200:
            raise MondayError(f"Monday.com returned HTTP {resp.status_code}.")

        try:
            data = resp.json()
        except ValueError:
            raise MondayError("Monday.com returned an invalid response.")

        if data.get("errors"):
            # Surface a generic message; details logged server-side only.
            msgs = "; ".join(e.get("message", "unknown") for e in data["errors"])
            if "not found" in msgs.lower() or "doesn't exist" in msgs.lower():
                raise MondayError("Requested monday.com board was not found.")
            raise MondayError("Monday.com query failed: " + msgs[:200])

        return data.get("data", {})

    # ------------------------------------------------------------------ #
    # Public: fetch a full board (with pagination + caching)
    # ------------------------------------------------------------------ #
    def get_board_items(self, board_id: str) -> Dict[str, Any]:
        """Return {board_name, columns, items[]} for a board.

        items[] is a list of {id, name, column_values:{title: text}} dicts.
        Cached for CACHE_TTL_SECONDS to limit API usage.
        """
        now = time.time()
        if (
            board_id in self._cache
            and now - self._cache_at.get(board_id, 0) < settings.CACHE_TTL_SECONDS
        ):
            return self._cache[board_id]

        # First page: board metadata + columns + first items_page.
        query = """
        query ($boardId: [ID!], $limit: Int!) {
          boards(ids: $boardId) {
            id
            name
            columns { id title type }
            items_page(limit: $limit) {
              cursor
              items {
                id
                name
                column_values { id text type ... on MirrorValue { display_value } }
              }
            }
          }
        }
        """
        data = self._post(query, {"boardId": [board_id], "limit": 100})
        boards = data.get("boards") or []
        if not boards:
            raise MondayError(f"Board {board_id} was not found or is inaccessible.")

        board = boards[0]
        columns = [
            {"id": c["id"], "title": c["title"], "type": c.get("type")}
            for c in (board.get("columns") or [])
        ]
        page = board.get("items_page") or {}
        raw_items = list(page.get("items") or [])
        cursor = page.get("cursor")

        # Follow the cursor for remaining pages.
        next_query = """
        query ($cursor: String!, $limit: Int!) {
          next_items_page(cursor: $cursor, limit: $limit) {
            cursor
            items {
              id
              name
              column_values { id text type ... on MirrorValue { display_value } }
            }
          }
        }
        """
        guard = 0
        while cursor and guard < 200:
            guard += 1
            nxt = self._post(next_query, {"cursor": cursor, "limit": 100})
            npage = nxt.get("next_items_page") or {}
            raw_items.extend(npage.get("items") or [])
            cursor = npage.get("cursor")

        col_title = {c["id"]: c["title"] for c in columns}
        items: List[Dict[str, Any]] = []
        for it in raw_items:
            row: Dict[str, Any] = {"__id": it.get("id"), "__name": it.get("name")}
            for cv in it.get("column_values") or []:
                title = col_title.get(cv.get("id"), cv.get("id"))
                # Prefer mirror display_value when present.
                val = cv.get("display_value")
                if val in (None, ""):
                    val = cv.get("text")
                row[title] = val
            items.append(row)

        result = {
            "board_id": board_id,
            "board_name": board.get("name"),
            "columns": [c["title"] for c in columns],
            "items": items,
            "count": len(items),
        }
        self._cache[board_id] = result
        self._cache_at[board_id] = now
        return result

    def ping(self) -> bool:
        """Lightweight connectivity/auth check."""
        self._post("query { me { id } }", {})
        return True
