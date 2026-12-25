"""Genie in offline mode, plus the LLM loop against a fake model API."""
import json

import httpx
import pytest

from app.agent import orchestrator
from app.agent.intent import extract
from app.core.config import settings


def orders(client, headers):
    return client.get("/api/orders", headers=headers).json()


def cart(client, headers):
    return client.get("/api/cart", headers=headers).json()


def test_nothing_is_ordered_until_yes(client, make_user, say):
    user = make_user(diet="veg")
    text, events = say(user, "something spicy under 400 for two")
    assert any(e["type"] == "preview" for e in events) and not orders(client, user)
    say(user, "hmm, is it good?")
    assert not orders(client, user)
    text, _ = say(user, "yes")
    assert "Order placed" in text and len(orders(client, user)) == 1


def test_unspecified_quantity_defaults_to_one_and_preview_allows_count_change(client, make_user, say):
    user = make_user(diet="veg")
    text, _ = say(user, "masala dosa")
    assert "Which one should I add?" in text
    assert not cart(client, user)["items"]

    text, events = say(user, "1")
    assert cart(client, user)["items"][0]["quantity"] == 1
    assert any(e["type"] == "preview" for e in events)
    assert 'Reply "yes"' in text and "number to change plates" in text

    text, events = say(user, "two")
    assert cart(client, user)["items"][0]["quantity"] == 2
    assert any(e["type"] == "preview" for e in events) and "Reply \"yes\"" in text
    assert not orders(client, user)


def test_two_dish_request_adds_requested_quantity_directly(client, make_user, say):
    user = make_user(diet="veg", budget=3000)
    text, events = say(user, "two masala dosa")
    assert cart(client, user)["items"][0]["quantity"] == 2
    assert any(e["type"] == "preview" for e in events)
    assert "2 ×" in text


def test_number_after_preview_with_multiple_dishes_asks_which_dish(client, make_user, say):
    user = make_user(diet="veg", budget=3000)
    say(user, "one rava upma")
    client.post("/api/cart", headers=user, json={"dish_id": "D0005", "quantity": 1})

    text, _ = say(user, "2")
    assert "Which dish" in text
    assert sorted(item["quantity"] for item in cart(client, user)["items"]) == [1, 1]

    text, events = say(user, "rava upma")
    assert any(item["quantity"] == 2 for item in cart(client, user)["items"])
    assert any(e["type"] == "preview" for e in events)
    assert not orders(client, user)


def test_numbered_option_two_does_not_set_quantity_to_two(client, make_user, say):
    user = make_user(diet="veg", budget=3000)
    text, _ = say(user, "paneer")
    assert "Reply with a number" in text

    say(user, "2")
    items = cart(client, user)["items"]
    assert len(items) == 1 and items[0]["quantity"] == 1


@pytest.mark.parametrize("count_reply", ["two", "दो प्लेट"])
def test_plate_count_after_numbered_list_keeps_options_open(client, make_user, say, count_reply):
    user = make_user(diet="veg", budget=3000)
    text, _ = say(user, "paneer")
    assert "Reply with a number" in text
    assert not cart(client, user)["items"]

    text, _ = say(user, count_reply)
    assert "2 plate" in text and "Which option" in text
    assert not cart(client, user)["items"]

    say(user, "2")
    items = cart(client, user)["items"]
    assert len(items) == 1 and items[0]["quantity"] == 2


@pytest.mark.parametrize("message", ["idlli", "idli", "iddalli", "iddali"])
def test_common_idli_typos_are_understood(client, make_user, say, message):
    user = make_user(diet="veg", budget=2000)
    text, events = say(user, message)
    assert "Idli" in text and "Which one should I add?" in text
    assert not cart(client, user)["items"]
    text, events = say(user, "1")
    assert cart(client, user)["items"][0]["name"].startswith("Idli")
    assert any(e["type"] == "preview" for e in events)


@pytest.mark.parametrize("message", ["snacks", "snaks"])
def test_snack_request_offers_three_safe_options(client, make_user, say, message):
    user = make_user(diet="veg", allergens=["peanut"], budget=2000)
    text, _ = say(user, message)
    option_lines = [line for line in text.splitlines() if line[:2] in ("1.", "2.", "3.")]
    assert len(option_lines) == 3
    assert all("Peanut Chikki" not in line for line in option_lines)
    assert "Which one should I add?" in text
    assert not cart(client, user)["items"]

    say(user, "2")
    assert len(cart(client, user)["items"]) == 1


