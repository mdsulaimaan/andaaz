"""Fallback extractor: turns a Tamil transcript into a recipe WITHOUT an AI model.

How it works (simple on purpose, and honest about what it doesn't know):
  1. Look for "number + measure word + ingredient", e.g. "ஒன்றரை கிளாஸ் தண்ணீர்".
  2. Look for known ingredient words said without an amount, e.g. "உப்பு".
  3. Split the transcript into steps at sentence ends.
  4. Translate names and steps to English with Amazon Translate.
  5. The caller then runs the sanity checks.
"""

import re

import boto3

import measures
from recipe import add_question, new_ingredient, normalize_recipe

_translate_client = None
NO_TRANSLATION = "(translation unavailable)"


def translate_lines(lines):
    """Translate a list of Tamil strings to English with ONE Amazon Translate call.
    Returns a list of the same length; an item is None if translation failed."""
    global _translate_client
    lines = [line or "" for line in lines]
    if not any(lines):
        return [None] * len(lines)
    try:
        if _translate_client is None:
            _translate_client = boto3.client("translate")
        result = _translate_client.translate_text(
            Text="\n".join(lines), SourceLanguageCode="ta", TargetLanguageCode="en"
        )["TranslatedText"].split("\n")
    except Exception as error:
        print(f"Amazon Translate failed: {error}")
        return [None] * len(lines)
    if len(result) != len(lines):  # line breaks weren't kept; don't guess which is which
        print("Amazon Translate changed the number of lines; skipping translations")
        return [None] * len(lines)
    return [r.strip() or None for r in result]


def split_steps(transcript):
    """Split at sentence ends. A very short piece (like "ஒரு கிளாஸ்.") is
    joined onto the next sentence instead of becoming its own step."""
    pieces = [p.strip() for p in re.split(r"(?<=[.!?।])\s+|\n+", transcript or "") if p.strip()]
    steps, carry = [], ""
    for piece in pieces:
        text = f"{carry} {piece}".strip()
        if len(measures.tokenize(text)) < 3:
            carry = text
            continue
        steps.append(text)
        carry = ""
    if carry:
        steps.append(carry)
    return steps


def _read_number(words, i):
    """Read one or more number words starting at words[i].
    Returns (value, how many words were used, was a word repeated)."""
    values, repeated, j = [], False, i
    while j < len(words) and measures.number_value(words[j]) is not None:
        values.append(measures.number_value(words[j]))
        if j > i and words[j] == words[j - 1]:
            repeated = True
        j += 1
    if not values:
        return None, 0, False
    unique = list(dict.fromkeys(values))
    if len(unique) == 2 and unique[0] == 1 and unique[1] < 1:
        value = unique[1]                 # "ஒரு அரை" = "a half"
    elif len(unique) == 2 and unique[1] < 1:
        value = unique[0] + unique[1]     # "ரெண்டு கால்" = 2.25
    else:
        value = unique[-1]                # "ஒரு ஒரு" (a repeat) = 1
    return value, j - i, repeated


def _ingredient_near(words, before, after, taken=()):
    """Which ingredient does an amount belong to? Prefer a known ingredient
    word right after it ("ஒரு ஸ்பூன் உப்பு"), then right before it
    ("அரிசி ஒரு கப்"), then any word after it.

    The word before is skipped when that ingredient already has its amount:
    in "இரண்டு பச்சை மிளகாய், ஒரு கைப்பிடி மல்லி" the handful is the
    coriander's, not the chilli's."""
    if 0 <= after < len(words):
        tamil, entry = measures.find_ingredient(words[after])
        if entry:
            return tamil, entry["name_en"], True
    if 0 <= before < len(words):
        tamil, entry = measures.find_ingredient(words[before])
        if entry and tamil not in taken:
            return tamil, entry["name_en"], True
    if 0 <= after < len(words):
        word = words[after]
        if measures.number_value(word) is None and not measures.find_unit(word):
            return word, None, False
    return None, None, False


