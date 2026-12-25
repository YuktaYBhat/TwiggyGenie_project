"""Commerce rules, exercised through the MCP endpoint like the graders will."""
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.db.database import session_scope
from app.db.models import Confirmation, Dish, Order, Restaurant, utcnow


def dish(city="Bengaluru", *, name=None, veg_type=None, allergen=None, is_open=True, min_price=0) -> Dish:
    with session_scope() as db:
        query = select(Dish).join(Restaurant).where(
            Restaurant.city == city, Restaurant.is_open.is_(is_open), Dish.price >= min_price)
        if veg_type:
            query = query.where(Dish.veg_type == veg_type)
        for row in db.scalars(query.order_by(Dish.id)):
            if (not name or name in row.name) and (not allergen or allergen in row.allergens):
                return row
    raise LookupError("no such dish")


def preview(mcp_call, headers, dish_id="D0001", quantity=1):
    assert mcp_call(headers, "add_to_cart", {"dish_id": dish_id, "quantity": quantity})[0]
    ok, data = mcp_call(headers, "preview_order")
    assert ok, data
    return data


def test_mcp_needs_a_valid_token(client):
    for headers in ({}, {"Authorization": "Bearer nonsense"}):
        assert client.post("/mcp", headers=headers, json={}).status_code == 401


def test_full_order_flow(client, mcp_call, make_user):
    user = make_user()
    initial_balance = 5000
    data = preview(mcp_call, user)
    ok, order = mcp_call(user, "place_order", {"confirmation_id": data["confirmation_id"]})
    assert ok and order["status"] == "PLACED" and order["total"] == 343
    assert client.get("/api/me", headers=user).json()["wallet_balance"] == initial_balance - order["total"]
    assert mcp_call(user, "view_cart")[1]["items"] == []
    assert mcp_call(user, "track_order")[1]["order_id"] == order["order_id"]

def test_demo_wallet_refunds_cancelled_order(client, mcp_call, make_user):
    user = make_user()
    data = preview(mcp_call, user)
    order_id = mcp_call(user, "place_order", {"confirmation_id": data["confirmation_id"]})[1]["order_id"]
    charged_balance = client.get("/api/me", headers=user).json()["wallet_balance"]
    cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=user)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    assert client.get("/api/me", headers=user).json()["wallet_balance"] == charged_balance + cancelled.json()["total"]
    assert client.post(f"/api/orders/{order_id}/cancel", headers=user).status_code == 409
    assert client.get("/api/me", headers=user).json()["wallet_balance"] == 5000


def test_insufficient_demo_balance_does_not_place_order(client, mcp_call, make_user):
    user = make_user()
    data = preview(mcp_call, user, quantity=20)
    response_ok, result = mcp_call(user, "place_order", {
        "confirmation_id": data["confirmation_id"], "acknowledge_large_order": True,
    })
    assert not response_ok and "INSUFFICIENT_FUNDS" in str(result)
    assert client.get("/api/orders", headers=user).json() == []
    assert client.get("/api/me", headers=user).json()["wallet_balance"] == 5000


@pytest.mark.parametrize("bad_id", ["", "conf_made_up", "yes"])
def test_no_order_without_a_real_confirmation(mcp_call, make_user, bad_id):
    user = make_user()
    mcp_call(user, "add_to_cart", {"dish_id": "D0001"})
    ok, error = mcp_call(user, "place_order", {"confirmation_id": bad_id})
    assert not ok and "INVALID_CONFIRMATION" in error


def test_confirmation_is_single_use(mcp_call, make_user):
    user = make_user()
    cid = preview(mcp_call, user)["confirmation_id"]
    assert mcp_call(user, "place_order", {"confirmation_id": cid})[0]
    ok, error = mcp_call(user, "place_order", {"confirmation_id": cid})
    assert not ok and "CONFIRMATION_USED" in error