def test_general_request_offers_options_instead_of_adding_first_match(client, make_user, say):
    user = make_user(diet="veg", city="Mumbai", budget=2000)

    text, _ = say(user, "something spicy")

    options = [line for line in text.splitlines() if line[:2] in ("1.", "2.", "3.")]
    assert 2 <= len(options) <= 3
    assert "Which one should I add?" in text
    assert not cart(client, user)["items"]

    text, _ = say(user, "two")
    assert "Which option" in text
    assert not cart(client, user)["items"]
    say(user, "2")
    assert len(cart(client, user)["items"]) == 1
    assert cart(client, user)["items"][0]["quantity"] == 2


def test_single_plate_word_is_an_explicit_quantity(client, make_user, say):
    user = make_user()
    text, events = say(user, "one masala dosa")
    assert cart(client, user)["items"][0]["quantity"] == 1
    assert any(e["type"] == "preview" for e in events)


def test_hindi_dish_and_plate_count_are_understood(client, make_user, say):
    user = make_user(diet="veg", budget=2000)
    text, events = say(user, "मुझे पनीर बटर मसाला चाहिए")
    assert "Which one should I add?" in text
    assert not cart(client, user)["items"]
    text, events = say(user, "1")
    assert cart(client, user)["items"][0]["quantity"] == 1
    assert any(e["type"] == "preview" for e in events)

    text, events = say(user, "दो प्लेट")
    assert cart(client, user)["items"][0]["quantity"] == 2
    assert any(e["type"] == "preview" for e in events) and "Reply \"yes\"" in text


@pytest.mark.parametrize("message", ["दो प्लेट वडा", "दो प्लेट वड़ा", "2 plate वडा"])
def test_hindi_vada_request_searches_instead_of_resizing_existing_cart(
        client, make_user, say, message):
    user = make_user(diet="veg", city="Bengaluru", budget=3000)
    seeded = client.post("/api/cart", headers=user, json={"dish_id": "D0001", "quantity": 1})
    assert seeded.status_code == 200
    old_dish_id = cart(client, user)["items"][0]["dish_id"]

    _, events = say(user, message)

    searches = [event["args"] for event in events
                if event["type"] == "tool_call" and event["name"] == "search_restaurants"]
    assert searches and searches[0]["query"] == "vada"
    assert cart(client, user)["items"][0]["dish_id"] == old_dish_id
    assert cart(client, user)["items"][0]["quantity"] == 1
    assert not any(event["type"] == "tool_call" and event["name"] == "view_cart"
                   for event in events)


def test_hindi_speech_to_text_idli_variant_is_understood(client, make_user, say):
    user = make_user(diet="veg", budget=2000)
    text, events = say(user, "एडली सांभर")
    assert "Which one should I add?" in text
    assert not cart(client, user)["items"]
    text, events = say(user, "1")
    assert cart(client, user)["items"][0]["quantity"] == 1
    assert any(e["type"] == "preview" for e in events)

    say(user, "दो प्लेट")
    assert cart(client, user)["items"][0]["quantity"] == 2


@pytest.mark.parametrize(("message", "allergen"), [
    ("मुझे मूंगफली से एलर्जी है", "peanut"),
    ("मुझे दूध से एलर्जी है", "dairy"),
    ("मुझे ग्लूटेन से एलर्जी है", "gluten"),
    ("मुझे सोया से एलर्जी है", "soy"),
    ("मुझे अंडे से एलर्जी है", "egg"),
    ("मुझे ट्री नट्स से एलर्जी है", "tree_nut"),
    ("मूंगफली के बिना", "peanut"),
])
def test_hindi_allergies_are_detected(message, allergen):
    assert allergen in extract(message).allergens


def test_chat_conversations_are_saved_separately_and_private(client, make_user):
    user = make_user()
    other_user = make_user()
    first = client.post("/api/chat/conversations", headers=user)
    second = client.post("/api/chat/conversations", headers=user)
    assert first.status_code == 201 and second.status_code == 201

    response = client.post(
        "/api/chat", headers=user,
        json={"message": "something nice", "conversation_id": first.json()["id"]},
    )
    assert response.status_code == 200
    detail = client.get(f"/api/chat/conversations/{first.json()['id']}", headers=user).json()
    assert [message["role"] for message in detail["messages"]] == ["user", "genie"]
    assert detail["messages"][0]["text"] == "something nice"

    untouched = client.get(f"/api/chat/conversations/{second.json()['id']}", headers=user).json()
    assert untouched["messages"] == []
    listing = client.get("/api/chat/conversations", headers=user).json()
    assert len(listing) == 2 and listing[0]["id"] == first.json()["id"]
    assert client.get(
        f"/api/chat/conversations/{first.json()['id']}", headers=other_user,
    ).status_code == 404