def find_ingredients(transcript):
    words = measures.tokenize(transcript)
    found = {}          # Tamil name -> ingredient (one entry per ingredient)
    pending_said = ""   # an amount that was restated ("ஒரு ஒரு கிளாஸ் 15 கிளாஸ்")

    i = 0
    while i < len(words):
        value, count, _repeated = _read_number(words, i)
        unit_index = i + count
        if value is not None and unit_index < len(words) and measures.find_unit(words[unit_index]):
            unit = measures.find_unit(words[unit_index])
            after = unit_index + 1
            said = " ".join(words[i:after])

            # The next word is another amount: the cook restated it. Keep both
            # in amount_said so the sanity check can see what happened.
            if after < len(words) and measures.number_value(words[after]) is not None:
                pending_said = f"{pending_said} {said}".strip()
                i = after
                continue

            taken = {name for name, item in found.items() if item["amount_said"]}
            name_ta, name_en, known = _ingredient_near(words, i - 1, after, taken)
            said = f"{pending_said} {said}".strip()
            pending_said = ""
            if name_ta is None:
                name_ta, question = "?", f"The cook said '{said}' - which ingredient was that for?"
            else:
                question = None
            if name_ta in found:   # same ingredient twice: keep the first amount, ask
                add_q = f"The cook gave two amounts for {name_en or name_ta} - which is right?"
                found[name_ta]["check_with_cook"] = add_q
                found[name_ta]["confidence"] = "low"
            else:
                found[name_ta] = new_ingredient(
                    name_ta=name_ta, name_en=name_en, amount_said=said,
                    quantity=value, unit=unit["unit_en"],
                    metric_estimate=measures.metric_text(value, unit),
                    # A known ingredient with a household measure is only
                    # "medium" (the measure size is a starting guess); with
                    # kilo or litre it is "high", because those are exact.
                    confidence=("high" if unit["status"] == "exact" else "medium") if known else "low",
                    check_with_cook=question,
                )
            i = after + 1
            continue
        i += 1

    # Known ingredients said without an amount ("உப்பு போட்டு" = add salt).
    for index, word in enumerate(words):
        tamil, entry = measures.find_ingredient(word)
        if not entry or tamil in found:
            continue
        vague = measures.find_vague(words[index - 1]) if index > 0 else None
        if vague:
            question = (f"The cook said '{words[index - 1]}' ({vague['meaning_en']}) of "
                        f"{entry['name_en']} - about how much is that?")
            said = words[index - 1]
        else:
            question = f"How much {entry['name_en']}? The cook didn't say an amount."
            said = None
        found[tamil] = new_ingredient(
            name_ta=tamil, name_en=entry["name_en"], amount_said=said,
            confidence="low", check_with_cook=question,
        )
    return list(found.values())


def extract(transcript_ta, title=None):
    """Build a recipe dict from the Tamil transcript (no AI model)."""
    ingredients = find_ingredients(transcript_ta)
    step_texts = split_steps(transcript_ta)

    # One Translate call for all step sentences and unknown ingredient names.
    unknown = [i for i in ingredients if not i["name_en"] and i["name_ta"] != "?"]
    translated = translate_lines(step_texts + [i["name_ta"] for i in unknown])
    step_en, names_en = translated[:len(step_texts)], translated[len(step_texts):]
    for ingredient, name_en in zip(unknown, names_en):
        ingredient["name_en"] = name_en

    recipe = normalize_recipe({
        "title": title,
        "servings_guess": None,
        "ingredients": ingredients,
        "steps": [{"en": en or NO_TRANSLATION, "ta": ta}
                  for en, ta in zip(step_en, step_texts)],
        "notes": ("Made by the simple fallback extractor (no AI model). Amounts use "
                  "starting-guess measures from data/measures.json; please check them."),
    })

    for ingredient in recipe["ingredients"]:
        add_question(recipe, ingredient["check_with_cook"])
    used_units = {i["unit"] for i in recipe["ingredients"] if i["unit"]}
    for entry in measures.load_measures()["units"]:
        # Only household measures need checking; a kilo is always 1000 g.
        if entry["unit_en"] in used_units and entry["status"] != "exact":
            add_question(recipe, f"How big is your {entry['unit_en']} ({entry['words'][0]})? "
                                 f"We guessed {entry['estimate']} {entry['metric_unit']}.")
    add_question(recipe, "How many people does this serve?")
    if any(t is None for t in step_en):
        recipe["notes"] += " Amazon Translate was unavailable, so some English is missing."
    return recipe
