"""Hybrid Bedrock step writer: a Strands agent on Amazon Nova Lite (in-region).

The fallback extractor decides the FACTS (ingredients, amounts, and the
cook's own Tamil sentence for each step). The agent's only job is to turn
each Tamil sentence into a clear English step. Then check_step() rejects any
English step that mentions an ingredient or a risky action that isn't in the
cook's sentence, and the plain Amazon Translate version is used instead.

Why: on Dec 17 the agent, asked to write the whole recipe, invented
"soak the rice" and "drain the water" and called chilli "pepper".
"""

import json
import re

import measures

MODEL_ID = "amazon.nova-lite-v1:0"   # plain model ID: in-region, no "apac." profile
REGION = "ap-southeast-2"

SYSTEM_PROMPT = """You rewrite a home cook's Tamil recipe sentences as clear, short English cooking steps.
Rules:
- Translate only what each sentence says. Never add actions, ingredients, times or amounts
  that the sentence doesn't contain. Do not add soaking, rinsing, draining or similar steps.
- Use the English ingredient names from the glossary exactly (for example மிளகாய் = chilli).
- When a sentence gives an amount, keep it as the cook said it (for example "1½ glasses of water").
- You may call lookup_measure to check what a Tamil measure word or number word means.
- Write exactly one English step for each numbered sentence, in the same order.
Reply with ONLY one JSON object, no other text."""

# Actions the agent must not add on its own. If the English step uses one of
# these and the independent Amazon Translate version of the same sentence
# doesn't, the step is rejected.
RISKY_ACTIONS = ("soak", "drain", "rinse", "wash", "strain", "grind", "blend", "marinate",
                 "ferment", "knead", "bake", "roast", "fry", "peel", "chop", "grate", "cover")

# Dish words the agent must not swap in: "தக்காளி சாதம்" is tomato RICE, and
# once came back as "tomato curry". If the English step uses one of these and
# the Amazon Translate version doesn't, the step is rejected.
DISH_WORDS = ("curry", "gravy", "soup", "sambar", "rasam", "kurma", "biryani",
              "pulao", "porridge", "stew", "chutney", "salad")

# Words in ingredient names too general to tell ingredients apart.
_GENERIC_NAME_WORDS = {"seeds", "leaves", "leaf", "black", "curry", "dal", "rava", "urad",
                       "yoghurt", "powder", "paste", "green", "flowers"}


def _parse_json(text):
    """Take the JSON object out of the model's reply (it may add ``` fences)."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        raise ValueError(f"No JSON object in the model reply: {(text or '')[:200]!r}")
    return json.loads(match.group(0))


def _name_words(name_en):
    """'black pepper' -> {'pepper'}; 'lentils (dal)' -> {'lentils'}"""
    return {w for w in re.findall(r"[a-z]+", (name_en or "").lower()) if w not in _GENERIC_NAME_WORDS}


def _mentions(text, word):
    """Does the text use this word (or a longer form, like chillies/soaked)?"""
    return re.search(r"\b" + re.escape(word), text.lower()) is not None


_NUMBER = re.compile(r"\d+(?:\.\d+)?(?:/\d+)?")


def _number_values(text):
    """'1.34 cups', '1/2 hour' -> {1.34, 0.5}. Digits only."""
    values = set()
    for match in _NUMBER.findall(text or ""):
        top, _, bottom = match.partition("/")
        values.add(round(float(top) / float(bottom), 3) if bottom and float(bottom) else float(top))
    return values


def _spoken_numbers(tamil):
    """Numbers in the cook's sentence, written ("2") or spoken ("இரண்டு")."""
    values = _number_values(tamil)
    for word in measures.tokenize(tamil or ""):
        value = measures.number_value(word)
        if value is not None:
            values.add(round(float(value), 3))
    return values


def check_step(english, translate_draft, recipe_ingredients, tamil=None):
    """Return None if the English step is safe, else the reason it isn't."""
    allowed = set()
    for ingredient in recipe_ingredients:
        allowed |= _name_words(ingredient.get("name_en"))
    for entry in measures.load_ingredients():
        for word in _name_words(entry["name_en"]) - allowed:
            if _mentions(english, word):
                return f"mentions '{word}', which the cook didn't say"
    # Every number must come from this sentence. Once the agent wrote the
    # NEXT sentence's "1.34 cups" into the step before it.
    if tamil is not None:
        allowed_numbers = _spoken_numbers(tamil) | _number_values(translate_draft)
        for value in _number_values(english) - allowed_numbers:
            return f"says '{value:g}', a number not in the cook's sentence"
    if translate_draft is None:   # no independent translation to compare with
        return None
    for action in RISKY_ACTIONS:
        if _mentions(english, action) and not _mentions(translate_draft, action):
            return f"adds '{action}', which isn't in the cook's sentence"
    for dish in DISH_WORDS:
        if _mentions(english, dish) and not _mentions(translate_draft, dish):
            return f"calls it '{dish}', which isn't in the cook's sentence"
    # It must also keep the ingredients the sentence names (e.g. the rice).
    for word in sorted(allowed):
        if _mentions(translate_draft, word) and not _mentions(english, word):
            return f"leaves out '{word}', which the cook said"
    return None


def build_prompt(steps_ta, ingredients):
    sentences = "\n".join(f"{n}. {ta}" for n, ta in enumerate(steps_ta, start=1))
    glossary = "\n".join(
        f"- {i.get('name_ta') or '?'} = {i['name_en']}" +(f" (amount said: {i['amount_said']})" if i.get("amount_said") else "")
        for i in ingredients if i.get("name_en")
    )
    shape = '{"steps": [{"n": 1, "en": "short English step"}, ...]}'
    return (f"Tamil sentences:\n{sentences}\n\nIngredient glossary:\n{glossary}\n\n"
            f"Reply with JSON in exactly this shape, one item per sentence:\n{shape}")


def ask_agent(prompt):
    """Send the prompt to the Strands agent on Nova Lite and return its text reply."""
    # Imported here so the fallback-only path doesn't pay for loading the SDK.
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

    model = BedrockModel(model_id=MODEL_ID, region_name=REGION, temperature=0.1, max_tokens=2000)
    agent = Agent(model=model, tools=[lookup_measure], system_prompt=SYSTEM_PROMPT,
                  callback_handler=None)
    return str(agent(prompt))


def rewrite_steps(steps_ta, ingredients, ask=ask_agent):
    """Return one English step per Tamil sentence. Raises if the reply is unusable."""
    reply = _parse_json(ask(build_prompt(steps_ta, ingredients)))
    steps = reply.get("steps")
    if not isinstance(steps, list) or len(steps) != len(steps_ta):
        raise ValueError(f"Expected {len(steps_ta)} steps, got {steps!r}")
    english = []
    for step in steps:
        text = step.get("en") if isinstance(step, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Empty step in reply: {step!r}")
        english.append(text.strip())
    return english