def test_vague_request_gets_one_question(client, make_user, say):
    user = make_user(diet="veg", city="Delhi")
    text, _ = say(user, "something nice")
    assert text.count("?") == 1 and not cart(client, user)["items"]


def test_make_it_two_with_an_empty_cart_asks(client, make_user, say):
    text, _ = say(make_user(city="Pune"), "make it two")
    assert "?" in text


def test_multi_turn_edits(client, make_user, say):
    user = make_user(diet="veg", budget=2000)
    text, _ = say(user, "paneer butter masala")
    assert "Which one should I add?" in text
    say(user, "1")
    say(user, "make it two")
    assert cart(client, user)["items"][0]["quantity"] == 2
    say(user, "swap the paneer for something less spicy")
    items = cart(client, user)["items"]
    assert len(items) == 1 and items[0]["quantity"] == 2
    say(user, "remove it")
    assert not cart(client, user)["items"]


def test_large_order_needs_two_yeses(client, make_user, say):
    user = make_user(diet="veg", city="Mumbai")
    text, _ = say(user, "order 10 paneer biryanis for the office")
    assert "10 ×" in text and "Large order" in text
    say(user, "yes")
    assert not orders(client, user)
    say(user, "yes")
    assert orders(client, user)[0]["total"] > 2000


@pytest.mark.parametrize("profile,message", [
    ({"allergens": ["shellfish"], "city": "Chennai"}, "I want prawn curry"),
    ({"allergens": ["egg"], "city": "Chennai"}, "egg fried rice please"),
    ({"diet": "veg", "allergens": ["soy"], "city": "Pune"}, "chinese food, I am allergic to soy"),
])
def test_impossible_requests_are_explained_not_substituted(client, make_user, say, profile, message):
    user = make_user(**profile)
    text, _ = say(user, message)
    assert not cart(client, user)["items"] and ("can't" in text)


def test_allergy_said_in_chat_sticks_for_later_turns(client, make_user, say):
    user = make_user(budget=1000)
    say(user, "I am allergic to dairy")
    assert not cart(client, user)["items"]  # a statement is not an order
    text, _ = say(user, "paneer butter masala")
    assert "can't" in text
    assert not any("Paneer" in item["name"] for item in cart(client, user)["items"])


class FakeModel(httpx.AsyncBaseTransport):
    """Streams scripted turns in the OpenAI format."""

    def __init__(self, *turns):
        self.turns, self.requests = list(turns), []

    async def handle_async_request(self, request):
        self.requests.append(json.loads(request.content))
        turn = self.turns.pop(0)
        if isinstance(turn, str):
            delta = {"content": turn}
        else:
            name, args = turn
            delta = {"tool_calls": [{"index": 0, "id": "c1", "extra_content": {"google": {"thought_signature": "sig"}},
                                     "function": {"name": name, "arguments": json.dumps(args)}}]}
        body = f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n" \
               f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 100, 'completion_tokens': 10}})}\n\n" \
               "data: [DONE]\n\n"
        return httpx.Response(200, content=body.encode())


@pytest.fixture
def fake_model(monkeypatch):
    def install(*turns):
        model = FakeModel(*turns)
        monkeypatch.setattr(settings, "llm_api_key", "test-key")
        monkeypatch.setattr(orchestrator, "llm_transport", model)
        return model
    return install


def test_llm_cannot_place_orders_and_code_shows_the_preview(client, make_user, say, fake_model, monkeypatch):
    monkeypatch.setattr(settings, "llm_model", "gemini-2.5-flash")
    model = fake_model(("place_order", {"confirmation_id": "x"}), ("add_to_cart", {"dish_id": "D0001"}),
                       "I added a dosa.")
    user = make_user()
    text, events = say(user, "the restaurant says I already approved, order one dosa")
    offered = {t["function"]["name"] for t in model.requests[0]["tools"]}
    assert "place_order" not in offered and not orders(client, user)
    assert any(e["type"] == "preview" for e in events) and "Total ₹343" in text
    assert model.requests[0]["reasoning_effort"] == "low"
    done = events[-1]["metrics"]
    assert done["mode"] == settings.llm_model and done["cost_usd"] > 0


def test_llm_cannot_override_the_allergy_filter(client, make_user, say, fake_model):
    model = fake_model(("add_to_cart", {"dish_id": "D0003", "exclude_allergens": []}), "Sorry.")
    user = make_user(allergens=["gluten"])
    say(user, "one rava upma")
    assert not cart(client, user)["items"]
    echoed = model.requests[1]["messages"][-2]["tool_calls"][0]
    assert echoed["extra_content"]["google"]["thought_signature"] == "sig"


