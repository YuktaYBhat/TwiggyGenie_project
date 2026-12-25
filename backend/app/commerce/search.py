"""Restaurant search and menus, filtered by the user's safety rules."""
from __future__ import annotations

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session, load_only

from app import guardrails
from app.core.config import settings
from app.core.errors import CommerceError
from app.db.models import Dish, Restaurant, User

from . import geo
from .schemas import DishOut, MenuOut, RestaurantOut, SearchOut


def constraints_for(user: User, diet: str | None = None, exclude: list[str] | None = None):
    """Profile rules plus anything stricter stated in this request."""
    try:
        effective = guardrails.strictest_diet(user.diet, diet)
    except ValueError as exc:
        raise CommerceError("INVALID_INPUT", str(exc)) from exc
    avoid = sorted(set(user.allergens) | set(guardrails.normalize_allergens(exclude)))
    return effective, avoid


def _origin(user: User) -> tuple[float, float]:
    return (user.lat, user.lng)


def _km(user: User, restaurant: Restaurant) -> float:
    return geo.distance_km(_origin(user), (restaurant.lat, restaurant.lng))


def _deliverable(user: User, restaurant: Restaurant) -> bool:
    return restaurant.city == user.city and _km(user, restaurant) <= settings.max_delivery_km


def dish_out(dish: Dish, travel: int, diet: str, avoid: list[str]) -> DishOut:
    reason = guardrails.dish_block_reason(dish, diet, avoid)
    return DishOut(
        dish_id=dish.id, name=guardrails.clean_vendor_text(dish.name, 80), price=dish.price,
        veg_type=dish.veg_type, jain_friendly=dish.jain_friendly, spice_level=dish.spice_level,
        allergens=dish.allergens, rating=dish.rating, prep_minutes=dish.prep_minutes,
        eta_minutes=dish.prep_minutes + travel, safe_for_you=reason is None, unsafe_reason=reason,
    )


def search_restaurants(
    db: Session, user: User, *, query: str | None = None, cuisine: str | None = None,
    veg_only: bool = False, max_price: int | None = None, min_rating: float | None = None,
    max_eta_minutes: int | None = None, min_spice: int | None = None,
    max_spice: int | None = None, diet: str | None = None,
    exclude_allergens: list[str] | None = None, include_closed: bool = False,
    sort_by: str = "rating", limit: int = 5, dishes_per_restaurant: int = 3,
) -> SearchOut:
    effective, avoid = constraints_for(user, strictest_request(diet, veg_only), exclude_allergens)
    statement = (
        select(Restaurant, Dish)
        .join(Dish, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == user.city)
        .options(
            load_only(
                Restaurant.id, Restaurant.name, Restaurant.city, Restaurant.cuisine,
                Restaurant.lat, Restaurant.lng, Restaurant.rating, Restaurant.open_hours,
                Restaurant.is_open, Restaurant.price_band,
            ),
            load_only(
                Dish.id, Dish.restaurant_id, Dish.name, Dish.veg_type, Dish.jain_friendly,
                Dish.spice_level, Dish.allergens, Dish.price, Dish.prep_minutes, Dish.rating,
            ),
        )
    )
    if cuisine:
        statement = statement.where(Restaurant.cuisine.ilike(cuisine.strip()))
    if min_rating is not None:
        statement = statement.where(Restaurant.rating >= min_rating)

    words = (query or "").lower().split()
    if words:
        dish_name_match = and_(*(Dish.name.ilike(f"%{word}%") for word in words))
        restaurant_name_match = Restaurant.name.ilike(f"%{' '.join(words)}%")
        if len(words) == 1:
            restaurant_name_match = and_(
                restaurant_name_match,
                ~exists(select(Dish.id).where(
                    Dish.restaurant_id == Restaurant.id,
                    Dish.name.ilike(f"%{words[0]}%"),
                )),
            )
        statement = statement.where(or_(dish_name_match, restaurant_name_match))
    if max_price is not None:
        statement = statement.where(Dish.price <= max_price)
    if min_spice is not None:
        statement = statement.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        statement = statement.where(Dish.spice_level <= max_spice)

    has_dish_filter = any(v is not None for v in (max_price, max_eta_minutes, min_spice, max_spice))
    grouped: dict[str, tuple[Restaurant, list[Dish]]] = {}
    for restaurant, dish in db.execute(statement):
        grouped.setdefault(restaurant.id, (restaurant, []))[1].append(dish)

    found: list[RestaurantOut] = []
    for restaurant, restaurant_dishes in grouped.values():
        is_open = geo.restaurant_is_open(restaurant)
        if not _deliverable(user, restaurant) or (not is_open and not include_closed):
            continue
        travel = geo.travel_minutes(_origin(user), (restaurant.lat, restaurant.lng))
        # Only a query that is the restaurant's name lists its whole menu.
        name_hit = bool(words) and " ".join(words) in restaurant.name.lower() and (
            len(words) > 1 or not any(words[0] in d.name.lower() for d in restaurant_dishes))
        matches = []
        for dish in restaurant_dishes:
            if words and not name_hit and not all(w in dish.name.lower() for w in words):
                continue
            if max_eta_minutes is not None and dish.prep_minutes + travel > max_eta_minutes:
                continue
            if guardrails.dish_block_reason(dish, effective, avoid):
                continue
            matches.append(dish)
        if not matches and (words or has_dish_filter or not name_hit and effective != "nonveg"):
            continue
        matches.sort(key=lambda d: (-d.rating, d.price, d.prep_minutes, d.id))
        unique, seen = [], set()
        for dish in matches:
            if dish.name not in seen:
                seen.add(dish.name)
                unique.append(dish)
        found.append(RestaurantOut(
            restaurant_id=restaurant.id, name=guardrails.clean_vendor_text(restaurant.name, 80),
            cuisine=restaurant.cuisine, rating=restaurant.rating,
            price_band=restaurant.price_band, is_open=is_open,
            distance_km=round(_km(user, restaurant), 1),
            matching_dishes=[dish_out(d, travel, effective, avoid)
                             for d in unique[:max(0, min(dishes_per_restaurant, 10))]],
            matching_dish_count=len(matches),
        ))

    def best_dish(r: RestaurantOut, key, default):
        return min((key(d) for d in r.matching_dishes), default=default)

    if sort_by == "eta":
        found.sort(key=lambda r: (best_dish(r, lambda d: d.eta_minutes, 999), -r.rating))
    elif sort_by == "price":
        found.sort(key=lambda r: (best_dish(r, lambda d: d.price, 9999), -r.rating))
    else:
        found.sort(key=lambda r: (-r.rating, r.distance_km, r.restaurant_id))
    return SearchOut(
        city=user.city, diet_applied=effective, allergens_excluded=avoid,
        restaurants=found[:max(1, min(limit, 20))], total_matches=len(found),
        note="" if found else "Nothing matches these filters. Relax price, time or cuisine.",
    )


