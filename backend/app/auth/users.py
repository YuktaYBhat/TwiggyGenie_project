"""Accounts and profiles."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import guardrails
from app.commerce import geo
from app.core.errors import CommerceError
from app.db.models import User

from .security import hash_password, issue_token, verify_password

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def profile_fields(data: dict) -> dict:
    """Validate and normalise profile input. Only keys that were sent are returned."""
    try:
        fields: dict = {}
        if data.get("diet") is not None:
            fields["diet"] = guardrails.normalize_diet(data["diet"])
        if data.get("allergens") is not None:
            fields["allergens"] = guardrails.normalize_allergens(data["allergens"])
        if data.get("budget") is not None:
            fields["budget"] = int(data["budget"])
            if not 1 <= fields["budget"] <= 100_000:
                raise ValueError("budget must be between 1 and 100000")
        if data.get("name") is not None:
            fields["name"] = str(data["name"]).strip()[:80] or "Guest"
        if data.get("address") is not None:
            fields["address"] = str(data["address"]).strip()[:300]
        if data.get("city") is not None:
            fields["city"] = geo.normalize_city(data["city"])
            fields["lat"], fields["lng"] = geo.CITY_CENTRES[fields["city"]]
        if data.get("lat") is not None and data.get("lng") is not None:
            fields["lat"], fields["lng"] = float(data["lat"]), float(data["lng"])
    except (ValueError, TypeError) as exc:
        raise CommerceError("INVALID_INPUT", str(exc), 422) from exc
    return fields


def create_user(db: Session, data: dict, email: str | None = None,
                password: str | None = None, initial_balance: int = 0) -> User:
    fields = profile_fields({"city": "Bengaluru", "diet": "nonveg", "allergens": [], **data})
    user = User(email=email, password_hash=hash_password(password) if password else None,
                wallet_balance=initial_balance, **fields)
    db.add(user)
    db.flush()
    return user


def signup(
    db: Session, email: str, password: str, profile: dict,
) -> tuple[User, str]:
    email = email.strip().lower()
    if not _EMAIL.match(email) or len(email) > 254:
        raise CommerceError("INVALID_INPUT", "Enter a valid email address", 422)
    if not 8 <= len(password) <= 128:
        raise CommerceError("INVALID_INPUT", "Password must be 8 to 128 characters", 422)
    if db.scalar(select(User).where(User.email == email)):
        raise CommerceError("EMAIL_TAKEN", "An account with this email already exists", 409)
    starting_balance = int(profile.get("budget", 500))
    user = create_user(db, profile, email, password, starting_balance)
    return user, issue_token(db, user.id, "session", days=7)


def login(db: Session, email: str, password: str) -> tuple[User, str]:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None or not verify_password(password, user.password_hash):
        raise CommerceError("BAD_CREDENTIALS", "Wrong email or password", 401)
    return user, issue_token(db, user.id, "session", days=7)


def update_profile(db: Session, user: User, data: dict) -> User:
    for key, value in profile_fields(data).items():
        setattr(user, key, value)
    db.flush()
    return user


def profile_out(user: User) -> dict:
    return {key: getattr(user, key) for key in
            ("id", "email", "name", "city", "address", "lat", "lng", "diet", "allergens", "budget",
             "wallet_balance")}