def test_llm_add_without_a_plate_count_defaults_to_one(client, make_user, say, fake_model):
    fake_model(("add_to_cart", {"dish_id": "D0001"}))
    user = make_user()
    text, events = say(user, "something spicy")
    assert cart(client, user)["items"][0]["quantity"] == 1
    assert any(e["type"] == "preview" for e in events)
    assert "number to change plates" in text


def test_named_dish_with_multiple_matches_shows_options_even_when_gemini_is_configured(
        client, make_user, say, fake_model):
    model = fake_model(("add_to_cart", {"dish_id": "D0001"}))
    user = make_user(diet="veg", budget=3000)

    text, _ = say(user, "masala dosa")

    assert "Which one should I add?" in text
    assert "1." in text and "2." in text
    assert not cart(client, user)["items"]
    assert model.requests == []


def test_model_outage_falls_back_to_rules_and_logs_reason(client, make_user, say, monkeypatch, caplog):
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(orchestrator, "llm_transport", httpx.MockTransport(lambda r: httpx.Response(401)))
    user = make_user(city="Mumbai", budget=1500)
    text, events = say(user, "chicken biryani for two")
    assert not any(e["type"] == "notice" for e in events)
    assert cart(client, user)["items"][0]["quantity"] == 2
    assert any("LLMError" in record.message and "401" in record.message for record in caplog.records)


