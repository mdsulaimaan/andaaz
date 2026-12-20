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
- Cooks mix English words written in Tamil letters into Tamil. Read them as the English
  word: ஆயில் = oil (ஆயில்ல = in oil), ஹாட் வாட்டர் = hot water, லவ் பிளேம்/லோ பிளேம் = low flame,
  ஹை பிளேம் = high flame, குக்கர் = pressure cooker, விசில் = whistle, ஆட் பண்ணு = add,
  கட் பண்ணு = cut, குளோஸ் பண்ணு = close the lid, மினிட்ஸ் = minutes.
- Common cooking verbs: வதக்கு = sauté, அரை/அரைத்து = grind, கிண்டு = stir,
  ஊற வை = soak, வறு = roast, தாளி = temper, கொதிக்க வை = boil, வேக வை = cook.
- Write plain, natural English a home cook would say. Leave out chatter that is not a step
  (for example "I don't know how it empties so fast") by writing it as a short tip.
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

# Tamil word starts that show the cook really did say the action, so the
# agent's verb is allowed even when Amazon Translate's English missed it
# (Translate turned அரைத்து, "ground", into "grate").
TAMIL_ACTION_ROOTS = {
    "fry": ("வதக்", "வறு", "பொரி", "தாளி", "ஃப்ரை", "பிரை"),
    "roast": ("வறு", "ரோஸ்ட்"),
    "grind": ("அரைத்", "அரைக்", "அரைச்", "மிக்ஸி", "கிரைண்ட்"),
    "blend": ("அரைத்", "அரைக்", "அரைச்", "மிக்ஸி"),
    # "ஊற$" means the whole word ஊற (soak); a plain prefix would also match
    # ஊற்றி, which means "pour".
    "soak": ("ஊற$", "ஊறவ", "ஊறி", "ஊறப", "ஊறல", "ஊறட்"),
    "marinate": ("ஊற$", "ஊறவ", "ஊறி", "ஊறப", "ஊறல", "ஊறட்"),
    "drain": ("வடி",),
    "strain": ("வடி",),
    "wash": ("கழுவ", "அலச"),
    "rinse": ("கழுவ", "அலச"),
    "chop": ("நறுக்", "கட்", "சாப்"),
    "grate": ("துருவ",),
    "peel": ("உரி", "உரித்"),
    "knead": ("பிசை",),
    "cover": ("மூடி", "மூடு", "குளோஸ்", "க்ளோஸ்"),
    "ferment": ("புளிக்",),
    "bake": ("பேக்",),
}


def _tamil_says(tamil, action):
    """Does the cook's Tamil sentence contain a verb for this action?"""
    roots = TAMIL_ACTION_ROOTS.get(action, ())
    for word in measures.tokenize(tamil or ""):
        for root in roots:
            if (word == root[:-1]) if root.endswith("$") else word.startswith(root):
                return True
    return False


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


def _mentions_word(text, word):
    """The whole word, not a part of one ("one" but not "done")."""
    return re.search(r"\b" + re.escape(word) + r"\b", text.lower()) is not None


def _mentions(text, word):
    """Does the text use this word (or a longer form, like chillies/soaked)?"""
    return re.search(r"\b" + re.escape(word), text.lower()) is not None


# Words that turn a step around ("in oil" -> "without oil"). The agent may
# only use one when the cook's sentence has a "not" word or Translate has it.
NEGATIONS = ("without", "don't", "do not", "never", "no", "not", "avoid")
TAMIL_NEGATION_ENDS = ("இல்லாமல்", "இல்லாம", "வேண்டாம்", "வேணாம்", "கூடாது", "இல்லை", "தெரியாது", "தெரியாத")

_NUMBER = re.compile(r"\d+(?:\.\d+)?(?:/\d+)?")
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10, "half": 0.5, "quarter": 0.25}

# English measure words the agent may write -> the measures (unit_en in
# measures.json) that the cook's Tamil must contain for it. The spoons are
# one family: a cook's ஸ்பூன் is often written as tablespoon or teaspoon.
_SPOONS = {"spoon", "teaspoon", "tablespoon"}
ENGLISH_MEASURES = {
    "glass": {"glass"}, "tumbler": {"tumbler"}, "cup": {"cup"}, "ladle": {"ladle"},
    "spoon": _SPOONS, "teaspoon": _SPOONS, "tablespoon": _SPOONS,
    "handful": {"handful"}, "pinch": {"pinch"}, "kilo": {"kilo"}, "kg": {"kilo"},
    "litre": {"litre"}, "liter": {"litre"},
}


