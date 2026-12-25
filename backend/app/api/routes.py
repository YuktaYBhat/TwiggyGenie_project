"""REST API used by the web app, the graders' token endpoint and group orders."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections import defaultdict
from datetime import timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import guardrails
from app.agent import orchestrator, suggestions
from app.auth import users
from app.auth.security import issue_token, sha256
from app.commerce import cart, events, orders, search
from app.core.config import settings
from app.core.errors import CommerceError
from app.db.database import session_scope
from app.db.models import (
    AuthToken, ChatConversation, ChatState, Dish, GroupGuest, GroupGuestItem, GroupLink,
    Restaurant, User, utcnow,
)

from .deps import current_user, db_session

router = APIRouter(prefix="/api")
DB = Depends(db_session, scope="function")  # commit before the response is sent
_failures: dict[str, list[float]] = defaultdict(list)


class Signup(BaseModel):
    email: str
    password: str
    name: str = "Guest"
    city: str = "Bengaluru"
    address: str = ""
    diet: str = "nonveg"
    allergens: list[str] = []
    budget: int = 500


class Login(BaseModel):
    email: str
    password: str


class Profile(BaseModel):
    name: str | None = None
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    budget: int | None = None
    lat: float | None = None
    lng: float | None = None


class EvalProfile(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = 500


class CartChange(BaseModel):
    dish_id: str
    quantity: int = 1
    mode: str = "add"
    replace_cart: bool = False


class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)


def _migrate_legacy_chat(db: Session, user_id: int) -> None:
    legacy = db.get(ChatState, user_id)
    if legacy is None:
        return
    state = legacy.state
    history = state.get("history", [])
    first_user_message = next((m["content"] for m in history if m.get("role") == "user"), "")
    title = first_user_message.strip()[:80] or "Previous chat"
    db.add(ChatConversation(
        id=str(uuid4()), user_id=user_id, title=title, state=state,
        created_at=utcnow(), updated_at=utcnow(),
    ))
    db.delete(legacy)
    db.flush()


@router.get("/health")
def health() -> dict:
    return {"ok": True, "llm": settings.llm_model if settings.llm_api_key else None}


@router.post("/auth/signup", status_code=201)
def signup(body: Signup, db: Session = DB) -> dict:
    user, token = users.signup(db, body.email, body.password,
                               body.model_dump(exclude={"email", "password"}))
    return {"token": token, "user": users.profile_out(user)}


@router.post("/auth/login")
def login(body: Login, request: Request, db: Session = DB) -> dict:
    key = f"{request.client.host if request.client else '?'}:{body.email.lower()}"
    _failures[key] = [t for t in _failures[key] if time.time() - t < 300]
    if len(_failures[key]) >= 8:
        raise CommerceError("TOO_MANY_ATTEMPTS", "Too many attempts. Try again in a few minutes", 429)
    try:
        user, token = users.login(db, body.email, body.password)
    except CommerceError:
        _failures[key].append(time.time())
        raise
    return {"token": token, "user": users.profile_out(user)}


@router.post("/auth/logout")
def logout(request: Request, user: User = Depends(current_user, scope="function"), db: Session = DB) -> dict:
    token = request.headers["authorization"].split(" ", 1)[1].strip()
    db.execute(delete(AuthToken).where(AuthToken.token_hash == sha256(token)))
    return {"ok": True}


@router.post("/eval/token")
def eval_token(body: EvalProfile, db: Session = DB) -> dict:
    """Graders' contract: a fresh user with this profile; the token works for /mcp."""
    if not settings.enable_eval_endpoint:
        raise CommerceError("NOT_FOUND", "Not found", 404)
    user = users.create_user(db, {**body.model_dump(), "name": "Eval user"}, initial_balance=5000)
    return {"token": issue_token(db, user.id, "eval", days=7)}


@router.get("/me")
def me(user: User = Depends(current_user, scope="function")) -> dict:
    return users.profile_out(user)


class WalletAmount(BaseModel):
    amount: int = Field(gt=0, le=1_000_000)


@router.post("/me/wallet/add")
def add_demo_funds(
    body: WalletAmount, user: User = Depends(current_user, scope="function"), db: Session = DB,
) -> dict:
    updated = db.execute(
        update(User).where(
            User.id == user.id, User.wallet_balance <= 1_000_000 - body.amount,
        ).values(wallet_balance=User.wallet_balance + body.amount)
        .execution_options(synchronize_session=False))
    if updated.rowcount != 1:
        raise CommerceError("WALLET_LIMIT", "Demo balance cannot exceed ₹1,000,000", 409)
    db.refresh(user)
    return users.profile_out(user)


