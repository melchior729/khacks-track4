"""Lighthouse Keeper structured data & discovery endpoint tests."""
import json
import re
import xml.etree.ElementTree as ET


def _extract_jsonld(html: str) -> dict:
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert m, "missing application/ld+json script tag"
    return json.loads(m.group(1))


def test_business_jsonld_complete_and_typed(anon_client):
    html = anon_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    doc = _extract_jsonld(html)
    assert doc["@context"] == "https://schema.org"
    assert doc["@type"] == "Bakery"
    assert doc["name"] == "Bannock Bakehouse"
    assert doc["address"]["@type"] == "PostalAddress"
    assert doc["address"]["addressCountry"] == "CA"
    assert doc["geo"]["@type"] == "GeoCoordinates"
    assert len(doc["openingHoursSpecification"]) > 0
    assert doc["makesOffer"][0]["@type"] == "Offer"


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


def test_event_jsonld(anon_client):
    html = anon_client.get("/events/evt_001").get_data(as_text=True)
    doc = _extract_jsonld(html)
    assert doc["@context"] == "https://schema.org"
    assert doc["@type"] == "Event"
    assert doc["startDate"]
    assert doc["location"]["@type"] in ("Place", "VirtualLocation")


def test_landing_website_jsonld(anon_client):
    doc = _extract_jsonld(anon_client.get("/").get_data(as_text=True))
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


def test_jsonld_uses_the_seed_fields(anon_client):
    """Changed holiday hours ("hours"), payment ("payment") and the seed's own
    schema.org type all reach the JSON-LD."""
    doc = _extract_jsonld(anon_client.get("/business/old-stone-mill").get_data(as_text=True))
    special = {(s["validFrom"], s["opens"], s["closes"]) for s in doc["specialOpeningHoursSpecification"]}
    assert ("2026-12-24", "09:00", "15:00") in special  # "Closing early", not dropped
    assert ("2026-12-25", "00:00", "00:00") in special  # closed all day
    assert "Cash" in doc["paymentAccepted"] and "Debit" in doc["paymentAccepted"]
    doc = _extract_jsonld(anon_client.get("/business/riverside-players").get_data(as_text=True))
    assert doc["@type"] == ["TheaterGroup", "LocalBusiness"]


def test_jsonld_bounds_seasonal_hours_to_the_season(anon_client):
    doc = _extract_jsonld(anon_client.get("/business/fergie-fish-and-chips").get_data(as_text=True))
    weekly = doc["openingHoursSpecification"]
    assert weekly and all(s["validFrom"].endswith("-04-15") and s["validThrough"].endswith("-10-15") for s in weekly)
    # Holiday hours in December don't apply while it's closed for the season.
    assert not doc.get("specialOpeningHoursSpecification")
