"""Preview, confirm, place, track and cancel."""
from __future__ import annotations

import json
import secrets
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import guardrails
from app.auth.security import sha256
from app.core.config import settings
from app.core.errors import CommerceError
from app.db.models import CartItem, Confirmation, Order, Restaurant, User, utcnow

from .cart import _cart_out, _cart_rows, _check_line, _check_orderable, clear_cart
from .schemas import CartLineOut, OrderOut, PreviewOut

STATUSES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = ("PLACED", "ACCEPTED")

def _validate_cart(db: Session, user: User, diet=None, exclude=None) -> list[CartItem]:
    """Re-run every rule: the profile may have changed since items were added."""
    rows = _cart_rows(db, user)
    if not rows:
        raise CommerceError("EMPTY_CART", "The cart is empty", 409)
    _check_orderable(user, rows[0].dish.restaurant)
    for row in rows:
        _check_line(user, row.dish, diet, exclude, row.guest_diet, row.guest_allergens)
    return rows


def _cart_hash(user: User, rows: list[CartItem]) -> str:
    payload = [user.address, user.lat, user.lng,
               sorted((r.dish_id, r.quantity, r.dish.price, r.added_by) for r in rows)]
    return sha256(json.dumps(payload))


def preview_order(
    db: Session, user: User, *, max_total: int | None = None, diet: str | None = None,
    exclude_allergens: list[str] | None = None,
) -> PreviewOut:
    rows = _validate_cart(db, user, diet, exclude_allergens)
    cart = _cart_out(user, rows)
    if max_total is not None and cart.total > max_total:
        raise CommerceError("BUDGET_EXCEEDED",
                            f"Cart is ₹{cart.total}, above the ₹{max_total} limit", 409)
    # Only the newest preview stays valid.
    db.execute(delete(Confirmation).where(
        Confirmation.user_id == user.id, Confirmation.used_at.is_(None)))
    confirmation_id = f"conf_{secrets.token_urlsafe(18)}"
    expires = utcnow() + timedelta(seconds=settings.confirmation_ttl_seconds)
    db.add(Confirmation(id_hash=sha256(confirmation_id), user_id=user.id,
                        cart_hash=_cart_hash(user, rows), total=cart.total, expires_at=expires))
    large = cart.total > settings.large_order_threshold
    warnings = []
    if cart.over_budget:
        warnings.append(f"₹{cart.total} is above your default budget of ₹{user.budget}")
    if large:
        warnings.append(f"Large order: above ₹{settings.large_order_threshold}")
    untracked = [a for a in user.allergens if a not in guardrails.KNOWN_ALLERGENS]
    if untracked:
        warnings.append(f"Menus do not list {', '.join(untracked)}; check with the restaurant")
    next_step = "Show this to the user. Call place_order only after they explicitly say yes."
    if large:
        next_step += (" Because it is a large order, ask them a second time, then pass "
                      "acknowledge_large_order=true.")
    return PreviewOut(
        confirmation_id=confirmation_id, expires_at=expires.isoformat(), cart=cart,
        delivery_address=user.address or f"{user.city} (city centre)",
        requires_large_order_ack=large, warnings=warnings, next_step=next_step,
    )


