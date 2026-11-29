"""Schema.org JSON-LD builders for Fergie (Lighthouse Keeper).

Produces validator-clean JSON-LD for businesses (LocalBusiness subtypes,
OpeningHoursSpecification, PostalAddress, GeoCoordinates, Offer), events
(Event, Place, Offer), and the town front door (WebSite + SearchAction).
"""
from __future__ import annotations

import json
import re
from datetime import date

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


def _schema_type_for_business(b: dict) -> "str | list[str]":
    # The seed names each business's schema.org type (a string, or a list
    # like ["Museum", "LocalBusiness"]); only guess when it doesn't.
    given = b.get("schema_type")
    if isinstance(given, str) and given.strip():
        return given.strip()
    if isinstance(given, list):
        types = [t.strip() for t in given if isinstance(t, str) and t.strip()]
        if types:
            return types if len(types) > 1 else types[0]
    sub = (b.get("subcategory") or "").strip().lower()
    if sub in _SUBCAT_SCHEMA_TYPE:
        return _SUBCAT_SCHEMA_TYPE[sub]
    return _CAT_SCHEMA_TYPE.get(b.get("category") or "", "LocalBusiness")


def _season_window(b: dict, today: "date | None" = None) -> "tuple[str, str] | None":
    """A seasonal business's current season, or its next one if it's closed
    for the year now, as ISO dates. Seasons may wrap New Year."""
    seasonal = b.get("seasonal") or {}
    try:
        f_m, f_d = (int(x) for x in str(seasonal["open_from"]).split("-"))
        t_m, t_d = (int(x) for x in str(seasonal["open_to"]).split("-"))
        if today is None:
            from app.db import today_local
            today = today_local()
        for year in (today.year - 1, today.year, today.year + 1):
            start = date(year, f_m, f_d)
            end = date(year + (1 if (t_m, t_d) < (f_m, f_d) else 0), t_m, t_d)
            if end >= today:
                return start.isoformat(), end.isoformat()
    except (KeyError, ValueError, TypeError):
        return None
    return None


def _opening_hours_specs(b: dict) -> list[dict]:
    if (b.get("status") or "open") != "open":
        return []
    hours = b.get("hours") or {}
    season = _season_window(b)  # weekly hours only hold within the season
    specs: list[dict] = []
    for day_key, schema_day in _SCHEMA_DAY.items():
        spans = hours.get(day_key) or []
        for span in spans:
            if isinstance(span, (list, tuple)) and len(span) == 2 and span[0] and span[1]:
                spec = {
                    "@type": "OpeningHoursSpecification",
                    "dayOfWeek": schema_day,
                    "opens": str(span[0]),
                    "closes": str(span[1]),
                }
                if season:
                    spec["validFrom"], spec["validThrough"] = season
                specs.append(spec)
    return specs


def _special_hours_specs(b: dict) -> list[dict]:
    if (b.get("status") or "open") != "open":
        return []
    specs: list[dict] = []
    from app.db import within_seasonal
    for exc in b.get("hours_exceptions") or []:
        d = exc.get("date")
        if not d:
            continue
        try:
            if not within_seasonal(b, date.fromisoformat(d)):
                continue  # closed for the season anyway, as the page says
        except ValueError:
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
            # The seed keeps a changed day's hours under "hours".
            for span in exc.get("hours") or exc.get("spans") or []:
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

    payment = b.get("payment") or b.get("payment_methods")
    if payment:
        doc["paymentAccepted"] = ", ".join(str(p).replace("_", " ").title() for p in payment)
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
