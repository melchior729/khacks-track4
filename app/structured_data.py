"""Schema.org JSON-LD builders for Fergie (Lighthouse Keeper).

Produces validator-clean JSON-LD for businesses (LocalBusiness subtypes,
OpeningHoursSpecification, PostalAddress, GeoCoordinates, Offer), events
(Event, Place, Offer), and the town front door (WebSite + SearchAction).
"""
from __future__ import annotations

import json
import re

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


def _schema_type_for_business(b: dict) -> str:
    sub = (b.get("subcategory") or "").strip().lower()
    if sub in _SUBCAT_SCHEMA_TYPE:
        return _SUBCAT_SCHEMA_TYPE[sub]
    return _CAT_SCHEMA_TYPE.get(b.get("category") or "", "LocalBusiness")


def _opening_hours_specs(b: dict) -> list[dict]:
    if (b.get("status") or "open") != "open":
        return []
    hours = b.get("hours") or {}
    specs: list[dict] = []
    for day_key, schema_day in _SCHEMA_DAY.items():
        spans = hours.get(day_key) or []
        for span in spans:
            if isinstance(span, (list, tuple)) and len(span) == 2 and span[0] and span[1]:
                specs.append({
                    "@type": "OpeningHoursSpecification",
                    "dayOfWeek": schema_day,
                    "opens": str(span[0]),
                    "closes": str(span[1]),
                })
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
            for span in exc.get("spans") or []:
                if isinstance(span, (list, tuple)) and len(span) == 2:
                    specs.append({
                        "@type": "OpeningHoursSpecification",
                        "validFrom": d,
                        "validThrough": d,
                        "opens": str(span[0]),
                        "closes": str(span[1]),
                    })
    return specs


def business_jsonld(b: dict, page_url: str) -> dict:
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

    hours = _opening_hours_specs(b)
    if hours:
        doc["openingHoursSpecification"] = hours
    special = _special_hours_specs(b)
    if special:
        doc["specialOpeningHoursSpecification"] = special

    if b.get("payment_methods"):
        doc["paymentAccepted"] = ", ".join(str(p) for p in b["payment_methods"])
    if b.get("languages"):
        doc["knowsLanguage"] = list(b["languages"])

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
    is_online = e.get("attendance_mode") == "online"
    doc: dict = {
        "@context": "https://schema.org",
        "@type": "Event",
        "@id": page_url,
        "name": e.get("title"),
        "url": page_url,
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": (
            "https://schema.org/OnlineEventAttendanceMode"
            if is_online
            else "https://schema.org/OfflineEventAttendanceMode"
        ),
    }
    if e.get("description"):
        doc["description"] = e["description"]
    if e.get("starts"):
        doc["startDate"] = e["starts"]
    if e.get("ends"):
        doc["endDate"] = e["ends"]

    if is_online:
        doc["location"] = {
            "@type": "VirtualLocation",
            "url": e.get("online_url") or page_url,
        }
    else:
        place: dict = {
            "@type": "Place",
            "name": e.get("venue_name") or e.get("location_text") or "Fergie, Ontario",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": "Fergie",
                "addressRegion": "ON",
                "addressCountry": "CA",
            },
        }
        doc["location"] = place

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
