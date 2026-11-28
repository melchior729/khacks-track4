"""Open-now logic: weekly hours, overnight spans, exceptions, seasonal bounds.

Pure functions from app.db — the town's truth engine. America/Toronto times.
All datetimes passed are naive and treated as Toronto local (same rule the
route code uses), so no tz gymnastics in the tests.
"""
import sys
from datetime import date, datetime, time

sys.path.insert(0, ".")

from app.db import hours_for_date, parse_business_time, within_seasonal  # noqa: E402, F401
from app.db import open_now  # noqa: E402


def _biz(hours=None, seasonal=None, status="open", exceptions=None):
    return {
        "status": status,
        "seasonal": seasonal,
        "hours": hours or {},
        "hours_exceptions": exceptions or [],
    }


# -- parse -------------------------------------------------------------------

def test_parse_business_time():
    assert parse_business_time("07:00") == time(7, 0)
    assert parse_business_time("17:30") == time(17, 30)


# -- weekly hours ------------------------------------------------------------

def test_open_midweek_simple():
    biz = _biz(hours={"wed": [["07:00", "17:00"]]})
    assert open_now(biz, datetime(2026, 11, 18, 14, 0))["open"] is True
    assert open_now(biz, datetime(2026, 11, 18, 5, 0))["open"] is False
    assert "until 17:00" in open_now(biz, datetime(2026, 11, 18, 14, 0))["status_line"]


def test_closed_day():
    biz = _biz(hours={"mon": [], "tue": [["07:00", "17:00"]]})
    # 2026-11-16 is a Monday, 2026-11-17 the Tuesday.
    assert open_now(biz, datetime(2026, 11, 16, 12, 0))["open"] is False
    assert open_now(biz, datetime(2026, 11, 17, 12, 0))["open"] is True


# -- overnight wrap ----------------------------------------------------------

def test_overnight_wraps():
    """22:00-02:00 Friday spans midnight: Saturday 01:30 is still 'open'."""
    biz = _biz(hours={"fri": [["22:00", "02:00"]]})
    # Friday 2026-11-20 23:30 -> open.
    assert open_now(biz, datetime(2026, 11, 20, 23, 30))["open"] is True
    # Saturday 2026-11-21 01:30 -> still open via Friday's spill.
    assert open_now(biz, datetime(2026, 11, 21, 1, 30))["open"] is True
    # Saturday afternoon -> closed.
    assert open_now(biz, datetime(2026, 11, 21, 12, 0))["open"] is False


# -- one-day exceptions --------------------------------------------------------

def test_exception_closed_day():
    biz = _biz(
        hours={"wed": [["07:00", "17:00"]]},
        exceptions=[{"date": "2026-12-23", "closed": True}],
    )
    # Wednesday Dec 23 would normally be open; the exception closes it.
    assert open_now(biz, datetime(2026, 12, 23, 10, 0))["open"] is False
    # Other Wednesdays stay open.
    assert open_now(biz, datetime(2026, 12, 30, 10, 0))["open"] is True


def test_exception_special_hours():
    biz = _biz(
        hours={"thu": [["07:00", "17:00"]]},
        exceptions=[{"date": "2026-12-24", "hours": [["09:00", "12:00"]]}],
    )
    # Christmas Eve: short day.
    assert open_now(biz, datetime(2026, 12, 24, 10, 0))["open"] is True
    assert open_now(biz, datetime(2026, 12, 24, 14, 0))["open"] is False


# -- seasonal ----------------------------------------------------------------

def test_seasonal_bounds_in_season():
    biz = _biz(seasonal={"open_from": "05-01", "open_to": "10-15"},
               hours={"sat": [["08:00", "18:00"]], "mon": []})
    assert open_now(biz, datetime(2026, 6, 20, 12, 0))["open"] is True


def test_seasonal_bounds_out_of_season():
    biz = _biz(seasonal={"open_from": "05-01", "open_to": "10-15"},
               hours={"sat": [["08:00", "18:00"]], "mon": []})
    # Saturday Nov 21 is within hours, but out of season.
    assert open_now(biz, datetime(2026, 11, 21, 12, 0))["open"] is False
    assert "season" in open_now(biz, datetime(2026, 11, 21, 12, 0))["status_line"]


def test_seasonal_wraps_new_year():
    """Ski hill open Nov 1 -> Mar 31: January counts as in-season."""
    biz = _biz(seasonal={"open_from": "11-01", "open_to": "03-31"},
               hours={"sat": [["08:00", "18:00"]], "mon": []})
    assert open_now(biz, datetime(2026, 1, 17, 12, 0))["open"] is True
    assert open_now(biz, datetime(2026, 7, 18, 12, 0))["open"] is False


# -- degenerate shapes ---------------------------------------------------------

def test_permanently_closed_never_open():
    biz = _biz(status="closed_permanently",
               hours={"mon": [["09:00", "17:00"]], "tue": [], "wed": [],
                      "thu": [], "fri": [], "sat": [], "sun": []})
    assert open_now(biz, datetime(2026, 11, 16, 10, 0))["open"] is False


def test_no_hours_published_open_is_none():
    biz = _biz()
    r = open_now(biz, datetime(2026, 11, 18, 10, 0))
    assert r["open"] is None
    assert "No published hours" in r["status_line"]


def test_seasonal_no_hours_bounded():
    biz = _biz(seasonal={"open_from": "05-01", "open_to": "10-15"})
    r = open_now(biz, datetime(2026, 11, 18, 10, 0))
    assert r["open"] is False and "season" in r["status_line"]


# -- real seed businesses through the pure function ----------------------------

def test_seed_bakehouse_opennow_is_bool_dict():
    from app.db import Town
    b = Town().get_business("bannock-bakehouse")
    assert b is not None
    r = open_now(b)
    assert isinstance(r["open"], bool)
    assert r["checked_at"]


def test_seed_campground_seasonal_november_closed():
    from app.db import Town
    b = Town().get_business("bannock-gorge-campground")
    # Campground runs 05-01..10-15; a November noon must say closed-for-season.
    r = open_now(b, datetime(2026, 11, 21, 12, 0))
    assert r["open"] is False
    assert "season" in r["status_line"].lower()


def test_within_seasonal_function():
    assert within_seasonal({"seasonal": None}, date(2026, 1, 1)) is True
    assert within_seasonal({"seasonal": {"open_from": "05-01", "open_to": "10-15"}},
                           date(2026, 7, 1)) is True
    assert within_seasonal({"seasonal": {"open_from": "05-01", "open_to": "10-15"}},
                           date(2026, 12, 1)) is False