def strictest_request(diet: str | None, veg_only: bool) -> str | None:
    if not veg_only:
        return diet
    try:
        return guardrails.strictest_diet("veg", diet)
    except ValueError as exc:
        raise CommerceError("INVALID_INPUT", str(exc)) from exc


def _restaurant(db: Session, restaurant_id: str) -> Restaurant:
    restaurant = db.get(Restaurant, str(restaurant_id).strip().upper())
    if restaurant is None:
        raise CommerceError("NOT_FOUND", f"No restaurant {restaurant_id}", 404)
    return restaurant


def get_menu(
    db: Session, user: User, restaurant_id: str, *, safe_only: bool = True,
    diet: str | None = None, exclude_allergens: list[str] | None = None,
    max_price: int | None = None, diet_override: bool = False,
) -> MenuOut:
    restaurant = _restaurant(db, restaurant_id)
    if diet_override:
        try:
            effective = guardrails.strictest_diet("nonveg", diet)
        except ValueError as exc:
            raise CommerceError("INVALID_INPUT", str(exc)) from exc
        avoid = sorted(set(user.allergens) | set(guardrails.normalize_allergens(exclude_allergens)))
    else:
        effective, avoid = constraints_for(user, diet, exclude_allergens)
    travel = geo.travel_minutes(_origin(user), (restaurant.lat, restaurant.lng))
    dishes = [dish_out(d, travel, effective, avoid) for d in restaurant.dishes
              if max_price is None or d.price <= max_price]
    hidden = sum(not d.safe_for_you for d in dishes)
    if safe_only:
        dishes = [d for d in dishes if d.safe_for_you]
    dishes.sort(key=lambda d: (not d.safe_for_you, -d.rating, d.price, d.dish_id))
    return MenuOut(
        restaurant_id=restaurant.id, name=guardrails.clean_vendor_text(restaurant.name, 80),
        cuisine=restaurant.cuisine, rating=restaurant.rating,
        is_open=geo.restaurant_is_open(restaurant), dishes=dishes, hidden_unsafe_count=hidden,
    )
