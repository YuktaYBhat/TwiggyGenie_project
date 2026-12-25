"""One chat turn of Genie.

    message -> read safety facts -> is it a "yes"? -> planner (LLM or rules)
            -> code shows the cart preview -> wait for "yes"

The model decides what to search and add. Code decides whether money is spent.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import re
import time
from datetime import datetime
from typing import AsyncIterator

from sqlalchemy import delete

from app import guardrails
from app.auth.security import issue_token
from app.commerce import cart as cart_service
from app.commerce import geo, orders
from app.core.config import settings
from app.db.database import session_scope
from app.db.models import AuthToken, ChatConversation, ChatState, User, utcnow

from . import llm
from .intent import extract, is_no, is_quantity_only, is_yes, normalise
from .planner import DISH_WORDS, Planner, _words_for
from .toolbox import Toolbox, connect

log = logging.getLogger("twiggy.genie")
_locks: dict[int, asyncio.Lock] = {}
llm_transport = None  # tests inject a fake model API here
LLM_REQUEST_TIMEOUT_SECONDS = 45


def fresh_state() -> dict:
    return {"history": [], "constraints": {"allergens": []}, "pending": None}


def load_state(user_id: int, conversation_id: str | None = None) -> dict:
    with session_scope() as db:
        row = db.get(ChatConversation, conversation_id) if conversation_id else db.get(ChatState, user_id)
        if conversation_id and (row is None or row.user_id != user_id):
            raise ValueError("Conversation not found")
        return copy.deepcopy(row.state) if row else fresh_state()


def save_state(user_id: int, state: dict, conversation_id: str | None = None) -> None:
    with session_scope() as db:
        row = db.get(ChatConversation, conversation_id) if conversation_id else db.get(ChatState, user_id)
        if row:
            if conversation_id and row.user_id != user_id:
                raise ValueError("Conversation not found")
            row.state = copy.deepcopy(state)
            if conversation_id:
                row.updated_at = utcnow()
                if row.title == "New chat" and state["history"]:
                    row.title = state["history"][0]["content"][:80]
        else:
            db.add(ChatState(user_id=user_id, state=copy.deepcopy(state)))


def _context(user_id: int, state: dict) -> tuple[dict, str]:
    """Facts about the user for this turn."""
    with session_scope() as db:
        user = db.get(User, user_id)
        current = cart_service.view_cart(db, user)
        usual = orders.usual_orders(db, user)
        info = {"city": user.city, "diet": user.diet, "allergens": user.allergens,
                "budget": user.budget, "usual": usual, "cart": current.model_dump()}
        token = issue_token(db, user.id, "agent", days=1)
    info["token"] = token
    c = state["constraints"]
    info["effective_diet"] = guardrails.strictest_diet(info["diet"], c.get("diet"))
    info["avoid"] = sorted(set(info["allergens"]) | set(c.get("allergens", [])))
    cart_text = ", ".join(
        f"{i['quantity']}x {i['name']} ({i['dish_id']})" for i in info["cart"]["items"]) or "empty"
    usual_text = "; ".join(f"{u['name']} from {u['restaurant_name']}" for u in usual[:3]) or "none"
    prompt = (
        f"City: {info['city']}. Diet: {info['effective_diet']}. Must avoid: {', '.join(info['avoid']) or 'nothing'}. "
        f"Default budget: ₹{info['budget']}. Stated limits this chat: total ₹{c.get('max_total') or '-'}, "
        f"delivery {c.get('max_eta') or '-'} min. Cart: {cart_text}. Usual orders: {usual_text}. "
        f"Local time: {datetime.now(geo.IST):%A %H:%M}.")
    return info, prompt


async def _preview(toolbox: Toolbox, state: dict, emit) -> str:
    """Code, not the model, produces the preview the user is asked to approve."""
    result = await toolbox.call("preview_order")
    if not result.ok:
        state["pending"] = None
        return f"I can't check out yet: {result.message}"
    data = result.data
    total = data["cart"]["total"]
    large = data["requires_large_order_ack"]
    state["pending"] = {"confirmation_id": data["confirmation_id"], "total": total,
                        "large": large, "first_yes": False}
    await emit({"type": "preview", "preview": {k: v for k, v in data.items() if k != "confirmation_id"}})
    lines = ", ".join(f"{i['quantity']} × {i['name']} (₹{i['line_total']})" for i in data["cart"]["items"])
    notes = f" Note: {'; '.join(data['warnings'])}." if data["warnings"] else ""
    return (f"Cart from {data['cart']['restaurant_name']}: {lines}. Total ₹{total}, "
            f"about {data['cart']['eta_minutes']} min to {data['delivery_address']}.{notes} "
            "Reply \"yes\" to place the order, or send a number to change plates.")


async def _change_quantity(toolbox: Toolbox, state: dict, quantity: int, dish: dict | None = None) -> str:
    cart_result = await toolbox.call("view_cart")
    items = cart_result.data.get("items", []) if cart_result.ok else []
    if not items:
        state["pending"] = None
        state.pop("quantity_change_selection", None)
        return "Your cart is empty, so there are no plates to change."
    if dish is None:
        if len(items) > 1:
            state["quantity_change_selection"] = quantity
            choices = "; ".join(f"{index}. {item['name']}" for index, item in enumerate(items, 1))
            return f"Which dish would you like to change to {quantity} plates? {choices}"
        dish = items[0]
    result = await toolbox.call("add_to_cart", {
        "dish_id": dish["dish_id"], "quantity": quantity, "mode": "set",
    })
    if not result.ok:
        return f"I couldn't change the quantity: {result.message}"
    state.pop("quantity_change_selection", None)
    return f"Updated {dish['name']} to {quantity} plate(s).\n\n" + await _preview(
        toolbox, state, toolbox.emit)


async def _confirm(toolbox: Toolbox, state: dict) -> str:
    pending = state["pending"]
    if pending["large"] and not pending["first_yes"]:
        pending["first_yes"] = True
        return (f"This order is ₹{pending['total']}, above ₹{settings.large_order_threshold}. "
                "Please confirm once more: reply \"yes\" to place it.")
    result = await toolbox.call("place_order", {
        "confirmation_id": pending["confirmation_id"],
        "acknowledge_large_order": pending["large"]})
    state["pending"] = None
    if result.ok:
        state["constraints"].pop("max_total", None)
        state["constraints"].pop("max_eta", None)
        o = result.data
        return (f"Order placed: {o['order_id']} from {o['restaurant_name']}, ₹{o['total']}, "
                f"arriving in about {o['eta_minutes']} minutes.")
    if result.code in ("CONFIRMATION_EXPIRED", "CART_CHANGED", "INVALID_CONFIRMATION"):
        return f"{result.message}. " + await _preview(toolbox, state, toolbox.emit)
    return f"I couldn't place the order: {result.message}"


async def _turn(app, user_id: int, message: str, emit, conversation_id: str | None = None) -> None:
    started = time.perf_counter()
    state = load_state(user_id, conversation_id)
    facts = extract(message)
    constraints = state["constraints"]
    constraints["allergens"] = sorted(set(constraints.get("allergens", [])) | set(facts.allergens))
    if facts.diet:
        constraints["diet"] = guardrails.strictest_diet(constraints.get("diet"), facts.diet)
    if facts.max_total:
        constraints["max_total"] = facts.max_total
    if facts.max_eta:
        constraints["max_eta"] = facts.max_eta

    info, prompt = _context(user_id, state)
    usage = {"input": 0, "output": 0}
    mode = "rules"
    streamed = False

    async def relay(event: dict) -> None:
        nonlocal streamed
        streamed = streamed or event["type"] == "token"
        await emit(event)

    async with connect(app, info["token"], constraints, relay) as toolbox:
        reply = ""
        quantity_change_selection = state.get("quantity_change_selection")
        if quantity_change_selection is not None:
            normalized_message = normalise(message)
            if is_quantity_only(message):
                result = await toolbox.call("view_cart")
                items = result.data.get("items", [])
                if facts.quantity and 1 <= facts.quantity <= len(items):
                    reply = await _change_quantity(
                        toolbox, state, quantity_change_selection, items[facts.quantity - 1])
                else:
                    choices = "; ".join(
                        f"{index}. {item['name']}" for index, item in enumerate(items, 1))
                    reply = f"Which dish should I change? Reply with its number or name: {choices}."
            else:
                result = await toolbox.call("view_cart")
                matches = [
                    item for item in result.data.get("items", [])
                    if normalise(item["name"]) in normalized_message
                    or normalized_message in normalise(item["name"])
                ]
                if len(matches) == 1:
                    reply = await _change_quantity(toolbox, state, quantity_change_selection, matches[0])
                else:
                    names = "; ".join(item["name"] for item in result.data.get("items", []))
                    reply = f"Which dish should I change? Please name one of these: {names}."
        elif state["pending"] and is_quantity_only(message):
            reply = await _change_quantity(toolbox, state, facts.quantity or 1)
        elif state["pending"] and is_yes(message):
            reply = await _confirm(toolbox, state)
        elif state["pending"] and is_no(message):
            state["pending"] = None
            reply = "Okay, I haven't ordered anything. Your cart is saved."
        else:
            had_pending, state["pending"] = bool(state["pending"]), None
            open_options = state.pop("options", None)
            open_replace = state.pop("replace", None)
            toolbox.allow_cancel = bool(re.search(r"\bcancel", message, re.I))
            has_named_item = bool(_words_for(normalise(message)))
            use_menu_matcher = bool(open_options) or (facts.quantity is None and has_named_item)
            if use_menu_matcher:
                if open_options:
                    state["options"] = open_options
                planner = Planner(toolbox, state, info["city"], info["effective_diet"],
                                  info["avoid"], info["usual"])
                reply = await planner.handle(message, facts)
            else:
                original_cart = {
                    (item["dish_id"], item["quantity"]) for item in info["cart"]["items"]
                }
                if settings.llm_api_key:
                    try:
                        reply = await asyncio.wait_for(
                            llm.run(toolbox, state["history"], message, prompt, relay,
                                    usage, llm_transport),
                            timeout=LLM_REQUEST_TIMEOUT_SECONDS,
                        )
                        mode = settings.llm_model
                    except asyncio.TimeoutError:
                        log.warning("Gemini request timed out after %s seconds; using rules",
                                    LLM_REQUEST_TIMEOUT_SECONDS)
                    except Exception as exc:  # outage, quota, bad key: keep serving
                        reason = str(exc).strip() or "no error details"
                        log.warning("LLM unavailable, using rules (%s): %s",
                                    type(exc).__name__, reason, exc_info=True)
                if mode == "rules" and not toolbox.cart_changed:
                    with session_scope() as db:
                        live_cart = cart_service.view_cart(db, db.get(User, user_id))
                    current_cart = {
                        (item.dish_id, item.quantity) for item in live_cart.items
                    }
                    toolbox.cart_changed = current_cart != original_cart
                    if not toolbox.cart_changed:
                        if open_options:
                            state["options"] = open_options
                        if open_replace:
                            state["replace"] = open_replace
                        planner = Planner(toolbox, state, info["city"], info["effective_diet"],
                                          info["avoid"], info["usual"])
                        reply = await planner.handle(message, facts)
            with session_scope() as db:
                has_items = bool(cart_service.view_cart(db, db.get(User, user_id)).items)
            # While Genie is waiting for an answer, a "yes" must answer that question,
            # not buy an older cart. So no preview until the question is settled.
            asking = not toolbox.cart_changed and (
                state.get("options") or state.get("replace") or reply.rstrip().endswith("?"))
            if has_items and not asking and (toolbox.cart_changed or had_pending):
                summary = await _preview(toolbox, state, relay)
                if streamed:
                    await emit({"type": "token", "text": "\n\n" + summary})
                reply = f"{reply}\n\n{summary}" if reply else summary

        if not streamed:
            await emit({"type": "token", "text": reply})
        state["history"] = [*state["history"], {"role": "user", "content": message},
                            {"role": "assistant", "content": reply}]
        save_state(user_id, state, conversation_id)
        with session_scope() as db:
            current = cart_service.view_cart(db, db.get(User, user_id))
        await emit({"type": "cart", "cart": current.model_dump()})
        cost = (usage["input"] * settings.llm_input_price + usage["output"] * settings.llm_output_price) / 1e6
        await emit({"type": "done", "metrics": {
            "mode": mode, "tool_calls": toolbox.calls,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "input_tokens": usage["input"], "output_tokens": usage["output"],
            "cost_usd": round(cost, 6)}, "awaiting_confirmation": bool(state["pending"])})


def _drop_agent_tokens(user_id: int) -> None:
    with session_scope() as db:
        db.execute(delete(AuthToken).where(AuthToken.user_id == user_id, AuthToken.kind == "agent"))


async def chat(
    app, user_id: int, message: str, conversation_id: str | None = None,
) -> AsyncIterator[dict]:
    """Stream the events of one turn. Turns of the same user never overlap."""
    queue: asyncio.Queue = asyncio.Queue()

    async def work() -> None:
        try:
            async with _locks.setdefault(user_id, asyncio.Lock()):
                try:
                    await _turn(app, user_id, message, queue.put, conversation_id)
                finally:
                    _drop_agent_tokens(user_id)
        except Exception:
            log.exception("chat turn failed")
            await queue.put({"type": "error", "text": "Something went wrong. Please try again."})
        finally:
            await queue.put(None)

    task = asyncio.create_task(work())
    while (event := await queue.get()) is not None:
        yield event
    await task
