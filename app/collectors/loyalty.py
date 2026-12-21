"""Shared, conservative recognition of Czech retailer loyalty-price wording."""
from __future__ import annotations

import re
import unicodedata

PROGRAMS = {
    "Albert": "Můj Albert",
    "Kaufland": "Kaufland Card",
    "PENNY": "PENNY karta",
    "BILLA": "BILLA klub",
}
SPECIFIC_MARKERS = {
    "Albert": ("muj albert", "albert aplikaci", "aplikaci albert", "v aplikaci muj albert"),
    "Kaufland": ("kaufland card", "kartou kaufland", "s kaufland card"),
    "PENNY": ("penny karta", "kartou penny", "penny aplikaci", "aplikaci penny"),
    "BILLA": ("billa klub", "klubova cena", "s billa klubem", "billa klubem"),
}
GENERIC_MARKERS = (
    "pouze s kartou", "jen s kartou", "s vernostni kartou",
    "s klubovou kartou", "cena s kartou", "klubova cena",
    "cena pro cleny klubu", "pro cleny klubu", "pouze s aplikaci",
    "jen s aplikaci", "cena v aplikaci", "pri pouziti aplikace",
    "s aplikaci", "v aplikaci",
)

def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()

def detect_loyalty_condition(store: str, text: str) -> dict:
    """Detect wording only; never guess which amount is the loyalty price."""
    if store not in PROGRAMS:
        return {"loyalty_required": False, "loyalty_program": None,
                "loyalty_confidence": "none", "loyalty_matched_phrase": None}
    normalized = f" {normalize(text)} "
    for marker in SPECIFIC_MARKERS[store]:
        phrase = normalize(marker)
        if phrase and f" {phrase} " in normalized:
            return {"loyalty_required": True, "loyalty_program": PROGRAMS[store],
                    "loyalty_confidence": "high", "loyalty_matched_phrase": marker}
    for marker in GENERIC_MARKERS:
        phrase = normalize(marker)
        if phrase and f" {phrase} " in normalized:
            return {"loyalty_required": True, "loyalty_program": PROGRAMS[store],
                    "loyalty_confidence": "medium", "loyalty_matched_phrase": marker}
    return {"loyalty_required": False, "loyalty_program": None,
            "loyalty_confidence": "none", "loyalty_matched_phrase": None}
