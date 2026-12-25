"""Create the tables and load the Twiggy dataset. Safe to run more than once.

    python -m app.db.seed
"""
from __future__ import annotations

import json

from sqlalchemy import func, inspect, select, text

from app.core.config import settings
from app.db.database import engine, session_scope
from app.db.models import Base, Dish, Restaurant


def _read(filename: str) -> list[dict]:
    path = settings.data_dir / filename
    if not path.exists():
        raise SystemExit(f"Dataset file not found: {path}\nSet DATA_DIR to the dataset folder.")
    return json.loads(path.read_text(encoding="utf-8"))


def seed() -> None:
    Base.metadata.create_all(engine)
    if "wallet_balance" not in {column["name"] for column in inspect(engine).get_columns("users")}:
        with engine.begin() as connection:
            connection.execute(text(
                "ALTER TABLE users ADD COLUMN wallet_balance INTEGER NOT NULL DEFAULT 0"
            ))
    with session_scope() as db:
        if db.scalar(select(func.count()).select_from(Restaurant)):
            return  # already loaded
        db.add_all(Restaurant(**row) for row in _read("restaurants.json"))
        db.flush()  # restaurants must exist before dishes point at them
        db.add_all(Dish(**row) for row in _read("dishes.json"))


def summary() -> str:
    with session_scope() as db:
        restaurants = db.scalar(select(func.count()).select_from(Restaurant))
        dishes = db.scalar(select(func.count()).select_from(Dish))
        cities = db.scalar(select(func.count(func.distinct(Restaurant.city))))
        closed = db.scalar(select(func.count()).where(Restaurant.is_open.is_(False)))
    return f"{restaurants} restaurants ({closed} closed), {dishes} dishes, {cities} cities"


if __name__ == "__main__":
    seed()
    print("Database ready:", summary())
