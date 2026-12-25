"""Suggestion chips based on time of day and current weather (bonus)."""
from __future__ import annotations

import time
from datetime import datetime

import httpx

from app.commerce.geo import CITY_CENTRES, IST

_weather_cache: dict[str, tuple[float, dict | None]] = {}


async def weather(city: str) -> dict | None:
    """Open-Meteo needs no API key. Returns None if it is unreachable."""
    cached = _weather_cache.get(city)
    if cached and time.time() - cached[0] < 900:
        return cached[1]
    lat, lng = CITY_CENTRES[city]
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation"})
            response.raise_for_status()
            now = response.json()["current"]
            result = {"temperature": now["temperature_2m"], "raining": now["precipitation"] > 0}
    except (httpx.HTTPError, KeyError, ValueError):
        result = None
    _weather_cache[city] = (time.time(), result)
    return result


def chips(hour: int, conditions: dict | None) -> tuple[str, list[str]]:
    if 5 <= hour < 11:
        reason, items = "Breakfast time", ["Idli sambar", "Masala dosa under 350"]
    elif 11 <= hour < 16:
        reason, items = "Lunch time", ["A light lunch under 300", "Veg thali"]
    elif 16 <= hour < 19:
        reason, items = "Snack time", ["Vada pav", "Something sweet under 200"]
    else:
        reason, items = "Dinner time", ["Something spicy for dinner under 400", "Biryani"]
    if conditions and conditions["raining"]:
        reason, items = f"Raining, {reason.lower()}", ["Something spicy and hot under 350", *items]
    elif conditions and conditions["temperature"] >= 32:
        reason, items = f"{conditions['temperature']:.0f}°C, {reason.lower()}", ["A dessert to cool down", *items]
    return reason, items[:3]


async def suggest(city: str) -> dict:
    reason, items = chips(datetime.now(IST).hour, await weather(city))
    return {"reason": reason, "suggestions": items}
