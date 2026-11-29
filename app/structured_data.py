"""Schema.org JSON-LD builders for Fergie (Lighthouse Keeper).

Produces validator-clean JSON-LD for businesses (LocalBusiness subtypes,
OpeningHoursSpecification with seasonal bounds and holiday exceptions,
PostalAddress, GeoCoordinates, Offer), events (Event, Place/VirtualLocation,
Offer, status/attendance), community board posts (SocialMediaPosting), and
the town front door (WebSite + SearchAction).
"""
from __future__ import annotations

import json
import re
from datetime import date

from app.db import today_local

_SCHEMA_DAY = {
    "mon": "https://schema.org/Monday",
    "tue": "https://schema.org/Tuesday",
    "wed": "https://schema.org/Wednesday",
    "thu": "https://schema.org/Thursday",
    "fri": "https://schema.org/Friday",
    "sat": "https://schema.org/Saturday",
    "sun": "https://schema.org/Sunday",
}

_SUBCAT_SCHEMA_TYPE = {
    "bakery": "Bakery",
    "café": "CafeOrCoffeeShop",
    "tea room": "CafeOrCoffeeShop",
    "brewery": "Brewery",
    "cidery": "BarOrPub",
    "pub": "BarOrPub",
    "restaurant": "Restaurant",
    "diner": "Restaurant",
    "pizza": "Restaurant",
    "takeout": "FastFoodRestaurant",
    "ice cream & candy": "IceCreamShop",
    "hardware": "HardwareStore",
    "bookshop": "BookStore",
    "florist": "Florist",
    "grocery": "GroceryStore",
    "health food store": "GroceryStore",
    "furniture": "FurnitureStore",
    "auto repair": "AutoRepair",
    "hair salon": "HairSalon",
    "barber": "BarberShop",
    "dentist": "Dentist",
    "pharmacy": "Pharmacy",
    "medical clinic": "MedicalClinic",
    "optometrist": "Optician",
    "veterinarian": "VeterinaryCare",
    "bed & breakfast": "BedAndBreakfast",
    "inn": "Hotel",
    "campground": "Campground",
    "library": "Library",
    "museum": "Museum",
    "art gallery": "ArtGallery",
    "plumber": "Plumber",
    "electrician": "Electrician",
    "roofer": "RoofingContractor",
    "hvac": "HVACBusiness",
    "accountant": "AccountingService",
    "lawyer": "LegalService",
    "real estate": "RealEstateAgent",
    "insurance": "InsuranceAgency",
}

_CAT_SCHEMA_TYPE = {
    "food-drink": "FoodEstablishment",
    "shopping": "Store",
    "home-trades": "HomeAndConstructionBusiness",
    "health": "MedicalBusiness",
    "professional": "ProfessionalService",
    "auto-transport": "AutomotiveBusiness",
    "lodging-tourism": "LodgingBusiness",
    "personal-care": "HealthAndBeautyBusiness",
}

_EVENT_STATUS_MAP = {
    "scheduled": "https://schema.org/EventScheduled",
    "cancelled": "https://schema.org/EventCancelled",
    "postponed": "https://schema.org/EventPostponed",
    "rescheduled": "https://schema.org/EventRescheduled",
    "moved_online": "https://schema.org/EventMovedOnline",
}

_ATTENDANCE_MODE_MAP = {
    "in_person": "https://schema.org/OfflineEventAttendanceMode",
    "online": "https://schema.org/OnlineEventAttendanceMode",
    "mixed": "https://schema.org/MixedEventAttendanceMode",
}


def _schema_type_for_business(b: dict) -> str | list[str]:
    explicit = b.get("schema_type")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    if isinstance(explicit, list):
        cleaned = [str(x).strip() for x in explicit if str(x).strip()]
        if len(cleaned) == 1:
            return cleaned[0]
        if cleaned:
            return cleaned
    sub = (b.get("subcategory") or "").strip().lower()
    if sub in _SUBCAT_SCHEMA_TYPE:
        return _SUBCAT_SCHEMA_TYPE[sub]
    return _CAT_SCHEMA_TYPE.get(b.get("category") or "", "LocalBusiness")


