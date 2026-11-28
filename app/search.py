"""Search seam for the Fergie town portal.

One entry point::

    from app.search import search
    results = search(repositories, query)

``repositories`` is the Town object from ``app.db`` (businesses, events,
notices and board posts all live there). Other agents can extend or replace
this module — call it from your code rather than re-implementing search, and
keep this signature stable: it is the seam agents C and D build on.

Matching is a simple case-insensitive substring over the searchable text of
each dataset, newest-first within each result type.
"""
from __future__ import annotations

from typing import Any


def _contains(haystack: str, needle: str) -> bool:
    return needle in (haystack or "").lower()


def search_businesses(repositories, query: str) -> list[dict]:
    """Businesses matching a free-text query (overlay-aware)."""
    return repositories.search_businesses(q=query or "")


def search_events(repositories, query: str) -> list[dict]:
    """Events matching a free-text query, soonest first."""
    return repositories.search_events(query or "")


def search_notices(repositories, query: str) -> list[dict]:
    """Official notices matching a free-text query, newest first."""
    return repositories.search_notices(query or "")


def search_posts(repositories, query: str) -> list[dict]:
    """Approved board posts matching a free-text query, newest first."""
    return repositories.search_posts(query or "", approved_only=True)


def search(repositories, query: str) -> dict[str, Any]:
    """The search seam: query every dataset, return typed result groups.

    Returns::

        {
            "query": str,
            "counts": {"businesses": n, "events": n, "notices": n, "posts": n},
            "businesses": [...],   # sorted A-Z
            "events": [...],       # soonest first
            "notices": [...],      # newest first
            "posts": [...],        # newest first
            "total": int,
        }

    Anything that needs custom ranking (Agent D's analytics, Agent C's SEO
    boost, etc.) should wrap or replace this function rather than touch the
    callers.
    """
    businesses = search_businesses(repositories, query)
    events = search_events(repositories, query)
    notices = search_notices(repositories, query)
    posts = search_posts(repositories, query)
    counts = {
        "businesses": len(businesses),
        "events": len(events),
        "notices": len(notices),
        "posts": len(posts),
    }
    return {
        "query": query or "",
        "counts": counts,
        "businesses": businesses,
        "events": events,
        "notices": notices,
        "posts": posts,
        "total": sum(counts.values()),
    }