def place_order(
    db: Session, user: User, confirmation_id: str, *, acknowledge_large_order: bool = False,
) -> OrderOut:
    key = sha256(confirmation_id or "")
    row = db.get(Confirmation, key)
    # Same message for "unknown" and "someone else's", so ids cannot be probed.
    if row is None or row.user_id != user.id:
        raise CommerceError("INVALID_CONFIRMATION",
                            "Unknown confirmation id. Call preview_order first", 409)
    if row.used_at is not None:
        raise CommerceError("CONFIRMATION_USED", "This confirmation was already used", 409)
    if row.expires_at <= utcnow():
        raise CommerceError("CONFIRMATION_EXPIRED",
                            "The preview expired. Call preview_order again", 409)
    rows = _validate_cart(db, user)
    if _cart_hash(user, rows) != row.cart_hash:
        raise CommerceError("CART_CHANGED",
                            "The cart or address changed. Call preview_order again", 409)
    cart = _cart_out(user, rows)
    if cart.total > settings.large_order_threshold and not acknowledge_large_order:
        raise CommerceError(
            "LARGE_ORDER_NEEDS_ACK",
            f"₹{cart.total} is above ₹{settings.large_order_threshold}. Ask the user again, then "
            "call place_order with acknowledge_large_order=true", 409)
    # Atomic claim: of two concurrent calls, only one can win.
    claimed = db.execute(
        update(Confirmation).where(Confirmation.id_hash == key, Confirmation.used_at.is_(None))
        .values(used_at=utcnow()).execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise CommerceError("CONFIRMATION_USED", "This confirmation was already used", 409)
    charged = db.execute(
        update(User).where(User.id == user.id, User.wallet_balance >= cart.total)
        .values(wallet_balance=User.wallet_balance - cart.total)
        .execution_options(synchronize_session=False))
    if charged.rowcount != 1:
        db.refresh(user)
        raise CommerceError(
            "INSUFFICIENT_FUNDS",
            f"Your demo balance is ₹{user.wallet_balance}; this order costs ₹{cart.total}.",
            409,
        )
    db.refresh(user)
    now = utcnow()
    order = Order(
        id=f"TWG-{secrets.token_hex(4).upper()}", user_id=user.id,
        restaurant_id=cart.restaurant_id, status="PLACED",
        items=[line.model_dump() for line in cart.items], total=cart.total,
        address=user.address or f"{user.city} (city centre)", eta_minutes=cart.eta_minutes,
        placed_at=now, history=[{"status": "PLACED", "at": now.isoformat()}],
        confirmation_hash=key,
    )
    db.add(order)
    clear_cart(db, user)
    db.flush()
    return order_out(db, order)


def order_out(db: Session, order: Order) -> OrderOut:
    restaurant = db.get(Restaurant, order.restaurant_id)
    return OrderOut(
        order_id=order.id, status=order.status,
        restaurant_name=guardrails.clean_vendor_text(restaurant.name, 80),
        items=[CartLineOut(**i) for i in order.items], total=order.total,
        delivery_address=order.address, eta_minutes=order.eta_minutes,
        placed_at=order.placed_at.isoformat(), history=order.history,
        can_cancel=order.status in CANCELLABLE,
    )


def advance_order(order: Order) -> bool:
    """Move an order along its lifecycle based on elapsed time. True if it changed."""
    if order.status in ("DELIVERED", "CANCELLED"):
        return False
    elapsed = (utcnow() - order.placed_at).total_seconds()
    target = min(int(elapsed // max(settings.sim_stage_seconds, 0.001)), len(STATUSES) - 1)
    current = STATUSES.index(order.status)
    if target <= current:
        return False
    history = list(order.history)
    for index in range(current + 1, target + 1):  # record every step, never skip
        at = order.placed_at + timedelta(seconds=settings.sim_stage_seconds * index)
        history.append({"status": STATUSES[index], "at": at.isoformat()})
    order.history = history
    order.status = STATUSES[target]
    return True


def _own_order(db: Session, user: User, order_id: str | None) -> Order:
    statement = select(Order).where(Order.user_id == user.id)
    if order_id:
        statement = statement.where(Order.id == order_id.strip().upper())
    order = db.scalars(statement.order_by(Order.placed_at.desc()).limit(1)).first()
    if order is None:
        raise CommerceError("NOT_FOUND", "No such order on your account", 404)
    return order


def track_order(db: Session, user: User, order_id: str | None = None) -> OrderOut:
    order = _own_order(db, user, order_id)
    advance_order(order)
    return order_out(db, order)


def cancel_order(db: Session, user: User, order_id: str) -> OrderOut:
    order = _own_order(db, user, order_id)
    advance_order(order)
    if order.status not in CANCELLABLE:
        raise CommerceError("CANNOT_CANCEL",
                            f"Order is {order.status}; it can only be cancelled before "
                            "preparation starts", 409)
    history = [*order.history, {"status": "CANCELLED", "at": utcnow().isoformat()}]
    cancelled = db.execute(
        update(Order).where(
            Order.id == order.id, Order.user_id == user.id, Order.status.in_(CANCELLABLE),
        ).values(status="CANCELLED", history=history)
        .execution_options(synchronize_session=False))
    if cancelled.rowcount != 1:
        db.refresh(order)
        raise CommerceError("CANNOT_CANCEL", f"Order is {order.status}; it can no longer be cancelled", 409)
    db.execute(
        update(User).where(User.id == user.id)
        .values(wallet_balance=User.wallet_balance + order.total)
        .execution_options(synchronize_session=False))
    order.status = "CANCELLED"
    order.history = history
    db.refresh(user)
    return order_out(db, order)


def list_orders(db: Session, user: User, limit: int = 20) -> list[OrderOut]:
    orders = db.scalars(select(Order).where(Order.user_id == user.id)
                        .order_by(Order.placed_at.desc()).limit(limit)).all()
    for order in orders:
        advance_order(order)
    return [order_out(db, o) for o in orders]


def usual_orders(db: Session, user: User) -> list[dict]:
    """Preference memory: most ordered dishes per restaurant, from non-cancelled orders."""
    counts: dict[tuple[str, str], dict] = {}
    for order in db.scalars(select(Order).where(Order.user_id == user.id,
                                                Order.status != "CANCELLED")):
        restaurant = db.get(Restaurant, order.restaurant_id)
        for item in order.items:
            if item.get("added_by"):
                continue
            entry = counts.setdefault((restaurant.id, item["dish_id"]), {
                "restaurant_id": restaurant.id, "restaurant_name": guardrails.clean_vendor_text(restaurant.name, 80),
                "dish_id": item["dish_id"], "name": item["name"], "times": 0,
                "quantity": item["quantity"]})
            entry["times"] += 1
            entry["quantity"] = item["quantity"]
    return sorted(counts.values(), key=lambda e: -e["times"])