def _seasonal_bounds(seasonal: dict | None, ref: date | None = None) -> tuple[str, str] | None:
    """Resolve MM-DD open_from/open_to into ISO (validFrom, validThrough)."""
    if not isinstance(seasonal, dict):
        return None
    raw_from = str(seasonal.get("open_from") or "").strip()
    raw_to = str(seasonal.get("open_to") or "").strip()
    if not re.fullmatch(r"\d{2}-\d{2}", raw_from) or not re.fullmatch(r"\d{2}-\d{2}", raw_to):
        return None
    today = ref or today_local()
    m1, d1 = int(raw_from[:2]), int(raw_from[3:])
    m2, d2 = int(raw_to[:2]), int(raw_to[3:])
    try:
        if (m1, d1) <= (m2, d2):
            start = date(today.year, m1, d1)
            end = date(today.year, m2, d2)
            if today > end:
                start = date(today.year + 1, m1, d1)
                end = date(today.year + 1, m2, d2)
        else:
            # Wraps across New Year (e.g., 10-15 to 03-31).
            if (today.month, today.day) <= (m2, d2):
                start = date(today.year - 1, m1, d1)
                end = date(today.year, m2, d2)
            else:
                start = date(today.year, m1, d1)
                end = date(today.year + 1, m2, d2)
    except ValueError:
        return None
    return start.isoformat(), end.isoformat()


def _opening_hours_specs(b: dict, ref: date | None = None) -> list[dict]:
    if (b.get("status") or "open") != "open":
        return []
    hours = b.get("hours") or {}
    bounds = _seasonal_bounds(b.get("seasonal"), ref=ref)
    specs: list[dict] = []
    for day_key, schema_day in _SCHEMA_DAY.items():
        spans = hours.get(day_key) or []
        for span in spans:
            if isinstance(span, (list, tuple)) and len(span) == 2 and span[0] and span[1]:
                entry = {
                    "@type": "OpeningHoursSpecification",
                    "dayOfWeek": schema_day,
                    "opens": str(span[0]),
                    "closes": str(span[1]),
                }
                if bounds:
                    entry["validFrom"] = bounds[0]
                    entry["validThrough"] = bounds[1]
                specs.append(entry)
    return specs


def _special_hours_specs(b: dict) -> list[dict]:
    if (b.get("status") or "open") != "open":
        return []
    specs: list[dict] = []
    for exc in b.get("hours_exceptions") or []:
        d = exc.get("date")
        if not d:
            continue
        if exc.get("closed"):
            specs.append({
                "@type": "OpeningHoursSpecification",
                "validFrom": d,
                "validThrough": d,
                "opens": "00:00",
                "closes": "00:00",
            })
        else:
            for span in (exc.get("hours") or exc.get("spans") or []):
                if isinstance(span, (list, tuple)) and len(span) == 2 and span[0] and span[1]:
                    specs.append({
                        "@type": "OpeningHoursSpecification",
                        "validFrom": d,
                        "validThrough": d,
                        "opens": str(span[0]),
                        "closes": str(span[1]),
                    })
    return specs


def business_jsonld(b: dict, page_url: str, ref: date | None = None) -> dict:
    """Build a Schema.org LocalBusiness (or subtype) JSON-LD dict."""
    doc: dict = {
        "@context": "https://schema.org",
        "@type": _schema_type_for_business(b),
        "@id": page_url,
        "name": b.get("name"),
        "url": page_url,
    }
    if b.get("description"):
        doc["description"] = b["description"]
    if (b.get("status") or "open") == "closed":
        # Schema.org has no "closed for good" property, so say it in the
        # description where crawlers and AI assistants read it.
        lead = " ".join(x for x in ("Permanently closed.", b.get("data_note")) if x)
        doc["description"] = f"{lead} {doc.get('description', '')}".strip()
    if b.get("phone"):
        doc["telephone"] = b["phone"]
    if b.get("price_level"):
        doc["priceRange"] = b["price_level"]

    addr = b.get("address") or {}
    if addr.get("street") or addr.get("town"):
        postal = {
            "@type": "PostalAddress",
            "addressLocality": addr.get("town") or "Fergie",
            "addressRegion": "ON",
            "addressCountry": "CA",
        }
        if addr.get("street"):
            postal["streetAddress"] = addr["street"]
        if addr.get("postal_code"):
            postal["postalCode"] = addr["postal_code"]
        doc["address"] = postal

    geo = b.get("geo") or {}
    if geo.get("lat") is not None and geo.get("lon") is not None:
        doc["geo"] = {
            "@type": "GeoCoordinates",
            "latitude": geo["lat"],
            "longitude": geo["lon"],
        }

    same_as = []
    if b.get("website"):
        same_as.append(b["website"])
    for link in (b.get("social") or {}).values():
        if link:
            same_as.append(link)
    if same_as:
        doc["sameAs"] = same_as

    hours = _opening_hours_specs(b, ref=ref)
    if hours:
        doc["openingHoursSpecification"] = hours
    special = _special_hours_specs(b)
    if special:
        doc["specialOpeningHoursSpecification"] = special

    payments = b.get("payment") or b.get("payment_methods")
    if payments:
        doc["paymentAccepted"] = ", ".join(str(p) for p in payments)
    if b.get("languages"):
        doc["knowsLanguage"] = list(b["languages"])
    if b.get("cuisine"):
        doc["servesCuisine"] = list(b["cuisine"])
    if b.get("area_served"):
        doc["areaServed"] = b["area_served"]

    deals = b.get("deals") or []
    if deals:
        offers = []
        for d in deals:
            if not d.get("text"):
                continue
            offer: dict = {"@type": "Offer", "description": d["text"]}
            if d.get("starts"):
                offer["validFrom"] = d["starts"]
            if d.get("ends"):
                offer["validThrough"] = d["ends"]
            if d.get("url"):
                offer["url"] = d["url"]
            offers.append(offer)
        if offers:
            doc["makesOffer"] = offers

    if b.get("booking_url"):
        doc["potentialAction"] = {
            "@type": "ReserveAction",
            "target": b["booking_url"],
        }

    return doc