@router.put("/me")
def update_me(body: Profile, user: User = Depends(current_user, scope="function"), db: Session = DB) -> dict:
    row = db.get(User, user.id)
    return users.profile_out(users.update_profile(db, row, body.model_dump(exclude_none=True)))


@router.post("/me/mcp-token")
def mcp_token(user: User = Depends(current_user, scope="function"), db: Session = DB) -> dict:
    db.execute(delete(AuthToken).where(AuthToken.user_id == user.id, AuthToken.kind == "mcp"))
    return {"token": issue_token(db, user.id, "mcp", days=30)}


@router.get("/restaurants")
def restaurants(q: str | None = None, cuisine: str | None = None, veg: bool = False,
                max_price: int | None = None, min_rating: float | None = None,
                max_eta: int | None = None, limit: int = 20,
                user: User = Depends(current_user, scope="function"), db: Session = DB):
    return search.search_restaurants(db, user, query=q, cuisine=cuisine, veg_only=veg,
                                     max_price=max_price, min_rating=min_rating,
                                     max_eta_minutes=max_eta, limit=limit)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: User = Depends(current_user, scope="function"), db: Session = DB):
    return search.get_menu(db, user, restaurant_id, safe_only=False)


@router.get("/cart")
def get_cart(user: User = Depends(current_user, scope="function"), db: Session = DB):
    return cart.view_cart(db, user)


@router.post("/cart")
def change_cart(body: CartChange, user: User = Depends(current_user, scope="function"), db: Session = DB):
    return cart.add_to_cart(db, user, body.dish_id, body.quantity, mode=body.mode,
                            replace_cart=body.replace_cart)


@router.delete("/cart")
def empty_cart(user: User = Depends(current_user, scope="function"), db: Session = DB):
    cart.clear_cart(db, user)
    return cart.view_cart(db, user)


@router.get("/orders")
def my_orders(user: User = Depends(current_user, scope="function"), db: Session = DB):
    return orders.list_orders(db, user)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, user: User = Depends(current_user, scope="function"), db: Session = DB):
    return orders.cancel_order(db, user, order_id)


@router.get("/events")
async def order_events(user: User = Depends(current_user, scope="function")):
    """Live order tracking (server-sent events)."""
    async def stream():
        queue = events.subscribe(user.id)
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            events.unsubscribe(user.id, queue)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat")
async def chat(body: Chat, request: Request, user: User = Depends(current_user, scope="function")):
    if body.conversation_id:
        with session_scope() as db:
            conversation = db.get(ChatConversation, body.conversation_id)
            if conversation is None or conversation.user_id != user.id:
                raise CommerceError("NOT_FOUND", "Chat not found", 404)

    async def stream():
        async for event in orchestrator.chat(request.app, user.id, body.message, body.conversation_id):
            yield f"data: {json.dumps(event)}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/chat/conversations")
def chat_conversations(user: User = Depends(current_user, scope="function"), db: Session = DB) -> list[dict]:
    _migrate_legacy_chat(db, user.id)
    rows = db.scalars(
        select(ChatConversation)
        .where(ChatConversation.user_id == user.id)
        .order_by(ChatConversation.updated_at.desc(), ChatConversation.created_at.desc())
    )
    return [{
        "id": row.id, "title": row.title, "updated_at": row.updated_at.isoformat(),
        "preview": (row.state.get("history") or [{}])[-1].get("content", ""),
    } for row in rows]


@router.post("/chat/conversations", status_code=201)
def create_chat_conversation(
    user: User = Depends(current_user, scope="function"), db: Session = DB,
) -> dict:
    _migrate_legacy_chat(db, user.id)
    now = utcnow()
    conversation = ChatConversation(
        id=str(uuid4()), user_id=user.id, title="New chat",
        state=orchestrator.fresh_state(), created_at=now, updated_at=now,
    )
    db.add(conversation)
    db.flush()
    return {"id": conversation.id, "title": conversation.title, "updated_at": now.isoformat(), "messages": []}


