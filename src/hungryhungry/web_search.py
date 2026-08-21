"""Web search utility for enriching merchant context during categorization.

Sends merchant names to DuckDuckGo to identify what kind of business they are
(restaurant, store, service, etc.), which helps the local LLM categorize
transactions it hasn't seen before. Results are cached in the database so each
merchant is only searched once.
"""

from __future__ import annotations

from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)


def _do_search(query: str) -> str | None:
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS

        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=3))
            if not results:
                return None
            snippets = []
            for r in results[:3]:
                title = r.get("title", "")
                body = r.get("body", "")
                snippet = f"{title}: {body}" if title else body
                if snippet:
                    snippets.append(snippet[:200])
            return " | ".join(snippets) if snippets else None
    except ImportError:
        logger.warning("duckduckgo_search not installed, skipping web search")
        return None
    except Exception:
        logger.warning(f"Web search failed for '{query}'", exc_info=True)
        return None


def search_merchants_batch(conn, raw_names: list[str]) -> dict[str, str]:
    """Search for multiple merchants, using cache when available.
    Returns {raw_name: context} for merchants with results."""
    if not raw_names:
        return {}

    results: dict[str, str] = {}
    to_search: list[str] = []

    for name in raw_names:
        cached = conn.execute(
            "SELECT context FROM merchant_web_context WHERE raw_name = ?",
            (name,),
        ).fetchone()
        if cached is not None:
            if cached["context"]:
                results[name] = cached["context"]
        else:
            to_search.append(name)

    for name in to_search:
        context = _do_search(name)
        conn.execute(
            "INSERT OR REPLACE INTO merchant_web_context (raw_name, context) VALUES (?, ?)",
            (name, context),
        )
        if context:
            results[name] = context

    if to_search:
        conn.commit()

    return results