def event_jsonld(e: dict, page_url: str) -> dict:
    """Build a Schema.org Event JSON-LD dict."""
    mode = e.get("attendance_mode") or "in_person"
    is_online = mode == "online"
    is_mixed = mode == "mixed"
    status_key = (e.get("event_status") or "scheduled").strip().lower()
    doc: dict = {
        "@context": "https://schema.org",
        "@type": "Event",
        "@id": page_url,
        "name": e.get("title"),
        "url": page_url,
        "eventStatus": _EVENT_STATUS_MAP.get(status_key, _EVENT_STATUS_MAP["scheduled"]),
        "eventAttendanceMode": _ATTENDANCE_MODE_MAP.get(mode, _ATTENDANCE_MODE_MAP["in_person"]),
    }
    if e.get("description"):
        doc["description"] = e["description"]
    if e.get("starts"):
        doc["startDate"] = e["starts"]
    if e.get("ends"):
        doc["endDate"] = e["ends"]
    if e.get("previous_starts") and status_key == "rescheduled":
        doc["previousStartDate"] = e["previous_starts"]

    physical = {
        "@type": "Place",
        "name": e.get("venue_name") or e.get("location_text") or "Fergie, Ontario",
        "address": {
            "@type": "PostalAddress",
            "addressLocality": "Fergie",
            "addressRegion": "ON",
            "addressCountry": "CA",
        },
    }
    virtual = {
        "@type": "VirtualLocation",
        "url": e.get("online_url") or page_url,
    }
    if is_online:
        doc["location"] = virtual
    elif is_mixed:
        doc["location"] = [physical, virtual]
    else:
        doc["location"] = physical

    if e.get("organizer_name"):
        doc["organizer"] = {
            "@type": "Organization",
            "name": e["organizer_name"],
        }

    if e.get("is_free"):
        doc["isAccessibleForFree"] = True
        doc["offers"] = {
            "@type": "Offer",
            "price": 0,
            "priceCurrency": "CAD",
            "availability": "https://schema.org/InStock",
            "url": e.get("rsvp_url") or page_url,
        }
    elif e.get("tickets"):
        offers = []
        for t in e["tickets"]:
            offers.append({
                "@type": "Offer",
                "name": t.get("name") or "Admission",
                "price": t.get("price", 0),
                "priceCurrency": t.get("currency") or "CAD",
                "availability": "https://schema.org/InStock",
                "url": e.get("rsvp_url") or page_url,
            })
        doc["offers"] = offers

    return doc


def board_post_jsonld(post: dict, page_url: str, author_name: str | None = None) -> dict:
    """Build a Schema.org SocialMediaPosting JSON-LD dict for an approved board post."""
    doc: dict = {
        "@context": "https://schema.org",
        "@type": "SocialMediaPosting",
        "@id": page_url,
        "headline": post.get("title"),
        "url": page_url,
    }
    if post.get("body"):
        doc["articleBody"] = post["body"]
    if post.get("created"):
        doc["datePublished"] = post["created"]
    if author_name:
        doc["author"] = {"@type": "Person", "name": author_name}
    if post.get("kind_label"):
        doc["articleSection"] = post["kind_label"]
    return doc


def website_jsonld(town_name: str, base_url: str) -> dict:
    """Build a Schema.org WebSite + SearchAction JSON-LD dict for the town portal."""
    root = base_url.rstrip("/")
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": f"{town_name}, Ontario",
        "url": root + "/",
        "potentialAction": {
            "@type": "SearchAction",
            "target": f"{root}/search?q={{search_term_string}}",
            "query-input": "required name=search_term_string",
        },
    }


def to_jsonld_script(data: dict) -> str:
    """Serialize safely for embedding inside <script type="application/ld+json">."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return re.sub(r"</", "<\\/", raw)
