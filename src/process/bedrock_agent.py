"""Bedrock extractor: a Strands agent on Amazon Nova Lite (in-region, Sydney).

The agent reads the Tamil transcript, may call the lookup_measure tool to
check what a Tamil measure or number word means, and replies with recipe JSON.
Any failure raises an exception; the caller then uses the fallback extractor.
"""

import json
import re

import measures
from recipe import normalize_recipe

MODEL_ID = "amazon.nova-lite-v1:0"   # plain model ID: in-region, no "apac." profile
REGION = "ap-southeast-2"

SYSTEM_PROMPT = """You turn a home cook's Tamil voice-note transcript into a recipe card.
Rules:
- Keep the cook's own Tamil words for each amount in amount_said, exactly as in the transcript.
- Never invent ingredients that weren't said. If the cook didn't name something, leave it out.
- Use the lookup_measure tool to check Tamil measure words (like கிளாஸ், கரண்டி, கைப்பிடி)
  and number words (like ஒன்றரை, அரை). Its metric estimates are starting guesses.
- Mark anything you are guessing as confidence "low".
- When you are unsure about an amount, write a question in check_with_cook instead of guessing,
  and add it to questions_for_cook.
- Steps are short and in English, in order. Keep a short Tamil phrase in "ta" where it helps.
Reply with ONLY one JSON object, no other text."""

JSON_SHAPE = """{
  "title": "short English recipe name",
  "servings_guess": number or null,
  "ingredients": [{
    "name_ta": "Tamil name as said", "name_en": "English name",
    "amount_said": "exact Tamil words for the amount, or null",
    "quantity": number or null, "unit": "English unit (glass, ladle, ...) or null",
    "metric_estimate": "like 300 ml or 5 g, or null",
    "confidence": "high" | "medium" | "low",
    "check_with_cook": "question text or null"
  }],
  "steps": [{"en": "short English step", "ta": "Tamil phrase or null"}],
  "questions_for_cook": ["..."],
  "notes": "anything else worth knowing"
}"""


def _parse_json(text):
    """Take the JSON object out of the model's reply (it may add ``` fences)."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        raise ValueError(f"No JSON object in the model reply: {text[:200]!r}")
    return json.loads(match.group(0))


def extract(transcript_ta, title=None):
    """Run the agent and return a normalized recipe dict. Raises on any failure."""
    # Imported here so the fallback path doesn't pay for loading the SDK.
    from strands import Agent, tool
    from strands.models import BedrockModel

    @tool
    def lookup_measure(unit_words: list[str], number_words: list[str]) -> dict:
        """Look up Tamil household measure words and number words.

        Args:
            unit_words: Tamil measure words as spoken, e.g. ["கிளாஸ்", "கரண்டி"].
            number_words: Tamil number words as spoken, e.g. ["ஒன்றரை", "அரை"].

        Returns:
            Each unit's English name and metric starting-guess estimate, and each
            number word's value.
        """
        return measures.lookup(unit_words, number_words)

    model = BedrockModel(model_id=MODEL_ID, region_name=REGION, temperature=0.1, max_tokens=3000)
    agent = Agent(model=model, tools=[lookup_measure], system_prompt=SYSTEM_PROMPT,
                  callback_handler=None)

    prompt = (f"Recipe title given by the family: {title or 'none'}\n\n"
              f"Tamil transcript:\n{transcript_ta}\n\n"
              f"Reply with JSON in exactly this shape:\n{JSON_SHAPE}")
    reply = str(agent(prompt))
    recipe = normalize_recipe(_parse_json(reply))
    recipe["notes"] = (recipe["notes"] + " " if recipe["notes"] else "") + \
        "Made by the Bedrock agent (Amazon Nova Lite); metric amounts are starting guesses."
    return recipe