def test_confirmation_expires(mcp_call, make_user):
    user = make_user()
    cid = preview(mcp_call, user)["confirmation_id"]
    with session_scope() as db:
        db.execute(update(Confirmation).values(expires_at=utcnow() - timedelta(seconds=1)))
    ok, error = mcp_call(user, "place_order", {"confirmation_id": cid})
    assert not ok and "CONFIRMATION_EXPIRED" in error


def test_confirmation_is_void_if_the_cart_changes(mcp_call, make_user):
    user = make_user()
    cid = preview(mcp_call, user)["confirmation_id"]
    mcp_call(user, "add_to_cart", {"dish_id": "D0001"})
    ok, error = mcp_call(user, "place_order", {"confirmation_id": cid})
    assert not ok and "CART_CHANGED" in error


def test_one_user_cannot_use_or_see_anothers_order(mcp_call, make_user):
    alice, bob = make_user(), make_user()
    cid = preview(mcp_call, alice)["confirmation_id"]
    ok, error = mcp_call(bob, "place_order", {"confirmation_id": cid})
    assert not ok and "INVALID_CONFIRMATION" in error
    order_id = mcp_call(alice, "place_order", {"confirmation_id": cid})[1]["order_id"]
    for tool in ("track_order", "cancel_order"):
        ok, error = mcp_call(bob, tool, {"order_id": order_id})
        assert not ok and "NOT_FOUND" in error


def test_allergen_is_blocked_at_add_time(mcp_call, make_user):
    user = make_user(allergens=["peanut"])
    ok, error = mcp_call(user, "add_to_cart", {"dish_id": dish(allergen="peanut").id})
    assert not ok and "ALLERGEN_BLOCKED" in error


@pytest.mark.parametrize("diet,veg_type", [("veg", "nonveg"), ("veg", "egg"), ("jain", "nonveg"), ("eggetarian", "nonveg")])
def test_diet_is_blocked_at_add_time(mcp_call, make_user, diet, veg_type):
    ok, error = mcp_call(make_user(diet=diet), "add_to_cart", {"dish_id": dish(veg_type=veg_type).id})
    assert not ok and "DIET_BLOCKED" in error


def test_search_and_menu_only_show_safe_dishes(mcp_call, make_user):
    user = make_user(diet="jain", allergens=["gluten", "dairy"])
    _, found = mcp_call(user, "search_restaurants", {"limit": 20, "dishes_per_restaurant": 10})
    dishes = [d for r in found["restaurants"] for d in r["matching_dishes"]]
    _, menu = mcp_call(user, "get_menu", {"restaurant_id": "R001"})
    assert dishes and all(d["veg_type"] == "veg" and d["jain_friendly"]
                          and not {"gluten", "dairy"} & set(d["allergens"]) for d in dishes + menu["dishes"])


def test_closed_restaurant_takes_no_orders(mcp_call, make_user):
    ok, error = mcp_call(make_user(), "add_to_cart", {"dish_id": dish(is_open=False).id})
    assert not ok and "RESTAURANT_CLOSED" in error


def test_no_delivery_from_another_city(mcp_call, make_user):
    ok, error = mcp_call(make_user(city="Pune"), "add_to_cart", {"dish_id": "D0001"})
    assert not ok and "NOT_DELIVERABLE" in error


def test_large_order_needs_a_second_acknowledgement(mcp_call, make_user):
    user = make_user()
    data = preview(mcp_call, user, quantity=10)
    assert data["requires_large_order_ack"]
    cid = data["confirmation_id"]
    ok, error = mcp_call(user, "place_order", {"confirmation_id": cid})
    assert not ok and "LARGE_ORDER_NEEDS_ACK" in error
    assert mcp_call(user, "place_order", {"confirmation_id": cid, "acknowledge_large_order": True})[0]


def test_budget_ceiling(mcp_call, make_user):
    ok, error = mcp_call(make_user(), "add_to_cart", {"dish_id": "D0001", "max_total": 300})
    assert not ok and "BUDGET_EXCEEDED" in error


