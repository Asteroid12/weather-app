"""Gemini prompt, answer checking, and the rule-based fallback. Pure functions, no network."""
from __future__ import annotations

import json
import re

ADVICE_KEYS = ("road", "dressing", "accessories")
MAX_ADVICE_CHARS = 240
MIN_ADVICE_CHARS = 3

SYSTEM_PROMPT = (
    "You write short, practical weather advice. You are given forecast facts for one or two "
    "periods of a day and a clothing category. For each period return three items: road "
    "(driving and walking conditions), dressing (clothing for that category), and accessories "
    "(things to carry). Each item is one or two plain sentences. Use only the facts given. "
    "Do not write any numbers or digits, do not restate measurements, and do not mention values "
    "marked not available. Reply with JSON only."
)

CATEGORY_WORDS = {
    "womenswear": "womenswear",
    "menswear": "menswear",
    "neutral": "gender-neutral clothing",
}


PROMPT_LABELS = {"uv": "UV"}  # same label whether the value is present or missing


class AnswerError(ValueError):
    """Gemini's reply could not be used. The caller counts it and falls back."""


# ---- prompt ---------------------------------------------------------------------------
def _describe(name: str, fact: dict) -> str:
    """One line per fact, built only from numbers and labels our code produced."""
    if fact.get("status") != "ok":
        return f"{PROMPT_LABELS.get(name, name)}: not available"
    if name == "temperature":
        line = f"temperature: {fact['low']} to {fact['high']} F"
        if fact.get("feels_like_low") is not None:
            line += f", feels like as low as {fact['feels_like_low']} F"
        return line
    if name == "wind":
        line = f"wind: up to {fact['sustained_max']} mph"
        if fact.get("gust_max") is not None:
            line += f", gusts to {fact['gust_max']} mph"
        return line
    if name == "visibility":
        return f"visibility: {fact['level']}"
    if name == "uv":
        return f"UV: {fact['level']}" + (" (night, no sun)" if fact.get("note") == "No sun at night" else "")
    if name == "humidity":
        return f"humidity: about {fact['average']} percent"
    if name in ("rain", "snow"):
        return f"{name}: {fact['category']}"
    raise KeyError(name)


def usable_periods(facts: dict) -> list[str]:
    """Periods that have facts (a passed period gets no advice)."""
    return [p for p, data in facts["periods"].items() if data.get("status") == "ok"]


def build_prompt(facts: dict, category: str) -> str:
    """The user part of the prompt. No email, ZIP, city or user free text ever goes in."""
    if category not in CATEGORY_WORDS:
        raise ValueError("unknown clothing category")
    lines = [f"Clothing category: {CATEGORY_WORDS[category]}"]
    for period in usable_periods(facts):
        lines.append(f"{period.capitalize()}:")
        for name, fact in facts["periods"][period]["items"].items():
            lines.append("- " + _describe(name, fact))
    keys = ", ".join(f'"{p}"' for p in usable_periods(facts))
    lines.append(f"Return a JSON object with keys {keys}; each value is an object with string "
                 f'keys "road", "dressing" and "accessories".')
    return "\n".join(lines)


def gemini_request_body(prompt: str, max_tokens: int = 400) -> dict:
    """Body for the generateContent call, asking for JSON."""
    return {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }


# ---- answer checking --------------------------------------------------------------------
def extract_text(response: dict) -> str:
    """The text of the first candidate, or AnswerError."""
    try:
        parts = response["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError, TypeError):
        raise AnswerError("no candidate text")
    if not text:
        raise AnswerError("empty answer")
    return text


_BAD_TEXT = re.compile(r"[0-9<>{}`\x00-\x08\x0b-\x1f]|https?:|www\.", re.IGNORECASE)


def check_answer(text: str, periods: list[str]) -> dict:
    """Validate Gemini's JSON: exactly the expected periods and keys, short plain strings,
    and no digits (numbers must come from the data, never from the model)."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        raise AnswerError("not JSON")
    if not isinstance(data, dict) or set(data) != set(periods):
        raise AnswerError("wrong periods")
    clean = {}
    for period in periods:
        item = data[period]
        if not isinstance(item, dict) or set(item) != set(ADVICE_KEYS):
            raise AnswerError(f"{period}: wrong keys")
        clean[period] = {}
        for key in ADVICE_KEYS:
            value = item[key]
            if not isinstance(value, str):
                raise AnswerError(f"{period}.{key}: not a string")
            value = " ".join(value.split())
            if not MIN_ADVICE_CHARS <= len(value) <= MAX_ADVICE_CHARS:
                raise AnswerError(f"{period}.{key}: bad length")
            if _BAD_TEXT.search(value):
                raise AnswerError(f"{period}.{key}: digits, markup or links")
            clean[period][key] = value
    return clean


# ---- rule-based fallback ----------------------------------------------------------------
def _ok(items: dict, name: str) -> dict | None:
    fact = items.get(name) or {}
    return fact if fact.get("status") == "ok" else None


def _wet(items, name):
    fact = _ok(items, name)
    return fact["category"] if fact else None


def fallback_road(items: dict) -> str:
    temp, wind, vis = _ok(items, "temperature"), _ok(items, "wind"), _ok(items, "visibility")
    rain, snow = _wet(items, "rain"), _wet(items, "snow")
    notes = []
    if snow == "Heavy":
        notes.append("Expect snow-covered, slippery roads; drive slowly and allow extra time.")
    elif snow == "Mild":
        notes.append("Some snow may make roads and sidewalks slick.")
    if rain == "Heavy":
        notes.append("Heavy rain can cause standing water and poor traction.")
    elif rain == "Mild":
        notes.append("Roads may be wet, so leave extra stopping distance.")
    if temp and temp["low"] <= 32 and (rain in ("Mild", "Heavy") or snow in ("Mild", "Heavy")):
        notes.append("Watch for ice, especially on bridges.")
    if vis and vis["level"] in ("poor", "reduced"):
        notes.append("Visibility will be reduced; use headlights.")
    if wind and (wind["sustained_max"] >= 25 or (wind.get("gust_max") or 0) >= 40):
        notes.append("Strong gusts may push vehicles, especially on open roads.")
    if not notes:
        notes.append("No weather hazards for roads in this forecast.")
    if not all((temp, wind, vis, rain, snow)):
        notes.append("Some forecast values are not available, so this advice is limited.")
    return " ".join(notes)


_LAYERS = {
    "womenswear": ("a heavy coat, warm trousers or lined leggings", "a warm jacket with trousers or leggings",
                   "a light jacket or sweater", "a t-shirt or blouse with light trousers or a skirt",
                   "light, breathable clothing such as a sundress or shorts"),
    "menswear": ("a heavy coat and warm trousers", "a warm jacket and long trousers",
                 "a light jacket or sweater", "a t-shirt with light trousers or shorts",
                 "light, breathable clothing such as a t-shirt and shorts"),
    "neutral": ("a heavy coat and warm layers", "a warm jacket and long pants",
                "a light jacket or sweater", "a t-shirt with light pants or shorts",
                "light, breathable clothing"),
}


def fallback_dressing(items: dict, category: str) -> str:
    temp = _ok(items, "temperature")
    if not temp:
        return "Dress in layers you can adjust, since the temperature forecast is not available."
    feel = temp["feels_like_low"] if temp.get("feels_like_low") is not None else temp["low"]
    cold, cool, mild, warm, hot = _LAYERS[category]
    if feel <= 32:
        text = f"Wear {cold}, with a hat and gloves."
    elif feel <= 50:
        text = f"Wear {cool}."
    elif feel <= 68:
        text = f"Wear {mild}."
    elif feel <= 80:
        text = f"Wear {warm}."
    else:
        text = f"Wear {hot}."
    if _wet(items, "rain") in ("Mild", "Heavy") or _wet(items, "snow") in ("Mild", "Heavy"):
        text += " Add a waterproof outer layer."
    return text


def fallback_accessories(items: dict, period: str) -> str:
    temp, uv = _ok(items, "temperature"), _ok(items, "uv")
    rain, snow = _wet(items, "rain"), _wet(items, "snow")
    things = []
    if rain in ("Mild", "Heavy"):
        things.append("an umbrella")
    if snow in ("Mild", "Heavy"):
        things.append("waterproof boots")
    if temp and temp["low"] <= 40:
        things.append("gloves and a scarf")
    if uv and period == "morning" and uv["level"] != "low":
        things.append("sunglasses and sunscreen")
    if not things:
        return "No special accessories needed."
    if len(things) == 1:
        return f"Carry {things[0]}."
    return "Carry " + ", ".join(things[:-1]) + f" and {things[-1]}."


def fallback_advice(facts: dict, category: str) -> dict:
    """Advice written by our own code, used when Gemini cannot be. Labeled by the caller."""
    advice = {}
    for period in usable_periods(facts):
        items = facts["periods"][period]["items"]
        advice[period] = {
            "road": fallback_road(items),
            "dressing": fallback_dressing(items, category),
            "accessories": fallback_accessories(items, period),
        }
    return advice
