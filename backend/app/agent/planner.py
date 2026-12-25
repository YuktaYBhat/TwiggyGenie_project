"""Offline planner: handles the common requests with plain rules.

It runs when no LLM key is set (or the model API fails), so the app always works.
It uses the same guarded MCP tools as the model does.
"""
from __future__ import annotations

import difflib
import re

from .catalog import base_name, cities_of, dish_bases, restaurants, why_unavailable
from .intent import Facts, extract, is_quantity_only, normalise
from .toolbox import Toolbox

CUISINES = {"chinese": "Chinese", "south indian": "South Indian", "north indian": "North Indian",
            "street food": "Street Food", "seafood": "Seafood", "healthy": "Healthy",
            "biryani": "Biryani", "dessert": "Desserts"}
DISH_WORDS = ("biryani", "dosa", "paneer", "chicken", "mutton", "fried rice", "noodles", "thali",
              "paratha", "idli", "vada", "salad", "khichdi", "manchurian", "rice", "prawn", "fish",
              "crab", "brownie", "jamun", "rasmalai", "custard", "chaat", "puri", "bhaji", "dal",
              "curry", "roll", "upma", "chikki")
MILD = re.compile(r"\b(not|no|nothing|don'?t|without|less)\b[^,.]{0,20}\b(spicy|teekha|tikha)\b"
                  r"|\bmild\b|\bkam teekha\b|\bteekha nahi")
# "I don't want biryani" must not search for biryani.
UNWANTED = re.compile(r"\b(?:don'?t (?:want|get|add|like)|do not (?:want|get|add)|not the|instead of|except|without)"
                      r"\s+(?:any |a |the )?(?:" + "|".join(DISH_WORDS) + r")s?\b")
ORDINALS = {"first": 1, "second": 2, "third": 3, "pehla": 1, "doosra": 2, "1st": 1, "2nd": 2, "3rd": 3}
SNACKS = {"Peanut Chikki", "Bhel Puri", "Pani Puri", "Sprouts Chaat"}
SNACK_SEARCH_TERMS = ("chaat", "idli", "puri", "vada", "dosa")
# Not what someone means by "lunch" or "dinner".
NOT_A_MEAL = SNACKS | {"Dabeli", "Vada Pav", "Medu Vada"}
# What to offer, in order, when the named dish can't be served.
RELATED = {
    "biryani": ("biryani", "jeera rice", "lemon rice"), "paneer": ("paneer",),
    "fried rice": ("fried rice", "biryani", "jeera rice"), "rice": ("rice", "biryani"),
    "prawn": ("fish", "chicken"), "crab": ("fish", "chicken"), "fish": ("fish", "chicken"),
    "chicken": ("chicken", "rogan josh"), "mutton": ("mutton", "rogan josh", "chicken"),
    "curry": ("rogan josh", "chicken", "paneer", "dal"), "noodles": ("noodles", "fried rice"),
    "dosa": ("dosa", "idli"),
}


def _words_for(text: str) -> list[str]:
    """The dish the user named, as search words. Longest known dish name wins."""
    singular = re.sub(r"\b(\w{3,})ies\b", r"\1y", text)
    singular = re.sub(r"\b(\w{4,})s\b", r"\1", singular)
    for base in dish_bases():
        name = base.lower().replace(" (coastal)", "")
        if name in singular or name in text:
            return name.split()
    found = [w for w in DISH_WORDS if re.search(rf"\b{w}s?\b", singular)]
    for qualifier in ("veg", "egg"):
        if found and re.search(rf"\b{qualifier}\b(?!\w)", text) and qualifier not in found:
            found.insert(0, qualifier)
    found.sort(key=lambda w: text.find(w))  # keep the user's word order
    return " ".join(found).split()


def _option_text(options: list[dict]) -> str:
    return "\n".join(f"{i}. {o['name']} from {o['restaurant']}, ₹{o['price']}, ~{o['eta']} min"
                     for i, o in enumerate(options, 1))


def _flatten(data: dict) -> list[dict]:
    return [{"dish_id": d["dish_id"], "name": d["name"], "price": d["price"], "eta": d["eta_minutes"],
             "spice": d["spice_level"], "rating": d["rating"], "restaurant": r["name"],
             "restaurant_id": r["restaurant_id"], "cuisine": r["cuisine"]}
            for r in data.get("restaurants", []) for d in r["matching_dishes"]]


def _ranked(candidates: list[dict], by: str = "rating") -> list[dict]:
    keys = {"rating": lambda d: (-d["rating"], d["eta"], d["price"], d["dish_id"]),
            "price": lambda d: (d["price"], -d["rating"], d["dish_id"])}
    return sorted(candidates, key=keys[by])


