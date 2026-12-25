"""Safety rules in plain code. Nothing here depends on a model behaving well."""
from __future__ import annotations

import re
from typing import Iterable

DIETS = ("veg", "jain", "eggetarian", "nonveg")
KNOWN_ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")

ALLERGEN_SYNONYMS = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut", "moongphali": "peanut",
    "nut": "nuts", "nuts": "nuts",
    "tree nut": "tree_nut", "tree nuts": "tree_nut", "treenut": "tree_nut", "tree_nuts": "tree_nut",
    "cashew": "tree_nut", "cashews": "tree_nut", "kaju": "tree_nut", "almond": "tree_nut",
    "almonds": "tree_nut", "badam": "tree_nut", "walnut": "tree_nut", "walnuts": "tree_nut",
    "pistachio": "tree_nut", "pistachios": "tree_nut",
    "milk": "dairy", "lactose": "dairy", "doodh": "dairy", "paneer": "dairy", "cheese": "dairy",
    "butter": "dairy", "ghee": "dairy", "curd": "dairy",
    "wheat": "gluten", "maida": "gluten",
    "soya": "soy", "soybean": "soy",
    "eggs": "egg", "anda": "egg", "ande": "egg",
    "prawn": "shellfish", "prawns": "shellfish", "shrimp": "shellfish", "crab": "shellfish",
    "shell fish": "shellfish",
}

# Backstop for a dish whose allergen list is incomplete: the name alone blocks it.
_NAME_HINTS = {
    "egg": r"\begg\b", "shellfish": r"\b(prawn|shrimp|crab|lobster)", "peanut": r"\bpeanut",
    "dairy": r"\b(paneer|butter|cheese|curd|rasmalai)\b", "fish": r"\bfish\b",
}


def normalize_allergens(values: Iterable[str] | None) -> list[str]:
    result: set[str] = set()
    for raw in values or []:
        word = str(raw).strip().lower().replace("-", " ")[:40]
        if not word or word in {"none", "no"}:
            continue
        word = ALLERGEN_SYNONYMS.get(word, word)
        if word == "nuts":
            result.update({"peanut", "tree_nut"})
        else:
            result.add(word.replace(" ", "_"))
    return sorted(result)


_DIET_ALIASES = {
    "vegetarian": "veg", "veg": "veg", "jain": "jain", "eggetarian": "eggetarian",
    "egg": "eggetarian", "nonveg": "nonveg", "non-veg": "nonveg", "non veg": "nonveg",
    "non_veg": "nonveg", "non-vegetarian": "nonveg",
}
_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def normalize_diet(value: str) -> str:
    diet = _DIET_ALIASES.get(str(value).strip().lower())
    if diet is None:
        raise ValueError(f"unknown diet {value!r}; use one of {', '.join(DIETS)}")
    return diet


def strictest_diet(*diets: str | None) -> str:
    """A request can tighten the profile's diet but can never loosen it."""
    chosen = [normalize_diet(d) for d in diets if d]
    return max(chosen, key=_STRICTNESS.__getitem__) if chosen else "nonveg"


def allergen_conflicts(name: str, veg_type: str, listed: Iterable[str], avoid: Iterable[str]) -> list[str]:
    present = set(listed)
    if veg_type == "egg":
        present.add("egg")
    lowered = name.lower()
    present.update(a for a, pattern in _NAME_HINTS.items() if re.search(pattern, lowered))
    return sorted(present & set(avoid))


def diet_violation(veg_type: str, jain_friendly: bool, listed: Iterable[str], diet: str) -> str | None:
    if diet == "nonveg":
        return None
    if veg_type == "nonveg":
        return f"non-vegetarian dish, diet is {diet}"
    if diet == "eggetarian":
        return None
    if veg_type == "egg" or "egg" in set(listed):
        return f"contains egg, diet is {diet}"
    if diet == "jain" and not jain_friendly:
        return "not Jain friendly"
    return None


def dish_block_reason(dish, diet: str, avoid: Iterable[str]) -> str | None:
    hits = allergen_conflicts(dish.name, dish.veg_type, dish.allergens, avoid)
    if hits:
        return f"contains {', '.join(h.replace('_', ' ') for h in hits)}"
    return diet_violation(dish.veg_type, dish.jain_friendly, dish.allergens, diet)