@router.get("/chat/conversations/{conversation_id}")
def get_chat_conversation(
    conversation_id: str, user: User = Depends(current_user, scope="function"), db: Session = DB,
) -> dict:
    conversation = db.get(ChatConversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise CommerceError("NOT_FOUND", "Chat not found", 404)
    return {
        "id": conversation.id, "title": conversation.title,
        "updated_at": conversation.updated_at.isoformat(),
        "messages": [
            {"role": "user" if item["role"] == "user" else "genie", "text": item["content"]}
            for item in conversation.state.get("history", [])
        ],
    }


@router.delete("/chat")
def new_chat(user: User = Depends(current_user, scope="function"), db: Session = DB) -> dict:
    db.execute(delete(ChatState).where(ChatState.user_id == user.id))
    return {"ok": True}


@router.get("/suggestions")
async def suggest(user: User = Depends(current_user, scope="function")) -> dict:
    return await suggestions.suggest(user.city)


# --- Group orders -------------------------------------------------------------

class GuestItem(BaseModel):
    friend: str = Field(min_length=1, max_length=40)
    diet: str = "nonveg"
    allergens: list[str] = []
    dish_id: str
    quantity: int = Field(1, ge=1, le=10)
    guest_token: str | None = Field(default=None, min_length=32, max_length=128)


class GuestToken(BaseModel):
    guest_token: str = Field(min_length=32, max_length=128)


class GuestRemove(GuestToken):
    dish_id: str


def _group(db: Session, code: str) -> tuple[GroupLink, User]:
    link = db.get(GroupLink, code)
    if link is None or link.expires_at <= utcnow():
        raise CommerceError("NOT_FOUND", "This group link is invalid or has expired", 404)
    return link, db.get(User, link.user_id)


def _group_guest(db: Session, link: GroupLink, token: str) -> GroupGuest:
    guest = db.get(GroupGuest, sha256(token))
    if guest is None or guest.code != link.code:
        raise CommerceError("UNAUTHORIZED", "This guest session is invalid", 401)
    return guest


def _lock_guest_draft(db: Session, guest: GroupGuest) -> None:
    result = db.execute(
        update(GroupGuest)
        .where(GroupGuest.token_hash == guest.token_hash, GroupGuest.submitted.is_(False))
        .values(submitted=False)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise CommerceError("ALREADY_SUBMITTED", "Your choices are submitted and can no longer be changed", 409)


def _guest_items(db: Session, guest: GroupGuest) -> list[dict]:
    rows = db.scalars(
        select(GroupGuestItem)
        .where(GroupGuestItem.token_hash == guest.token_hash)
        .order_by(GroupGuestItem.dish_id)
    )
    result = []
    for row in rows:
        dish = db.get(Dish, row.dish_id)
        result.append({
            "dish_id": dish.id, "name": guardrails.clean_vendor_text(dish.name, 80), "quantity": row.quantity,
            "unit_price": dish.price, "line_total": dish.price * row.quantity,
        })
    return result


def _guest_state(db: Session, guest: GroupGuest, token: str) -> dict:
    return {
        "guest_token": token, "friend": guest.friend, "diet": guest.diet,
        "allergens": guest.allergens, "items": _guest_items(db, guest), "submitted": guest.submitted,
    }


@router.post("/group")
def create_group(user: User = Depends(current_user, scope="function"), db: Session = DB) -> dict:
    current = cart.view_cart(db, user)
    if not current.restaurant_id:
        raise CommerceError("EMPTY_CART", "Add one dish first, so friends order from the same restaurant", 409)
    code = secrets.token_urlsafe(12)
    db.add(GroupLink(code=code, user_id=user.id, restaurant_id=current.restaurant_id,
                     expires_at=utcnow() + timedelta(hours=2)))
    return {"code": code, "path": f"/group/{code}"}


@router.get("/group/{code}")
def group_menu(code: str, diet: str = "nonveg", allergens: str = "", db: Session = DB) -> dict:
    link, host = _group(db, code)
    all_dishes = search.get_menu(
        db, host, link.restaurant_id, safe_only=False, diet="nonveg", diet_override=True)
    friend = search.get_menu(db, host, link.restaurant_id, diet=diet,
                             exclude_allergens=allergens.split(",") if allergens else [],
                             diet_override=True)
    return {"host": host.name, "restaurant": db.get(Restaurant, link.restaurant_id).name,
            "dishes": [d.model_dump() for d in friend.dishes],
            "hidden": len(all_dishes.dishes) - len(friend.dishes)}


@router.post("/group/{code}/me")
def group_guest_state(code: str, body: GuestToken, db: Session = DB) -> dict:
    link, _host = _group(db, code)
    guest = _group_guest(db, link, body.guest_token)
    return _guest_state(db, guest, body.guest_token)


@router.post("/group/{code}/items")
def group_add(code: str, body: GuestItem, db: Session = DB) -> dict:
    link, host = _group(db, code)
    profile = users.profile_fields({"diet": body.diet, "allergens": body.allergens})
    menu = search.get_menu(db, host, link.restaurant_id, safe_only=False)
    if body.dish_id.upper() not in {d.dish_id for d in menu.dishes}:
        raise CommerceError("NOT_FOUND", "That dish is not on this restaurant's menu", 404)
    dish = db.get(Dish, body.dish_id.upper())
    cart._check_line(host, dish, None, None, profile["diet"], profile["allergens"])
    current = cart.view_cart(db, host)
    if current.restaurant_id not in (None, link.restaurant_id):
        raise CommerceError("DIFFERENT_RESTAURANT", "The host has started a different order", 409)
    friend = body.friend.strip()
    if not friend:
        raise CommerceError("INVALID_INPUT", "Enter your name first", 422)
    token = body.guest_token
    if token:
        guest = _group_guest(db, link, token)
        if guest.friend != friend:
            raise CommerceError("UNAUTHORIZED", "This guest session belongs to another name", 401)
        if guest.diet != profile["diet"] or guest.allergens != profile["allergens"]:
            raise CommerceError("INVALID_INPUT", "Diet and allergies cannot change after joining this order", 409)
        _lock_guest_draft(db, guest)
    else:
        guests = db.scalars(select(GroupGuest).where(GroupGuest.code == code))
        if any(guest.friend.casefold() == friend.casefold() for guest in guests):
            raise CommerceError("NAME_TAKEN", "That name is already in this group. Reopen your existing session", 409)
        token = secrets.token_urlsafe(32)
        guest = GroupGuest(token_hash=sha256(token), code=code, friend=friend,
                           friend_key=friend.casefold(), diet=profile["diet"],
                           allergens=profile["allergens"])
        db.add(guest)
        db.flush()
        _lock_guest_draft(db, guest)
    line = db.get(GroupGuestItem, {"token_hash": guest.token_hash, "dish_id": dish.id})
    quantity = (line.quantity if line else 0) + body.quantity
    if quantity > cart.MAX_QUANTITY:
        raise CommerceError("INVALID_INPUT", f"At most {cart.MAX_QUANTITY} of one dish")
    if line:
        line.quantity = quantity
    else:
        db.add(GroupGuestItem(token_hash=guest.token_hash, dish_id=dish.id, quantity=quantity))
    db.flush()
    return _guest_state(db, guest, token)


@router.post("/group/{code}/items/remove")
def group_remove(code: str, body: GuestRemove, db: Session = DB) -> dict:
    link, _host = _group(db, code)
    guest = _group_guest(db, link, body.guest_token)
    _lock_guest_draft(db, guest)
    line = db.get(GroupGuestItem, {"token_hash": guest.token_hash, "dish_id": body.dish_id.upper()})
    if line is None:
        raise CommerceError("NOT_FOUND", "That dish is not in your selections", 404)
    db.delete(line)
    db.flush()
    return _guest_state(db, guest, body.guest_token)


@router.post("/group/{code}/submit")
def group_submit(code: str, body: GuestToken, db: Session = DB) -> dict:
    link, host = _group(db, code)
    guest = _group_guest(db, link, body.guest_token)
    claim = db.execute(
        update(GroupGuest)
        .where(GroupGuest.token_hash == guest.token_hash, GroupGuest.submitted.is_(False))
        .values(submitted=True)
        .execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        db.refresh(guest)
        if not guest.submitted:
            raise CommerceError("ALREADY_SUBMITTED", "Your selections are currently being submitted", 409)
        return {**_guest_state(db, guest, body.guest_token), "cart": cart.view_cart(db, host).model_dump()}
    lines = list(db.scalars(
        select(GroupGuestItem).where(GroupGuestItem.token_hash == guest.token_hash)
    ))
    if not lines:
        raise CommerceError("EMPTY_CART", "Add at least one dish before submitting", 409)
    current = cart.view_cart(db, host)
    if current.restaurant_id not in (None, link.restaurant_id):
        raise CommerceError("DIFFERENT_RESTAURANT", "The host has started a different order", 409)
    updated = current
    for line in lines:
        updated = cart.add_to_cart(
            db, host, line.dish_id, line.quantity, added_by=guest.friend,
            guest_diet=guest.diet, guest_allergens=guest.allergens,
        )
    guest.submitted = True
    db.flush()
    events.publish(host.id, {"type": "cart", "cart": updated.model_dump()})
    return {**_guest_state(db, guest, body.guest_token), "cart": updated.model_dump()}


@router.get("/group/{code}/status")
def group_status(
    code: str, user: User = Depends(current_user, scope="function"), db: Session = DB,
) -> dict:
    link, _host = _group(db, code)
    if link.user_id != user.id:
        raise CommerceError("NOT_FOUND", "This group link does not belong to you", 404)
    guests = db.scalars(select(GroupGuest).where(GroupGuest.code == code).order_by(GroupGuest.friend))
    return {"guests": [
        {"friend": guest.friend, "submitted": guest.submitted,
         "item_count": len(_guest_items(db, guest))}
        for guest in guests
    ]}