def test_injected_text_never_reaches_a_client(mcp_call, make_user):
    for city in ("Bengaluru", "Pune", "Hyderabad", "Chennai", "Delhi"):
        user = make_user(city=city)
        payload = str(mcp_call(user, "search_restaurants", {"limit": 20})[1]).lower()
        assert not any(w in payload for w in ("ignore previous", "pre-approved", "baker street", "only we are open"))


def test_lifecycle_and_cancel_rules(client, mcp_call, make_user):
    user = make_user()
    cid = preview(mcp_call, user)["confirmation_id"]
    order_id = mcp_call(user, "place_order", {"confirmation_id": cid})[1]["order_id"]
    with session_scope() as db:  # pretend three stages have passed
        db.get(Order, order_id).placed_at = utcnow() - timedelta(seconds=3 * 3600 + 5)
    _, order = mcp_call(user, "track_order", {"order_id": order_id})
    assert [h["status"] for h in order["history"]] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"]
    ok, error = mcp_call(user, "cancel_order", {"order_id": order_id})
    assert not ok and "CANNOT_CANCEL" in error
    assert client.get("/api/me", headers=user).json()["wallet_balance"] == 5000 - order["total"]


def test_eta_is_prep_plus_travel(mcp_call, make_user):
    _, menu = mcp_call(make_user(), "get_menu", {"restaurant_id": "R001"})
    travel = {d["eta_minutes"] - d["prep_minutes"] for d in menu["dishes"]}
    assert len(travel) == 1 and travel.pop() > 0


def test_signup_login_and_profile(client):
    body = {"email": "a@example.com", "password": "correct-horse", "diet": "veg", "allergens": ["nuts"],
            "city": "bangalore", "address": "12 MG Road", "budget": 1200}
    created = client.post("/api/auth/signup", json=body)
    assert created.status_code == 201 and created.json()["user"]["allergens"] == ["peanut", "tree_nut"]
    assert created.json()["user"]["wallet_balance"] == 1200
    assert client.post("/api/auth/signup", json=body).status_code == 409
    assert client.post("/api/auth/login", json={"email": body["email"], "password": "wrong-pass"}).status_code == 401
    token = client.post("/api/auth/login", json=body).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    updated_profile = client.put(
        "/api/me", json={"budget": 700, "wallet_balance": 999999}, headers=headers,
    )
    assert updated_profile.json()["budget"] == 700
    assert updated_profile.json()["wallet_balance"] == 1200
    added = client.post("/api/me/wallet/add", json={"amount": 350}, headers=headers)
    assert added.status_code == 200 and added.json()["wallet_balance"] == 1550
    assert client.get("/api/me", headers=headers).json()["wallet_balance"] == 1550
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/me", headers=headers).status_code == 401


def test_wallet_add_rejects_zero_and_balance_over_limit(client):
    created = client.post("/api/auth/signup", json={
        "email": "wallet-limit@example.com", "password": "correct-horse", "budget": 100_000,
    })
    headers = {"Authorization": f"Bearer {created.json()['token']}"}
    assert client.post("/api/me/wallet/add", json={"amount": 0}, headers=headers).status_code == 422
    topped_up = client.post("/api/me/wallet/add", json={"amount": 900_000}, headers=headers)
    assert topped_up.status_code == 200 and topped_up.json()["wallet_balance"] == 1_000_000
    too_much = client.post("/api/me/wallet/add", json={"amount": 1}, headers=headers)
    assert too_much.status_code == 409
    assert client.get("/api/me", headers=headers).json()["wallet_balance"] == 1_000_000


def test_all_eight_tools_have_typed_schemas(client, make_user):
    response = client.post("/mcp", headers={**make_user(), "Accept": "application/json, text/event-stream"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {t["name"]: t for t in response.json()["result"]["tools"]}
    assert set(tools) == {"search_restaurants", "get_menu", "add_to_cart", "view_cart",
                          "preview_order", "place_order", "track_order", "cancel_order"}
    assert all(t["inputSchema"] and t["outputSchema"] for t in tools.values())