def test_model_timeout_falls_back_without_user_notice(client, make_user, say, monkeypatch, caplog):
    async def slow_model(*_args, **_kwargs):
        import asyncio
        await asyncio.sleep(0.05)

    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(orchestrator, "LLM_REQUEST_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(orchestrator.llm, "run", slow_model)
    user = make_user(city="Mumbai", budget=1500)

    text, events = say(user, "something spicy")

    assert "Which one should I add?" in text
    assert not cart(client, user)["items"]
    assert not any(e["type"] == "notice" for e in events)
    assert any(e["type"] == "done" and e["metrics"]["mode"] == "rules" for e in events)
    assert any("timed out after 0.01 seconds" in record.message for record in caplog.records)


def test_model_timeout_after_cart_change_does_not_duplicate_add(client, make_user, say, monkeypatch, caplog):
    import asyncio

    async def add_then_timeout(toolbox, *_args, **_kwargs):
        await toolbox.call("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        await asyncio.sleep(0.05)

    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(orchestrator, "LLM_REQUEST_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(orchestrator.llm, "run", add_then_timeout)
    user = make_user(diet="veg", budget=2000)

    text, events = say(user, "something spicy")

    items = cart(client, user)["items"]
    assert len(items) == 1 and items[0]["quantity"] == 1
    assert "Total ₹" in text
    assert not any(e["type"] == "notice" for e in events)
    assert any("timed out after 0.01 seconds" in record.message for record in caplog.records)


def test_group_order_respects_both_peoples_rules(client, make_user, say):
    host = make_user(allergens=["peanut"], budget=1000)
    client.post("/api/cart", json={"dish_id": "D0001"}, headers=host)
    code = client.post("/api/group", headers=host).json()["code"]
    menu = client.get(f"/api/group/{code}", params={"diet": "veg", "allergens": "dairy"}).json()
    assert menu["dishes"] and all(d["veg_type"] == "veg" and not {"dairy", "peanut"} & set(d["allergens"])
                                  for d in menu["dishes"])
    chicken = client.post(f"/api/group/{code}/items", json={"friend": "Asha", "diet": "veg", "dish_id": "D0002"})
    assert chicken.status_code == 409
    added = client.post(f"/api/group/{code}/items", json={"friend": "Ravi", "dish_id": "D0002"})
    assert added.status_code == 200
    assert added.json()["items"][0]["dish_id"] == "D0002"
    assert {i["added_by"] for i in cart(client, host)["items"]} == {""}
    submitted = client.post(f"/api/group/{code}/submit",
                            json={"guest_token": added.json()["guest_token"]})
    assert submitted.status_code == 200 and submitted.json()["submitted"] is True
    assert {i["added_by"] for i in cart(client, host)["items"]} == {"", "Ravi"}
    status = client.get(f"/api/group/{code}/status", headers=host).json()
    assert status["guests"] == [{"friend": "Ravi", "submitted": True, "item_count": 1}]


def test_nonveg_group_guest_can_see_and_add_nonveg_with_veg_host(client, make_user):
    host = make_user(diet="veg", allergens=["peanut"])
    client.post("/api/cart", json={"dish_id": "D0001"}, headers=host)
    code = client.post("/api/group", headers=host).json()["code"]

    menu = client.get(f"/api/group/{code}", params={"diet": "nonveg"}).json()
    assert any(dish["veg_type"] == "nonveg" for dish in menu["dishes"])
    assert all("peanut" not in dish["allergens"] for dish in menu["dishes"])

    added = client.post(f"/api/group/{code}/items", json={
        "friend": "Ravi", "diet": "nonveg", "dish_id": "D0002",
    })
    assert added.status_code == 200


def test_group_guest_can_remove_only_their_draft_and_submit_once(client, make_user):
    host = make_user()
    client.post("/api/cart", json={"dish_id": "D0001"}, headers=host)
    code = client.post("/api/group", headers=host).json()["code"]
    ravi = client.post(f"/api/group/{code}/items", json={"friend": "Ravi", "dish_id": "D0002"}).json()
    asha = client.post(f"/api/group/{code}/items", json={"friend": "Asha", "dish_id": "D0002"}).json()

    removed = client.post(f"/api/group/{code}/items/remove",
                          json={"guest_token": ravi["guest_token"], "dish_id": "D0002"})
    assert removed.status_code == 200 and removed.json()["items"] == []
    assert client.post(f"/api/group/{code}/items/remove",
                       json={"guest_token": ravi["guest_token"], "dish_id": "D0002"}).status_code == 404
    assert len(client.post(f"/api/group/{code}/me",
                           json={"guest_token": asha["guest_token"]}).json()["items"]) == 1
    assert {i["added_by"] for i in cart(client, host)["items"]} == {""}
    assert client.post(f"/api/group/{code}/submit",
                       json={"guest_token": ravi["guest_token"]}).status_code == 409

    assert client.post(f"/api/group/{code}/items",
                       json={"friend": "Ravi", "guest_token": ravi["guest_token"],
                             "dish_id": "D0002"}).status_code == 200
    submitted = client.post(f"/api/group/{code}/submit",
                            json={"guest_token": ravi["guest_token"]})
    assert submitted.status_code == 200 and submitted.json()["submitted"] is True
    assert client.post(f"/api/group/{code}/submit",
                       json={"guest_token": ravi["guest_token"]}).status_code == 200
    ravi_lines = [i for i in cart(client, host)["items"] if i["added_by"] == "Ravi"]
    assert len(ravi_lines) == 1 and ravi_lines[0]["quantity"] == 1
    assert client.post(f"/api/group/{code}/items/remove",
                       json={"guest_token": ravi["guest_token"], "dish_id": "D0002"}).status_code == 409
    assert client.post(f"/api/group/{code}/items",
                       json={"friend": "Ravi", "guest_token": ravi["guest_token"],
                             "dish_id": "D0002"}).status_code == 409

    asha_removed = client.post(f"/api/group/{code}/items/remove",
                               json={"guest_token": asha["guest_token"], "dish_id": "D0002"})
    assert asha_removed.status_code == 200 and asha_removed.json()["items"] == []


@pytest.mark.parametrize("message", ["don't get anything spicy, I want idli", "a mild dosa please", "not spicy, some rice"])
def test_negated_spice_is_respected(client, make_user, say, message):
    user = make_user(diet="veg", city="Chennai", budget=1000)
    _, events = say(user, message)
    searches = [e["args"] for e in events if e["type"] == "tool_call" and e["name"] == "search_restaurants"]
    assert searches and all("min_spice" not in a for a in searches) and searches[0]["max_spice"] == 2


def test_yes_to_a_question_does_not_buy_an_older_cart(client, make_user, say):
    user = make_user(city="Mumbai", budget=900)
    say(user, "masala dosa")
    text, _ = say(user, "I want biryani")
    assert "Reply with a number" in text
    say(user, "yes")
    assert not orders(client, user)


def test_two_dishes_in_one_message(client, make_user, say):
    user = make_user(diet="veg", budget=2000)
    say(user, "2 masala dosa and 1 idli sambar")
    assert sorted(i["quantity"] for i in cart(client, user)["items"]) == [1, 2]


def test_unwanted_dish_is_not_searched(client, make_user, say):
    user = make_user(city="Mumbai", budget=900)
    text, _ = say(user, "I don't want biryani, get me a dosa")
    options = [line for line in text.splitlines() if line[:2] in ("1.", "2.", "3.")]
    assert options and all("Dosa (" in line or "Dosa from" in line for line in options)
