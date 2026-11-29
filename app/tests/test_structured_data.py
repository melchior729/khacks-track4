"""Lighthouse Keeper structured data & discovery endpoint tests."""
import json
import re
import xml.etree.ElementTree as ET
from datetime import date

from app.structured_data import business_jsonld, event_jsonld


def _extract_jsonld(html: str) -> dict:
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert m, "missing application/ld+json script tag"
    return json.loads(m.group(1))


def test_business_jsonld_complete_and_typed(anon_client):
    html = anon_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    assert '<link rel="canonical" href="http://localhost/business/bannock-bakehouse">' in html
    doc = _extract_jsonld(html)
    assert doc["@context"] == "https://schema.org"
    assert doc["@type"] == "Bakery"
    assert doc["name"] == "Bannock Bakehouse"
    assert doc["address"]["@type"] == "PostalAddress"
    assert doc["address"]["addressCountry"] == "CA"
    assert doc["geo"]["@type"] == "GeoCoordinates"
    assert len(doc["openingHoursSpecification"]) > 0
    assert doc["makesOffer"][0]["@type"] == "Offer"


def test_business_jsonld_uses_seed_schema_type_payment_exceptions_and_seasonality(anon_client, runtime_db):
    # Non-closed holiday hours exception (Christmas Eve 09:00-15:00) + closed Christmas Day
    mill_html = anon_client.get("/business/old-stone-mill").get_data(as_text=True)
    mill = _extract_jsonld(mill_html)
    specials = {s["validFrom"]: s for s in mill.get("specialOpeningHoursSpecification") or []}
    assert specials["2026-12-24"]["opens"] == "09:00"
    assert specials["2026-12-24"]["closes"] == "15:00"
    assert specials["2026-12-25"]["opens"] == "00:00"
    assert specials["2026-12-25"]["closes"] == "00:00"

    # paymentAccepted from seed 'payment' field
    thistle = _extract_jsonld(anon_client.get("/business/thistle-and-thorn").get_data(as_text=True))
    assert "cash" in thistle["paymentAccepted"] and "debit" in thistle["paymentAccepted"]

    # Seasonal business attaches validFrom / validThrough to OpeningHoursSpecification
    fish = business_jsonld(
        runtime_db.get_business("fergie-fish-and-chips"),
        "http://localhost/business/fergie-fish-and-chips",
        ref=date(2026, 11, 29),
    )
    assert len(fish["openingHoursSpecification"]) > 0
    assert all(
        s["validFrom"] == "2027-04-15" and s["validThrough"] == "2027-10-15"
        for s in fish["openingHoursSpecification"]
    )

    # Multi-type schema_type from seed data preserved cleanly
    vet = next(b for b in runtime_db.businesses.values() if isinstance(b.get("schema_type"), list))
    vet_doc = business_jsonld(vet, f"http://localhost/business/{vet['id']}")
    assert vet_doc["@type"] == vet["schema_type"]


def test_business_jsonld_edge_cases(anon_client):
    # Permanently closed: never publishes fake opening hours
    closed = _extract_jsonld(
        anon_client.get("/business/second-look-vintage").get_data(as_text=True)
    )
    assert "openingHoursSpecification" not in closed

    # No hours published: omits openingHoursSpecification cleanly
    no_hrs = _extract_jsonld(
        anon_client.get("/business/fergie-roofing").get_data(as_text=True)
    )
    assert no_hrs["@type"] == "RoofingContractor"
    assert "openingHoursSpecification" not in no_hrs


def test_every_seed_business_produces_valid_jsonld(runtime_db):
    for bid, b in runtime_db.businesses.items():
        doc = business_jsonld(b, f"http://localhost/business/{bid}")
        assert doc["@context"] == "https://schema.org"
        assert doc["@type"]
        assert doc["name"] == b["name"]
        assert doc["url"] == f"http://localhost/business/{bid}"


def test_event_jsonld(anon_client):
    html = anon_client.get("/events/evt_001").get_data(as_text=True)
    doc = _extract_jsonld(html)
    assert doc["@context"] == "https://schema.org"
    assert doc["@type"] == "Event"
    assert doc["startDate"]
    assert doc["location"]["@type"] in ("Place", "VirtualLocation")

    # Status and mixed attendance mapping
    mixed = event_jsonld(
        {
            "title": "Town Hall",
            "event_status": "cancelled",
            "attendance_mode": "mixed",
            "venue_name": "Town Hall",
            "online_url": "https://fergie.example/stream",
        },
        "http://localhost/events/evt_test",
    )
    assert mixed["eventStatus"] == "https://schema.org/EventCancelled"
    assert mixed["eventAttendanceMode"] == "https://schema.org/MixedEventAttendanceMode"
    assert isinstance(mixed["location"], list) and len(mixed["location"]) == 2


def test_board_post_jsonld_approved_only(anon_client, resident_client):
    html = anon_client.get("/board/post_001").get_data(as_text=True)
    doc = _extract_jsonld(html)
    assert doc["@type"] == "SocialMediaPosting"
    assert doc["headline"] and doc["url"] == "http://localhost/board/post_001"

    # Pending post does not emit public JSON-LD
    r = resident_client.post(
        "/board/post",
        data={"kind": "general", "title": "Pending Post JSONLD", "body": "Waiting for approval."},
        follow_redirects=True,
    )
    assert 'application/ld+json' not in r.get_data(as_text=True)


def test_landing_website_jsonld(anon_client):
    html = anon_client.get("/").get_data(as_text=True)
    assert '<link rel="canonical" href="http://localhost/">' in html
    doc = _extract_jsonld(html)
    assert doc["@type"] == "WebSite"
    assert doc["potentialAction"]["@type"] == "SearchAction"


def test_discovery_endpoints(anon_client):
    robots = anon_client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Sitemap:" in robots.get_data(as_text=True)

    sm = anon_client.get("/sitemap.xml")
    assert sm.status_code == 200
    root = ET.fromstring(sm.get_data(as_text=True))
    locs = [el.text for el in root.iter() if el.tag.endswith("loc")]
    assert any(u.endswith("/business/bannock-bakehouse") for u in locs)

    llms = anon_client.get("/llms.txt")
    assert llms.status_code == 200
    assert "Fergie" in llms.get_data(as_text=True)


def test_closed_business_says_so_to_crawlers_and_ai(anon_client, runtime_db):
    """A business that closed for good must not look open anywhere a machine reads it."""
    from app.public_slice import PublicSlice

    doc = _extract_jsonld(anon_client.get("/business/second-look-vintage").get_data(as_text=True))
    assert doc["description"].startswith("Permanently closed. Closed in June 2026.")
    assert "openingHoursSpecification" not in doc
    out = PublicSlice(runtime_db).call_tool("get_business", {"business_id": "second-look-vintage"})
    assert out["open_now"] is False and out["status"] == "Permanently closed"
    assert out["this_week_hours"] is None, "no weekly hours for a closed shop"
    assert out["closure_note"] == "Closed in June 2026."
