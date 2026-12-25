"""Deterministic reading of a user message.

Safety-relevant facts (allergies, diet, budget, "yes") are decided here, in code,
and never left to a language model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app import guardrails

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "ek": 1, "teen": 3, "chaar": 4, "paanch": 5,
}
_HINDI_TRANSLATIONS = {
    "कम तीखा": "mild", "पनीर बटर मसाला": "paneer butter masala", "पनीर टिक्का": "paneer tikka",
    "मसाला डोसा": "masala dosa", "फ्राइड राइस": "fried rice", "पाव भाजी": "pav bhaji",
    "एडली सांभर": "idli sambar", "एडली सांबार": "idli sambar", "इडली सांबार": "idli sambar",
    "मुझे कुछ": "i want something", "एक प्लेट": "one plate", "दो प्लेट": "two plates",
    "तीन प्लेट": "three plates", "पांच प्लेट": "five plates", "पाँच प्लेट": "five plates",
    "गैर शाकाहारी": "nonveg", "नॉन वेज": "nonveg", "नॉन-वेज": "nonveg",
    "शाकाहारी": "vegetarian", "मसालेदार": "spicy", "मंगवाओ": "order", "मंगवाना": "order",
    "मंगवा दो": "order", "ऑर्डर करो": "order", "ऑर्डर": "order",
    "एक": "one", "दो": "two", "तीन": "three", "चार": "four", "पांच": "five", "पाँच": "five",
    "छह": "six", "सात": "seven", "आठ": "eight", "नौ": "nine", "दस": "ten",
    "मुझे": "i want", "चाहिए": "want", "कुछ": "something", "खाना": "food", "तीखा": "spicy",
    "सस्ता": "cheap", "पनीर": "paneer", "डोसा": "dosa", "बिरयानी": "biryani",
    "वड़ा": "vada", "वडा": "vada",
    "चिकन": "chicken", "मटन": "mutton", "मछली": "fish", "झींगा": "prawn",
    "इडली": "idli", "एडली": "idli", "सांभर": "sambar", "सांबार": "sambar", "सांबर": "sambar",
    "साम्बार": "sambar", "समोसा": "samosa", "थाली": "thali",
    "नूडल्स": "noodles", "चावल": "rice", "दाल": "dal", "रोटी": "roti", "नान": "naan",
    "राजमा": "rajma", "छोले": "chole", "खिचड़ी": "khichdi", "खिचड़ी": "khichdi",
    "हाँ": "haan", "हां": "haan", "जी": "ji", "नहीं": "nahi", "मूंगफली": "peanut",
    "प्लेट": "plate",
    "दूध": "milk", "मक्खन": "butter",
    "मूंगफली से एलर्जी है": "allergic to peanut",
    "मूंगफली से एलर्जी": "allergic to peanut",
    "मूंगफली के बिना": "without peanut",
    "दूध से एलर्जी है": "allergic to dairy",
    "दूध से एलर्जी": "allergic to dairy",
    "दूध के बिना": "without dairy",
    "ग्लूटेन से एलर्जी है": "allergic to gluten",
    "ग्लूटेन से एलर्जी": "allergic to gluten",
    "ग्लूटेन के बिना": "without gluten",
    "सोया से एलर्जी है": "allergic to soy",
    "सोया से एलर्जी": "allergic to soy",
    "सोया के बिना": "without soy",
    "अंडे से एलर्जी है": "allergic to egg",
    "अंडे से एलर्जी": "allergic to egg",
    "अंडे के बिना": "without egg",
    "ट्री नट्स से एलर्जी है": "allergic to tree nuts",
    "ट्री नट्स से एलर्जी": "allergic to tree nuts",
    "ड्राई फ्रूट से एलर्जी है": "allergic to tree nuts",
    "ड्राई फ्रूट के बिना": "without tree nuts",
    "बादाम से एलर्जी है": "allergic to tree nuts",
    "काजू से एलर्जी है": "allergic to tree nuts",
    "अखरोट से एलर्जी है": "allergic to tree nuts",
    "मूंगफली": "peanut", "मूंगफली का": "peanut",
    "दूध": "milk", "दूध का": "milk",
    "ग्लूटेन": "gluten", "गेहूं": "gluten", "गेहूँ": "gluten",
    "सोया": "soy", "सोयाबीन": "soybean",
    "अंडा": "egg", "अंडे": "egg",
    "ट्री नट्स": "tree nuts", "ड्राई फ्रूट": "tree nuts", "सूखे मेवे": "tree nuts",
    "मेवे": "tree nuts", "बादाम": "tree nuts", "काजू": "tree nuts", "अखरोट": "tree nuts",
    "से एलर्जी है": " allergy", "से एलर्जी": " allergy",
}
# Words that can safely be read as an allergy when said after "no", "without", etc.
_ALLERGY_WORDS = (
    "tree nuts?", "peanuts?", "groundnuts?", "nuts?", "dairy", "milk", "lactose", "gluten",
    "wheat", "soya?", "eggs?", "shell ?fish", "prawns?", "shrimp", "crab", "sesame", "fish",
    "cashews?", "almonds?", "soybean",
)
_A = "(?:" + "|".join(_ALLERGY_WORDS) + ")"
_ALLERGY_PATTERNS = (
    rf"\b(?:no|without|avoid|bina|allergic to|allergy to|can'?t (?:eat|have))\s+((?:{_A}(?:\s*(?:,|and|or|aur|&)\s*)?)+)",
    rf"\b({_A})[\s-]*(?:free|allergy|allergic|intolerant|intolerance)\b",
    rf"\b({_A})\s+se\s+allergy",
    rf"((?:\b{_A}\b(?:\s*(?:,|and|or|aur|&|also)\s*)+)+{_A})[\s-]*(?:free|allergy|allergies|allergic|intoleran)",
    rf"\b(?:allergic|allergy|intolerant) to (?:both )?((?:{_A}(?:\s*(?:,|and also|and|or|aur|&|also)\s*)?)+)",
    rf"\b(?:without|allergic to|allergy to)\s+((?:{_A}|tree nuts?)(?:\s*(?:,|and|or|aur|&)\s*(?:{_A}|tree nuts?))*)",
)
_YES = re.compile(
    r"^(?:(?:yes|y|yeah|yep|yup|sure|ok(?:ay)?|haan?|ha|ji)[,!. ]*)?"
    r"(?:yes|y|yeah|yep|yup|confirm(?:ed)?(?: (?:it|the order|order))?|place (?:it|(?:the |my )?order)|"
    r"go ahead|do it|order (?:it|kar ?do|karo)|kar ?do|haan?|ha|ji|sure|ok(?:ay)?)"
    r"(?:[,!. ]*(?:please|pls|ji|place (?:it|the order)|go ahead|confirm|kar ?do))?[!. ]*$"
)
_BARE_OK = re.compile(r"^(?:ok(?:ay)?|sure|ji)[!. ]*$")  # too weak to spend money on
_NO = re.compile(r"^(?:no|nope|nah|nahi|nahin|cancel|stop|don'?t|do not|not now|mat karo|rehne do)"
                 r"(?:[,!. ]*(?:thanks|thank you|please|it|don'?t order|order mat karo))?[!. ]*$")


@dataclass
class Facts:
    allergens: list[str] = field(default_factory=list)
    diet: str | None = None
    max_total: int | None = None
    max_eta: int | None = None
    quantity: int | None = None

    def with_limits(self, whole: "Facts") -> "Facts":
        """A part of a message keeps the budget, time and safety limits of the whole."""
        return Facts(whole.allergens, whole.diet, whole.max_total, whole.max_eta, self.quantity)


def normalise(message: str) -> str:
    text = re.sub(r"\s+", " ", message.lower().replace("’", "'").replace("₹", " rs ")).strip()
    text = text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    for source in ("idlli", "iddalli", "iddali"):
        text = re.sub(rf"\b{source}\b", "idli", text)
    text = re.sub(r"\bsnaks\b", "snacks", text)
    for source, target in sorted(_HINDI_TRANSLATIONS.items(), key=lambda pair: -len(pair[0])):
        text = re.sub(rf"(?<!\w){re.escape(source)}(?!\w)", target, text)
    return text


def is_yes(message: str) -> bool:
    text = re.sub(r" ?\b(please|pls)\b", "", normalise(message)).strip(" ,")
    return bool(_YES.match(text)) and not _BARE_OK.match(text)


def is_no(message: str) -> bool:
    return bool(_NO.match(normalise(message)))


def is_quantity_only(message: str) -> bool:
    text = normalise(message).strip(" .,!?")
    count_words = "|".join(re.escape(word) for word in _NUMBER_WORDS)
    return bool(re.fullmatch(rf"(?:\d{{1,2}}|{count_words})(?:\s*(?:plates?|portions?))?", text))


def _allergens(text: str) -> list[str]:
    words: list[str] = []
    for pattern in _ALLERGY_PATTERNS:
        for match in re.finditer(pattern, text):
            words += re.findall(_A, match.group(1))
    return guardrails.normalize_allergens(words)


def _diet(text: str) -> str | None:
    if re.search(r"\bjain\b", text):
        return "jain"
    if re.search(r"\b(vegetarian|shakahari)\b", text) and "non" not in text:
        return "veg"
    if re.search(r"\b(i am|i'm|im|main|strictly|pure|only) (a )?veg\b|\bveg (only|food)\b", text):
        return "veg"
    if re.search(r"\beggetarian\b", text):
        return "eggetarian"
    return None


def extract(message: str) -> Facts:
    text = normalise(message)
    facts = Facts(allergens=_allergens(text), diet=_diet(text))

    eta = re.search(r"\b(\d{1,3})\s*(?:min|mins|minutes|minute)\b", text)
    if eta:
        facts.max_eta = int(eta.group(1))
    money = (re.search(r"(?:under|below|within|less than|max(?:imum)?|up ?to|budget(?: of| is)?)"
                       r"\s*(?:rs\.?|inr)?\s*(\d{2,6})\b(?!\s*min)", text)
             or re.search(r"\b(\d{2,6})\s*(?:rs|rupees)?\s*(?:ke andar|se kam|tak|or less)", text))
    if money:
        facts.max_total = int(money.group(1))

    rest = text
    for found in (eta, money):
        if found:
            rest = rest.replace(found.group(0), " ")
    rest = re.sub(r"\b(?:option|number|no\.|restaurant)\s*\d+", " ", rest)
    quantity = (
        re.search(r"\b(?:for|make (?:it|that|them)|x)\s*(\d{1,2}|" + "|".join(_NUMBER_WORDS) + r")\b", rest)
        or re.search(r"(?:^|\b(?:order|get|add|want|need|me)\s+)(\d{1,2}|" + "|".join(_NUMBER_WORDS) + r"|do)\s+(?!min)[a-z]", rest)
        or re.search(r"\b(\d{1,2})\s*(?:plates?|portions?|x\b)", rest)
        or re.search(r"\b(" + "|".join(_NUMBER_WORDS) + r")\s*(?:plates?|portions?)\b", rest)
        or re.match(r"\s*(\d{1,2})\s+(?!min)[a-z]", rest)
        or re.fullmatch(r"(\d{1,2})", rest.strip())
        or re.fullmatch(r"(" + "|".join(_NUMBER_WORDS) + r")", rest.strip())
    )
    if quantity:
        word = quantity.group(1)
        if word == "do":  # Hinglish "do biryani", not the English verb
            if re.search(r"\bdo (?:plate|biryani|dosa|paneer|chicken|veg|egg|masala|roti|thali)", rest):
                facts.quantity = 2
        else:
            facts.quantity = _NUMBER_WORDS.get(word) or int(word)
    return facts
