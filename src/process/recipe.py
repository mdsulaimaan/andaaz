"""The recipe JSON shape, shared by both extractors.

normalize_recipe() makes sure every field exists with the right type, so the
rest of the app (and the web page later) can rely on the shape.
"""

from decimal import Decimal
import json

CONFIDENCE_LEVELS = ("high", "medium", "low")


def new_ingredient(name_ta, name_en=None, amount_said=None, quantity=None,
                   unit=None, metric_estimate=None, confidence="low",
                   check_with_cook=None):
    return {
        "name_ta": name_ta,
        "name_en": name_en,
        "amount_said": amount_said,      # the cook's exact Tamil words
        "quantity": quantity,
        "unit": unit,
        "metric_estimate": metric_estimate,
        "confidence": confidence,
        "check_with_cook": check_with_cook,
    }


def normalize_recipe(raw):
    """Fill in missing fields and fix types. Accepts the model's raw output."""
    raw = raw if isinstance(raw, dict) else {}

    ingredients = []
    for item in raw.get("ingredients") or []:
        if not isinstance(item, dict):
            continue
        ingredient = new_ingredient(name_ta=item.get("name_ta"))
        for key in ingredient:
            if key in item:
                ingredient[key] = item[key]
        if ingredient["confidence"] not in CONFIDENCE_LEVELS:
            ingredient["confidence"] = "low"
        if not isinstance(ingredient["quantity"], (int, float)) or isinstance(ingredient["quantity"], bool):
            ingredient["quantity"] = None
        ingredients.append(ingredient)

    steps = []
    for number, step in enumerate(raw.get("steps") or [], start=1):
        if isinstance(step, str):
            step = {"en": step, "ta": None}
        if isinstance(step, dict) and step.get("en"):
            steps.append({"step": number, "en": step.get("en"), "ta": step.get("ta")})

    servings = raw.get("servings_guess")
    if not isinstance(servings, (int, float)) or isinstance(servings, bool):
        servings = None

    return {
        "title": raw.get("title") or "Untitled recipe",
        "servings_guess": servings,
        "ingredients": ingredients,
        "steps": steps,
        "questions_for_cook": [q for q in raw.get("questions_for_cook") or [] if isinstance(q, str)],
        "notes": raw.get("notes") or "",
    }


def add_question(recipe, question):
    """Add a question for the cook, skipping exact duplicates."""
    if question and question not in recipe["questions_for_cook"]:
        recipe["questions_for_cook"].append(question)


def to_dynamodb(recipe):
    """DynamoDB can't store Python floats; convert numbers to Decimal."""
    return json.loads(json.dumps(recipe), parse_float=Decimal)
