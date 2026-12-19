"""Sanity checks for amounts, run on every recipe (fallback AND Bedrock).

They don't fix anything. They mark suspicious amounts as low confidence and
add a question for the cook, because a wrong guess is worse than a question.
"""

import re

import measures
from recipe import add_question

MAX_GLASS_LIKE = 10        # more than 10 glasses/cups of anything is unlikely
MAX_ANY_QUANTITY = 20      # more than 20 of any measure is unlikely
MAX_WATER_RATIO = 5        # water more than ~5x the rice/flour is unlikely
MAX_HOME_GRAMS = 5000      # one ingredient over 5 kg is unlikely at home
MAX_HOME_ML = 5000         # one ingredient over 5 litres is unlikely at home

# Metric units we can read, turned into grams or millilitres.
METRIC_UNITS = {
    "g": ("g", 1), "gram": ("g", 1), "grams": ("g", 1),
    "kg": ("g", 1000), "kilo": ("g", 1000), "kilos": ("g", 1000),
    "ml": ("ml", 1),
    "l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000),
    "liter": ("ml", 1000), "liters": ("ml", 1000),
}

GLASS_LIKE_UNITS = ("glass", "tumbler", "cup", "padi")
WATER_WORDS = ("water",)
GRAIN_WORDS = ("rice", "flour", "semolina", "rava", "atta", "dal", "lentil")


def _flag(recipe, ingredient, question):
    """Mark one ingredient as doubtful and add the question for the cook."""
    ingredient["confidence"] = "low"
    if ingredient.get("check_with_cook") and question not in ingredient["check_with_cook"]:
        ingredient["check_with_cook"] += " " + question
    else:
        ingredient["check_with_cook"] = question
    add_question(recipe, question)


def _metric_ml(ingredient):
    """'300 ml' -> 300.0; '1.2 l' -> 1200.0; anything else -> None."""
    match = re.match(r"\s*([\d.]+)\s*(ml|l)\b", str(ingredient.get("metric_estimate") or ""), re.I)
    if not match:
        return None
    value = float(match.group(1))
    return value * 1000 if match.group(2).lower() == "l" else value


def _metric_amount(ingredient):
    """'250 g' -> (250.0, 'g'); '1.5 kg' -> (1500.0, 'g'); '6 litres' -> (6000.0, 'ml').
    Anything we can't read -> (None, None)."""
    match = re.search(r"(\d+(?:\.\d+)?)\s*([a-z]+)\b", str(ingredient.get("metric_estimate") or "").lower())
    if not match or match.group(2) not in METRIC_UNITS:
        return None, None
    kind, factor = METRIC_UNITS[match.group(2)]
    return float(match.group(1)) * factor, kind


def _repeated_word_then_big_number(text):
    """Find the Transcribe slip from our Dec 16 test: 'ஒரு ஒரு கிளாஸ் 15 கிளாஸ்'.
    A number word said twice, then a number of 10 or more soon after, usually
    means the cook said a fraction like 1.5 and it came out as 15.
    Returns the big number, or None."""
    words = measures.tokenize(text or "")
    for i in range(len(words) - 1):
        repeated = words[i] == words[i + 1] and measures.number_value(words[i]) is not None
        if not repeated:
            continue
        for later in words[i + 2:i + 6]:            # look a few words ahead
            if re.fullmatch(r"\d+", later) and int(later) >= 10:
                return int(later)
    return None


def _unit_name(ingredient):
    """'glass' -> 'glasses', 'cup' -> 'cups' (for the question text)."""
    unit = (ingredient.get("unit") or "").split(" (")[0].strip()
    if not unit:
        return "measures"
    return unit + ("es" if unit.endswith(("s", "sh", "ch")) else "s")


def check_recipe(recipe, transcript_ta=""):
    """Run every check on the recipe (changes it in place) and return it."""
    ingredients = recipe["ingredients"]

    # 1) The "15 instead of 1.5" slip, found in the transcript or amount_said.
    slip_number = _repeated_word_then_big_number(transcript_ta)
    for ingredient in ingredients:
        number = _repeated_word_then_big_number(ingredient.get("amount_said")) or slip_number
        if number and ingredient.get("quantity") == number:
            unit = _unit_name(ingredient)
            _flag(recipe, ingredient, f"Did the cook say {number / 10:g} {unit} or {number}?")

    # 2) Amounts too big for home cooking.
    flagged_big = set()      # so check 4 doesn't ask the same thing twice
    for ingredient in ingredients:
        quantity, unit = ingredient.get("quantity"), (ingredient.get("unit") or "").lower()
        if quantity is None:
            continue
        if any(u in unit for u in GLASS_LIKE_UNITS) and quantity > MAX_GLASS_LIKE:
            _flag(recipe, ingredient, f"Did the cook really mean {quantity:g} {_unit_name(ingredient)} "
                                      f"of {ingredient.get('name_en') or ingredient.get('name_ta')}? That's a lot for home cooking.")
            flagged_big.add(id(ingredient))
        elif quantity > MAX_ANY_QUANTITY:
            _flag(recipe, ingredient, f"Is {quantity:g} {_unit_name(ingredient)} of "
                                      f"{ingredient.get('name_en') or ingredient.get('name_ta')} right?")
            flagged_big.add(id(ingredient))

    # 3) Water much more than the rice or flour.
    def has(ingredient, words):
        name = (ingredient.get("name_en") or "").lower()
        return any(w in name for w in words)

    grains = [i for i in ingredients if has(i, GRAIN_WORDS) and _metric_ml(i)]
    for water in (i for i in ingredients if has(i, WATER_WORDS) and _metric_ml(i)):
        for grain in grains:
            ratio = _metric_ml(water) / _metric_ml(grain)
            if ratio > MAX_WATER_RATIO:
                _flag(recipe, water, f"Water is about {ratio:.0f} times the {grain['name_en']} - "
                                     f"is that right, or did the cook say less?")

    # 4) One ingredient over 5 kg or 5 litres: ask the cook instead of
    #    showing it as fact (it is usually a mis-heard number or unit).
    for ingredient in ingredients:
        amount, kind = _metric_amount(ingredient)
        if amount is None or id(ingredient) in flagged_big:
            continue
        limit, limit_text = (MAX_HOME_GRAMS, "5 kg") if kind == "g" else (MAX_HOME_ML, "5 litres")
        if amount > limit:
            name = ingredient.get("name_en") or ingredient.get("name_ta")
            _flag(recipe, ingredient, f"Is it really {ingredient['metric_estimate']} of {name}? "
                                      f"That's over {limit_text} for a home recipe.")

    return recipe