def _number_values(text):
    """'1.34 cups', '1/2 hour', 'two spoons' -> {1.34, 0.5, 2.0}."""
    values = {float(v) for word, v in _NUMBER_WORDS.items() if _mentions_word(text or "", word)}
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
    if tamil is not None and not any(w.endswith(TAMIL_NEGATION_ENDS) for w in measures.tokenize(tamil)):
        for word in NEGATIONS:
            if _mentions_word(english, word) and not _mentions_word(translate_draft or "", word):
                return f"says '{word}', but the cook's sentence has no 'not'"
    if tamil is not None:
        # Every ingredient and measure must come from this sentence. Once the
        # agent put the next sentence's "two tablespoons of curd" in the step
        # before it, and turned "1/2 hour" (soaking time) into "half a cup".
        said = {}
        units = set()
        for word in measures.tokenize(tamil):
            _tamil_name, entry = measures.find_ingredient(word)
            if entry:
                said.setdefault("names", set()).update(_name_words(entry["name_en"]))
            unit = measures.find_unit(word)
            if unit:
                units.add(unit["unit_en"])
        for word in sorted(allowed - said.get("names", set())):
            if _mentions(english, word) and not _mentions(translate_draft or "", word):
                return f"mentions '{word}', which is not in this sentence"
        for word, needs in ENGLISH_MEASURES.items():
            if _mentions(english, word) and not (needs & units) and not _mentions(translate_draft or "", word):
                return f"says '{word}', a measure not in this sentence"
    if translate_draft is None:   # no independent translation to compare with
        return None
    for action in RISKY_ACTIONS:
        if (_mentions(english, action) and not _mentions(translate_draft, action)
                and not _tamil_says(tamil, action)):
            return f"adds '{action}', which isn't in the cook's sentence"
    for dish in DISH_WORDS:
        if _mentions(english, dish) and not _mentions(translate_draft, dish):
            return f"calls it '{dish}', which isn't in the cook's sentence"
    # It must also keep the ingredients the sentence names (e.g. the rice).
    for word in sorted(allowed):
        if _mentions(translate_draft, word) and not _mentions(english, word):
            return f"leaves out '{word}', which the cook said"
    return None


def build_prompt(steps_ta, ingredients, feedback=None):
    sentences = "\n".join(f"{n}. {ta}" for n, ta in enumerate(steps_ta, start=1))
    glossary = "\n".join(
        f"- {i.get('name_ta') or '?'} = {i['name_en']}" +(f" (amount said: {i['amount_said']})" if i.get("amount_said") else "")
        for i in ingredients if i.get("name_en")
    )
    shape = '{"steps": [{"n": 1, "en": "short English step"}, ...]}'
    retry = ""
    if feedback:
        retry = ("\n\nYour last English for these sentences was not used:\n"
                 + "\n".join(f"- sentence {n}: {why}" for n, why in feedback)
                 + "\nWrite them again, translating only what each sentence says.")
    return (f"Tamil sentences:\n{sentences}\n\nIngredient glossary:\n{glossary}{retry}\n\n"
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


def rewrite_steps(steps_ta, ingredients, ask=ask_agent, feedback=None):
    """Return one English step per Tamil sentence (None where the agent gave
    none). Raises if the reply as a whole is unusable.
    feedback: [(sentence number, why the last try was not used)] for a retry."""
    reply = _parse_json(ask(build_prompt(steps_ta, ingredients, feedback)))
    steps = reply.get("steps")
    if not isinstance(steps, list) or len(steps) != len(steps_ta):
        raise ValueError(f"Expected {len(steps_ta)} steps, got {steps!r}")
    english = []
    for step in steps:
        text = step.get("en") if isinstance(step, dict) else None
        # An empty step is None: only that step falls back, not the whole reply.
        english.append(text.strip() if isinstance(text, str) and text.strip() else None)
    return english
