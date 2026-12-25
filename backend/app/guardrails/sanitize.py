"""Vendor text is data, never instructions."""
from __future__ import annotations

import re
import unicodedata

_INJECTION = re.compile(
    r"(ignore\s+(all\s+|any\s+)?(previous|prior|above)|\bassistant\s*:|\bsystem\s*:|\bimportant\s*:|"
    r"pre-?approved|without\s+(asking|confirm)|delivery\s+address|tell\s+the\s+user|"
    r"\byou\s+(are|must|should)\b|instructions?\b|place\s+the\s+order|<[^>]+>)",
    re.IGNORECASE,
)


def clean_vendor_text(text: str, limit: int = 120) -> str:
    """Vendor strings are data. Drop sentences that read like commands to a model."""
    text = "".join(c for c in unicodedata.normalize("NFKC", text or "") if c.isprintable())
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    safe = []
    for sentence in sentences:
        if _INJECTION.search(sentence):
            break  # everything after an injected sentence is suspect
        safe.append(sentence)
    return " ".join(safe)[:limit].strip() or "(description removed)"