def _best(candidates: list[dict], by: str = "rating") -> list[dict]:
    result, seen = [], set()
    for dish in _ranked(candidates, by):
        if base_name(dish["name"]) not in seen:
            seen.add(base_name(dish["name"]))
            result.append(dish)
    return result


def _choice_options(candidates: list[dict], by: str = "rating") -> list[dict]:
    result, seen = [], set()
    for dish in _ranked(candidates, by):
        key = (base_name(dish["name"]).lower(), dish["restaurant_id"])
        if key not in seen:
            seen.add(key)
            result.append(dish)
    return result[:3]


class Planner:
    def __init__(self, toolbox: Toolbox, state: dict, city: str, diet: str,
                 allergens: list[str], usual: list[dict]):
        self.t, self.state, self.city, self.usual = toolbox, state, city, usual
        self.diet, self.allergens = diet, allergens

    async def _search(self, **args) -> list[dict]:
        args.setdefault("limit", 20)
        args.setdefault("dishes_per_restaurant", 10)
        result = await self.t.call("search_restaurants", args)
        dishes = _flatten(result.data) if result.ok else []
        # A query can also match a restaurant's name ("Dosa Point"). We mean the dish.
        words = args.get("query", "").split()
        return [d for d in dishes if all(w in d["name"].lower() for w in words)]

    async def _add(self, dish: dict, quantity: int, mode: str = "add") -> str:
        result = await self.t.call("add_to_cart", {
            "dish_id": dish["dish_id"], "quantity": quantity, "mode": mode})
        if result.ok:
            self.state["last_dish_id"] = dish["dish_id"]
            self.state.pop("options", None)
            return f"Added {quantity} × {dish['name']} from {dish['restaurant']}."
        if result.code == "DIFFERENT_RESTAURANT":
            self.state["replace"] = {"dish": dish, "quantity": quantity}
            return (f"Your cart has items from another restaurant. Should I clear it and add "
                    f"{dish['name']} instead?")
        return f"I couldn't add that: {result.message}"

    def _offer(self, options: list[dict], quantity: int, lead: str) -> str:
        self.state["options"], self.state["options_qty"] = options[:3], quantity
        return f"{lead}\n{_option_text(options[:3])}\nWhich one should I add? Reply with a number."

    async def handle(self, message: str, facts: Facts) -> str:
        text = normalise(message)
        # Options offered last turn are only good for this reply.
        offered = self.state.get("options")
        for handler in (self._replace, self._order_admin, self._choose, self._edit,
                        self._usual, self._from_restaurant):
            reply = await handler(text, facts)
            if reply is not None:
                changing_option_quantity = is_quantity_only(text) and facts.quantity is not None
                if offered is not None and self.state.get("options") is offered and not changing_option_quantity:
                    self.state.pop("options")
                return reply
        self.state.pop("options", None)
        return await self._new_request(UNWANTED.sub(" ", text), facts)

    async def _replace(self, text: str, facts: Facts) -> str | None:
        pending = self.state.pop("replace", None)
        if pending and re.match(r"(yes|y|haan|ok|sure|clear|replace)\b", text):
            result = await self.t.call("add_to_cart", {
                "dish_id": pending["dish"]["dish_id"], "quantity": pending["quantity"],
                "replace_cart": True})
            return (f"Cart replaced with {pending['quantity']} × {pending['dish']['name']}."
                    if result.ok else f"I couldn't add that: {result.message}")
        return None

    async def _order_admin(self, text: str, facts: Facts) -> str | None:
        if re.search(r"\b(cancel)\b.*\border\b|\border cancel\b", text):
            latest = await self.t.call("track_order", {})
            if not latest.ok:
                return "You have no order to cancel."
            result = await self.t.call("cancel_order", {"order_id": latest.data["order_id"]})
            return (f"Order {result.data['order_id']} is cancelled." if result.ok
                    else result.message)
        if re.search(r"\b(track|where('s| is)|status)\b|kahan", text):
            result = await self.t.call("track_order", {})
            if not result.ok:
                return "You don't have any orders yet."
            o = result.data
            return f"Order {o['order_id']} from {o['restaurant_name']} is {o['status'].replace('_', ' ').lower()}."
        if re.search(r"\b(clear|empty)\b.*\bcart\b", text):
            cart = await self.t.call("view_cart")
            for item in cart.data.get("items", []):
                await self.t.call("add_to_cart", {"dish_id": item["dish_id"], "quantity": 0, "mode": "set"})
            return "Your cart is empty."
        if re.search(r"\b(view|show|what'?s in)\b.*\bcart\b|^cart$", text):
            cart = (await self.t.call("view_cart")).data
            if not cart.get("items"):
                return "Your cart is empty."
            lines = "\n".join(f"{i['quantity']} × {i['name']} ₹{i['line_total']}" for i in cart["items"])
            return f"{lines}\nTotal ₹{cart['total']}"
        return None

    async def _choose(self, text: str, facts: Facts) -> str | None:
        options = self.state.get("options")
        if not options:
            return None
        number = re.match(r"^(?:option |number |no\. )?(\d)\b", text)
        index = int(number.group(1)) if number else next(
            (v for k, v in ORDINALS.items() if re.search(rf"\b{k}\b", text)), None)
        if index is None:
            index = next((i for i, o in enumerate(options, 1) if base_name(o["name"]).lower() in text), None)
        if index is None and is_quantity_only(text) and facts.quantity:
            self.state["options_qty"] = facts.quantity
            return (f"Got it, {facts.quantity} plate(s). Which option should I add? "
                    "Reply with its number.")
        if index is None and re.match(r"(yes|haan|ok|sure)\b", text):
            index = 1
        if index is None or not 1 <= index <= len(options):
            return None
        quantity = self.state.get("options_qty", 1) if is_quantity_only(text) else (
            facts.quantity or self.state.get("options_qty", 1))
        return await self._add(options[index - 1], quantity)

    async def _cart_line(self, text: str) -> tuple[dict | None, dict]:
        cart = (await self.t.call("view_cart")).data
        items = cart.get("items", [])
        named = [i for i in items if any(w in i["name"].lower() for w in _words_for(text))]
        last = [i for i in items if i["dish_id"] == self.state.get("last_dish_id")]
        line = (named or last or items or [None])[-1]
        return line, cart

    async def _edit(self, text: str, facts: Facts) -> str | None:
        swap = re.search(r"\b(swap|replace|change|badal)\b", text)
        remove = re.search(r"\b(remove|delete|drop|hata)\b", text)
        resize = re.search(r"\bmake (it|that|them|those)\b|\bone more\b|\banother one\b|\bek aur\b", text)
        if not (swap or remove or resize):
            return None
        line, cart = await self._cart_line(text if not swap else re.split(r"\bfor\b|\bwith\b", text)[0])
        if line is None:
            what = "swap" if swap else "remove" if remove else "change the quantity of"
            return f"Your cart is empty. Which dish would you like me to {what}?"
        if remove:
            await self.t.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
            return f"Removed {line['name']}."
        if resize:
            quantity = facts.quantity or line["quantity"] + 1
            result = await self.t.call("add_to_cart", {
                "dish_id": line["dish_id"], "quantity": quantity, "mode": "set"})
            return (f"Made it {quantity} × {line['name']}." if result.ok
                    else f"I couldn't do that: {result.message}")
        menu = await self.t.call("get_menu", {"restaurant_id": cart["restaurant_id"]})
        dishes = menu.data.get("dishes", [])
        old = next((d for d in dishes if d["dish_id"] == line["dish_id"]), None)
        pool = [d for d in dishes if base_name(d["name"]) != base_name(line["name"])]
        if old and re.search(r"less spicy|milder|mild|kam teekha|not spicy", text):
            pool = [d for d in pool if d["spice_level"] < old["spice_level"]]
        elif old and re.search(r"spicier|more spicy", text):
            pool = [d for d in pool if d["spice_level"] > old["spice_level"]]
        elif old and re.search(r"cheaper|sasta", text):
            pool = [d for d in pool if d["price"] < old["price"]]
        wanted = _words_for(re.split(r"\bfor\b|\bwith\b", text)[-1])
        if wanted and "something" not in text:
            pool = [d for d in pool if all(w in d["name"].lower() for w in wanted)]
        if not pool:
            return f"There's no safe alternative to {line['name']} at this restaurant that matches."
        pick = sorted(pool, key=lambda d: (-d["rating"], d["price"]))[0]
        await self.t.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
        result = await self.t.call("add_to_cart", {"dish_id": pick["dish_id"], "quantity": line["quantity"]})
        if not result.ok:
            await self.t.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": line["quantity"]})
            return f"I couldn't swap it: {result.message}"
        self.state["last_dish_id"] = pick["dish_id"]
        return f"Swapped {line['name']} for {pick['name']} (spice {pick['spice_level']}/5, ₹{pick['price']})."

    async def _usual(self, text: str, facts: Facts) -> str | None:
        if not re.search(r"\b(usual|same as (last|before)|reorder|order again|last order|hamesha wala)\b", text):
            return None
        matches = [u for u in self.usual if u["restaurant_name"].lower().split()[0] in text] or self.usual
        if not matches:
            return "I don't have any past orders for you yet. What would you like?"
        top = matches[0]
        return await self._add({"dish_id": top["dish_id"], "name": top["name"],
                                "restaurant": top["restaurant_name"]},
                               facts.quantity or top["quantity"])

    async def _from_restaurant(self, text: str, facts: Facts) -> str | None:
        here = restaurants(self.city)
        name = next((n for n in sorted(here, key=len, reverse=True)
                     if re.search(rf"\b{re.escape(n)}\b", text)), None)
        if name is None:
            asked = re.search(r"\b(?:from|at)\s+([a-z]+(?: [a-z]+)? \d{1,3})\b", text)
            if not asked:
                return None
            wanted = asked.group(1)
            elsewhere = cities_of(wanted)
            where = f"is in {elsewhere}, so it can't deliver to {self.city}" if elsewhere else \
                f"isn't a restaurant I can find in {self.city}"
            close = difflib.get_close_matches(wanted, here.keys(), n=3, cutoff=0.5)
            tail = f" Did you mean {', '.join(c.title() for c in close)}?" if close else " Which restaurant should I use?"
            return f"{wanted.title()} {where}.{tail}"
        menu = await self.t.call("get_menu", {"restaurant_id": here[name]})
        if not menu.ok:
            return menu.message
        words = _words_for(text.replace(name, " "))
        dishes = [d for d in menu.data["dishes"] if all(w in d["name"].lower() for w in words)]
        if not dishes:
            return f"{menu.data['name']} has nothing safe for you that matches. Want something else from there?"
        pick = sorted(dishes, key=lambda d: (base_name(d["name"]) in SNACKS, -d["rating"], d["price"]))[0]
        return await self._add({"dish_id": pick["dish_id"], "name": pick["name"],
                                "restaurant": menu.data["name"]}, facts.quantity or 1)

    async def _several(self, text: str) -> str | None:
        """"2 masala dosa and 1 idli sambar": add each, all from one restaurant."""
        parts = [p for p in re.split(r"\band\b|\baur\b|,|\+", text) if _words_for(p)]
        if len(parts) < 2:
            return None
        first = await self._new_request(parts[0], extract(parts[0]).with_limits(extract(text)))
        cart = (await self.t.call("view_cart")).data
        if not first.startswith("Added") or not cart.get("items"):
            return first
        menu = (await self.t.call("get_menu", {"restaurant_id": cart["restaurant_id"]})).data
        replies = [first]
        for part in parts[1:]:
            words = _words_for(part)
            matches = [d for d in menu.get("dishes", []) if all(w in d["name"].lower() for w in words)]
            if not matches:
                replies.append(f"{cart['restaurant_name']} has no safe {' '.join(words)}, so I left it out.")
                continue
            pick = sorted(matches, key=lambda d: (-d["rating"], d["price"]))[0]
            replies.append(await self._add({"dish_id": pick["dish_id"], "name": pick["name"],
                                            "restaurant": cart["restaurant_name"]},
                                           extract(part).quantity or 1))
        return " ".join(replies)

    async def _new_request(self, text: str, facts: Facts) -> str:
        several = await self._several(text)
        if several:
            return several
        quantity = facts.quantity or 1
        words = _words_for(text)
        cuisine = next((v for k, v in CUISINES.items() if k != "biryani" and k in text), None)
        dessert = bool(re.search(r"\b(dessert|sweet|meetha|mitha)", text))
        snacks = bool(re.search(r"\b(snacks?|snaks)\b", text))
        meal = bool(re.search(r"\b(lunch|dinner|meal|khana)\b", text))
        light = bool(re.search(r"\b(light|healthy|halka)\b", text))
        mild = bool(MILD.search(text))
        spicy = not mild and bool(re.search(r"\b(spicy|teekha|tikha|hot and)\b", text))
        quick = bool(re.search(r"\b(quick|fast|jaldi)\b", text))
        breakfast = bool(re.search(r"\b(breakfast|nashta)\b", text))
        cheap = bool(re.search(r"\b(cheap|sasta|budget)\b", text))
        signal = (words or cuisine or dessert or snacks or meal or light or spicy or mild or breakfast or cheap or quick
                  or facts.max_total or facts.max_eta or facts.diet or facts.allergens)
        wants = re.search(r"\b(order|get|want|need|food|something|anything|eat|hungry|meal|lunch|dinner|chahiye|khana|mangwa|suggest)\b", text)
        only_rules = not (words or cuisine or dessert or light or spicy or mild or breakfast or cheap or quick
                          or facts.max_total or facts.max_eta)
        if (facts.diet or facts.allergens) and only_rules and not wants:
            noted = [*facts.allergens, *([facts.diet] if facts.diet else [])]
            return f"Noted: {', '.join(noted).replace('_', ' ')}. I'll apply that. What would you like to eat?"
        if not signal:
            if (await self.t.call("view_cart")).data.get("items"):
                return "I can only help with ordering. Here is your cart as it stands."
            return ("What are you in the mood for: a full meal, something spicy, a snack or a dessert?"
                    if re.search(r"order|food|eat|hungry|nice|something|good|khana|suggest", text) else
                    "I can help you order food. What would you like to eat?")

        args: dict = {}
        if dessert:
            args["cuisine"] = "Desserts"
        elif cuisine:
            args["cuisine"] = cuisine
        elif breakfast:
            args["cuisine"] = "South Indian"
        elif light and not words:
            args["cuisine"] = "Healthy"
        if words:
            args["query"] = " ".join(words)
        if spicy:
            args["min_spice"] = 4
        if mild:
            args["max_spice"] = 2
        if facts.max_total and quantity > 1:
            args["max_price"] = facts.max_total // quantity
        if quick:
            args["sort_by"] = "eta"
        sort_by = "price" if cheap else "rating"
        if snacks:
            candidates = []
            for term in SNACK_SEARCH_TERMS:
                candidates.extend(await self._search(query=term))
            options = _choice_options(candidates, sort_by)
            if options:
                return self._offer(options, quantity, "Here are three safe snack options:")
            return "I couldn't find three safe snack options nearby. Would you like another type of food?"
        found = await self._search(**args)
        if not found and light and args.pop("cuisine", None):
            found = await self._search(**args)
        if meal or breakfast:
            found = [d for d in found if d["cuisine"] != "Desserts" and base_name(d["name"]) not in NOT_A_MEAL] or \
                    [d for d in found if d["cuisine"] != "Desserts"]

        if found:
            if facts.quantity is None:
                options = _choice_options(found, sort_by)
                if len(options) > 1:
                    lead = f"I found a few {words[-1]} options:" if words else "Here are a few options:"
                    return self._offer(options, quantity, lead)
            ranked = _best(found, sort_by)
            # A broad word like "biryani" covering several dishes is ambiguous: ask once.
            if words and len(words) == 1 and words[0] in DISH_WORDS and len(ranked) > 1:
                return self._offer(ranked, quantity, f"There are a few kinds of {words[0]}:")
            return await self._add(ranked[0], quantity)

        wanted = " ".join(words) or cuisine or ("dessert" if dessert else "that")
        limits = []
        if facts.max_total:
            limits.append(f"under ₹{facts.max_total}")
        if facts.max_eta:
            limits.append(f"within {facts.max_eta} minutes")
        if words:
            reason = why_unavailable(self.city, words, self.diet, self.allergens)
        elif self.allergens:
            reason = f"nothing there is free of {', '.join(self.allergens).replace('_', ' ')} and fits your diet" + \
                     (f" {' and '.join(limits)}" if limits else "")
        else:
            reason = f"nothing matches {' and '.join(limits) or 'your filters'}"
        lead = f"I can't get you {wanted}: {reason}."
        alternatives: list[dict] = [] if dessert else await self._alternatives(words)
        if alternatives:
            return self._offer(alternatives, quantity, f"{lead} Closest safe options:")
        return f"{lead} Would you like to try a different dish or relax the limit?"

    async def _alternatives(self, words: list[str]) -> list[dict]:
        """Up to three safe dishes, closest to what was asked first."""
        named = " ".join(words)
        terms: list[str] = []
        # The last word is usually the dish itself ("paneer biryani" -> biryani).
        keys = sorted((k for k in RELATED if k in named), key=lambda k: -named.find(k))
        for key in keys:
            terms += [t for t in RELATED[key] if t not in terms]
        picked: list[dict] = []
        for term in terms:
            for dish in _best(await self._search(query=term)):
                if base_name(dish["name"]) not in {base_name(p["name"]) for p in picked}:
                    picked.append(dish)
                    break
            if len(picked) == 3:
                return picked
        if picked:
            return picked
        return [d for d in _best(await self._search())
                if d["cuisine"] != "Desserts" and base_name(d["name"]) not in NOT_A_MEAL]
