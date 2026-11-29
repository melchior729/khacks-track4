"""Fergie Plus: the deeper traffic analytics a business owner can pay for.

What it is not: Plus never changes where or how a business shows up. There
is no badge, and directory, search and AI ordering stay the same for everyone
(REQUIREMENTS.md: "Paying never puts one business in place of another's
listing"; PRINCIPLES.md 5: "Fair to every business").

Nothing is charged for real (REQUIREMENTS.md, Out of scope: "Track what's
owed and show it clearly"). An owner asks, an admin approves, and from the
day of approval each month started is owed until the owner cancels.
"""
from __future__ import annotations

from datetime import date

PRICE_PER_MONTH = 15  # dollars

BENEFITS = [
    ("What Stands Out", "Plain-language findings, like which visitors contact you most and how many searches you win."),
    ("How They Found You", "Search engines, AI assistants, social media or QR codes, and which of them become leads."),
    ("Where Visitors Are From", "In Fergie, nearby towns or farther away, and which Fergie neighbourhoods."),
    ("Popular Times", "The days and times people look you up, so you know when to post a deal."),
    ("What They Searched", "The Fergie searches that led to your page, and your share of each."),
    ("Signed In or Not", "How many visits came from signed-in residents, and from phones or computers."),
]


def months_billed(start: date, end: date) -> int:
    """Months started from `start` through `end`, counting the first day."""
    if end < start:
        return 0
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day >= start.day:
        months += 1
    return max(months, 1)


def owed(subscription: dict, today: date) -> int:
    """Dollars owed for one subscription, as of today."""
    if not subscription.get("started_on"):
        return 0
    start = date.fromisoformat(subscription["started_on"])
    end = date.fromisoformat(subscription["ended_on"]) if subscription.get("ended_on") else today
    return months_billed(start, end) * PRICE_PER_MONTH
