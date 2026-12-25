"""One cart per user. Every add is checked in code."""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app import guardrails
from app.core.errors import CommerceError
from app.db.models import CartItem, Dish, Restaurant, User

from . import geo
from .schemas import CartLineOut, CartOut
from .search import _deliverable, _origin, constraints_for

MAX_QUANTITY = 50

def _cart_rows(db: Session, user: User) -> list[CartItem]:
    return list(db.scalars(
        select(CartItem).where(CartItem.user_id == user.id)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .order_by(CartItem.id)))


def _cart_out(user: User, rows: list[CartItem]) -> CartOut:
    if not rows:
        return CartOut(budget=user.budget)
    restaurant = rows[0].dish.restaurant
    lines = [CartLineOut(
        dish_id=r.dish_id, name=guardrails.clean_vendor_text(r.dish.name, 80),
        quantity=r.quantity, unit_price=r.dish.price, line_total=r.dish.price * r.quantity,
        added_by=r.added_by) for r in rows]
    total = sum(line.line_total for line in lines)
    travel = geo.travel_minutes(_origin(user), (restaurant.lat, restaurant.lng))
    return CartOut(
        restaurant_id=restaurant.id, restaurant_name=guardrails.clean_vendor_text(restaurant.name, 80),
        items=lines, total=total, budget=user.budget, over_budget=total > user.budget,
        eta_minutes=max(r.dish.prep_minutes for r in rows) + travel,
    )


def view_cart(db: Session, user: User) -> CartOut:
    return _cart_out(user, _cart_rows(db, user))


def _check_orderable(user: User, restaurant: Restaurant) -> None:
    if not geo.restaurant_is_open(restaurant):
        raise CommerceError("RESTAURANT_CLOSED",
                            f"{guardrails.clean_vendor_text(restaurant.name, 80)} is closed and cannot take orders", 409)
    if not _deliverable(user, restaurant):
        raise CommerceError("NOT_DELIVERABLE",
                            f"{guardrails.clean_vendor_text(restaurant.name, 80)} is in {restaurant.city}; it does not deliver "
                            f"to your address in {user.city}", 409)


def _check_line(user: User, dish: Dish, diet: str | None, exclude: list[str] | None,
                guest_diet: str | None = None, guest_allergens: list[str] | None = None) -> None:
    """The account holder's allergens always apply; a guest's diet applies to the guest's line."""
    effective, avoid = constraints_for(user, diet, exclude)
    if guest_diet:
        effective = guardrails.strictest_diet(guest_diet, diet)
        avoid = sorted(set(avoid) | set(guest_allergens or []))
    hits = guardrails.allergen_conflicts(dish.name, dish.veg_type, dish.allergens, avoid)
    if hits:
        raise CommerceError("ALLERGEN_BLOCKED",
                            f"{dish.name} contains {', '.join(hits)}, which must be avoided", 409)
    violation = guardrails.diet_violation(dish.veg_type, dish.jain_friendly, dish.allergens, effective)
    if violation:
        raise CommerceError("DIET_BLOCKED", f"{dish.name}: {violation}", 409)


def add_to_cart(
    db: Session, user: User, dish_id: str, quantity: int = 1, *, mode: str = "add",
    replace_cart: bool = False, diet: str | None = None,
    exclude_allergens: list[str] | None = None, max_total: int | None = None,
    added_by: str = "", guest_diet: str | None = None,
    guest_allergens: list[str] | None = None,
) -> CartOut:
    """mode="add" increases quantity; mode="set" overwrites it, and 0 removes the line."""
    if mode not in ("add", "set"):
        raise CommerceError("INVALID_INPUT", "mode must be 'add' or 'set'")
    if quantity < (1 if mode == "add" else 0) or quantity > MAX_QUANTITY:
        raise CommerceError("INVALID_INPUT", f"quantity must be between 1 and {MAX_QUANTITY}")
    dish = db.scalar(
        select(Dish).where(Dish.id == str(dish_id).strip().upper())
        .options(joinedload(Dish.restaurant)))
    if dish is None:
        raise CommerceError("NOT_FOUND", f"No dish {dish_id}", 404)
    rows = _cart_rows(db, user)
    line = next((r for r in rows if r.dish_id == dish.id and r.added_by == added_by), None)

    if mode == "set" and quantity == 0:
        # The owner can also remove a dish that only a group guest added.
        doomed = [line] if line else [r for r in rows if r.dish_id == dish.id and not added_by]
        if doomed:
            for row in doomed:
                db.delete(row)
            db.flush()
        return _cart_out(user, [row for row in rows if row not in doomed])

    _check_orderable(user, dish.restaurant)
    _check_line(user, dish, diet, exclude_allergens, guest_diet, guest_allergens)

    others = [r for r in rows if r.dish.restaurant_id != dish.restaurant_id]
    if others and not replace_cart:
        raise CommerceError(
            "DIFFERENT_RESTAURANT",
            f"Your cart has items from {guardrails.clean_vendor_text(others[0].dish.restaurant.name, 80)}. Set replace_cart=true "
            "to clear it, after checking with the user", 409)
    new_quantity = quantity + (line.quantity if line and mode == "add" else 0)
    if new_quantity > MAX_QUANTITY:
        raise CommerceError("INVALID_INPUT", f"At most {MAX_QUANTITY} of one dish")
    if max_total is not None:
        kept = [r for r in rows if r is not line and not (replace_cart and r in others)]
        total = sum(r.dish.price * r.quantity for r in kept) + dish.price * new_quantity
        if total > max_total:
            raise CommerceError("BUDGET_EXCEEDED",
                                f"Cart would be ₹{total}, above the ₹{max_total} limit", 409)
    for other in others:
        db.delete(other)
    rows = [row for row in rows if row not in others]
    if line:
        line.quantity = new_quantity
    else:
        line = CartItem(user_id=user.id, dish_id=dish.id, quantity=new_quantity,
                        added_by=added_by, guest_diet=guest_diet,
                        guest_allergens=guest_allergens or [])
        db.add(line)
    db.flush()
    if line not in rows:
        rows.append(line)
    return _cart_out(user, rows)


def clear_cart(db: Session, user: User) -> None:
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
