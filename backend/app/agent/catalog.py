"""Names the offline planner needs to recognise (read-only vocabulary)."""
from __future__ import annotations

import re

from sqlalchemy import select

from app.db.database import session_scope
from app.db.models import Dish, Restaurant

_cache: dict = {}


def base_name(dish_name: str) -> str:
    return re.sub(r"\s*\((?:Large|Regular|Special|Combo)\)$", "", dish_name)


def dish_bases() -> list[str]:
    if "dishes" not in _cache:
        with session_scope() as db:
            names = {base_name(n) for n in db.scalars(select(Dish.name).distinct())}
        _cache["dishes"] = sorted(names, key=len, reverse=True)
    return _cache["dishes"]


def restaurants(city: str) -> dict[str, str]:
    """lower-case name -> id, for one city."""
    with session_scope() as db:
        rows = db.execute(select(Restaurant.name, Restaurant.id).where(Restaurant.city == city))
        return {name.lower(): rid for name, rid in rows}


def cities_of(name: str) -> str | None:
    with session_scope() as db:
        return db.scalar(select(Restaurant.city).where(Restaurant.name.ilike(name)))


def why_unavailable(city: str, words: list[str], diet: str, avoid: list[str]) -> str:
    """Explain an empty result honestly: not sold nearby, or blocked by a rule."""
    from app import guardrails  # local import keeps this module light

    with session_scope() as db:
        rows = db.scalars(select(Dish).join(Restaurant).where(
            Restaurant.city == city, Restaurant.is_open.is_(True)))
        matches = [d for d in rows if all(w in d.name.lower() for w in words)]
        if not matches:
            return "it isn't sold by any open restaurant near you"
        reasons = {guardrails.dish_block_reason(d, diet, avoid) for d in matches}
    if None in reasons:
        return "nothing fits your price or delivery-time limit"
    reason = sorted(reasons)[0]
    return f"every version {reason}" if reason.startswith("contains") else f"every version is ruled out ({reason})"
