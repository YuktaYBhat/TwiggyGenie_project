"""City lookup, distance, delivery ETA and opening hours."""
from __future__ import annotations

import math
from datetime import datetime, time
from zoneinfo import ZoneInfo

from app.core.config import settings

IST = ZoneInfo("Asia/Kolkata")

# Default delivery point per city (centroid of that city's restaurants).
CITY_CENTRES = {
    "Bengaluru": (12.968, 77.5871),
    "Mumbai": (19.059, 72.8782),
    "Delhi": (28.6225, 77.2146),
    "Hyderabad": (17.3892, 78.4804),
    "Chennai": (13.0689, 80.2747),
    "Pune": (18.5116, 73.8745),
}
_CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}


def normalize_city(value: str) -> str:
    key = str(value).strip().lower()
    for city in CITY_CENTRES:
        if city.lower() == key:
            return city
    if key in _CITY_ALIASES:
        return _CITY_ALIASES[key]
    raise ValueError(f"Twiggy delivers only in {', '.join(CITY_CENTRES)}")


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(h))


def travel_minutes(a: tuple[float, float], b: tuple[float, float]) -> int:
    return math.ceil(distance_km(a, b) / settings.delivery_speed_kmph * 60)


def within_hours(open_hours: str, now: datetime | None = None) -> bool:
    """True if `now` (IST) is inside "HH:MM-HH:MM", including overnight ranges."""
    start_raw, end_raw = open_hours.split("-")
    start, end = time.fromisoformat(start_raw), time.fromisoformat(end_raw)
    current = (now or datetime.now(IST)).astimezone(IST).time()
    if start <= end:
        return start <= current < end
    return current >= start or current < end


def restaurant_is_open(restaurant, now: datetime | None = None) -> bool:
    if not restaurant.is_open:
        return False
    return not settings.enforce_open_hours or within_hours(restaurant.open_hours, now)
