"""Tests for the hybrid: rule-based facts + Bedrock English steps + invention guard.
A fake agent replaces Bedrock and a fake Translate replaces Amazon Translate."""

import json

import pytest

from helpers import load_lambda

process = load_lambda("process")
import bedrock_agent  # noqa: E402  (on the path thanks to load_lambda)
import fallback  # noqa: E402

TRANSCRIPT = (
    "ஒரு கிளாஸ். அரிசிக்கு ஒன்றரை கிளாஸ் தண்ணிர் ஊற்றி வேக வைத்து உப்பு போட்டு "
    "அப்புறமா கொதிக்க வைத்தால் ஒரு 10 டு 15 மினிட்ஸ்ல அரிசி ரெடி ஆகிவிடும். "
    "அப்புறம் நார்மலாக எண்ணெய் ஊற்றி உப்பு மிளகாய்லாம் போட்டு வெங்காயம் தக்காளி "
    "எல்லாம் போட்டால் தக்காளி சட்னி ரெடி"
)
# What Amazon Translate really returned on Dec 17 (awkward, but honest).
TRANSLATE_DRAFTS = [
    "A glass. Add one and a half glasses of water to the rice and bring it to a boil, add salt "
    "and boil it, and you will get a 10 to 15 minitslow rice ready.",
    "Tomato Chutney Ready if you put everything on the side, add oil, salt, pepper, onion and tomato",
]
INGREDIENTS = [{"name_en": n} for n in ["rice", "water", "salt", "oil", "chilli", "onion", "tomato"]]


@pytest.fixture(autouse=True)
def fake_translate(monkeypatch):
    monkeypatch.setattr(fallback, "translate_lines", lambda lines: TRANSLATE_DRAFTS[:len(lines)])


def fake_agent(*steps):
    """An `ask` function that replies with these English steps."""
    reply = json.dumps({"steps": [{"n": n, "en": s} for n, s in enumerate(steps, 1)]})
    return lambda prompt: reply


# ---------- the invention guard ----------

def test_guard_rejects_dec17_inventions():
    assert "soak" in bedrock_agent.check_step(
        "Rinse the rice and soak it in water for 10 to 15 minutes.", TRANSLATE_DRAFTS[0], INGREDIENTS)
    assert "drain" in bedrock_agent.check_step(
        "Drain the water and add salt to the rice.", TRANSLATE_DRAFTS[0], INGREDIENTS)
    assert "pepper" in bedrock_agent.check_step(
        "Heat oil and add salt, pepper, onion and tomato.", TRANSLATE_DRAFTS[1], INGREDIENTS)


def test_guard_accepts_a_faithful_step():
    step = ("For 1 glass of rice, add 1½ glasses of water, add salt and boil; "
            "the rice is ready in 10 to 15 minutes.")
    assert bedrock_agent.check_step(step, TRANSLATE_DRAFTS[0], INGREDIENTS) is None
    assert bedrock_agent.check_step("Add chillies, onions and tomatoes.", None, INGREDIENTS) is None


# ---------- rewrite_steps reply checking ----------

def test_wrong_number_of_steps_is_an_error():
    with pytest.raises(ValueError):
        bedrock_agent.rewrite_steps(["a", "b"], INGREDIENTS, ask=fake_agent("only one"))


def test_prompt_contains_sentences_and_glossary():
    prompt = bedrock_agent.build_prompt(["அரிசி ஊற்றி"], [{"name_ta": "மிளகாய்", "name_en": "chilli"}])
    assert "1. அரிசி ஊற்றி" in prompt and "மிளகாய் = chilli" in prompt


# ---------- the whole hybrid ----------

def test_hybrid_uses_good_ai_steps_and_keeps_facts():
    good = fake_agent(
        "For 1 glass of rice, add 1½ glasses of water and salt, then boil for 10 to 15 minutes.",
        "Heat oil, add salt, chillies, onion and tomato: the tomato chutney is ready.")
    recipe = process.make_recipe(TRANSCRIPT, "Test", use_bedrock=True, ask=good)
    assert recipe["steps"][1]["en"].startswith("Heat oil")
    assert recipe["steps"][0]["ta"].startswith("ஒரு கிளாஸ்")          # the cook's own words
    water = next(i for i in recipe["ingredients"] if i["name_en"] == "water")
    assert water["quantity"] == 1.5                                    # facts from the rules
    assert "rewritten by the Bedrock agent" in recipe["notes"]


def test_hybrid_rejects_invented_step_but_keeps_the_good_one():
    mixed = fake_agent(
        "Rinse the rice and soak it in water for 10 to 15 minutes.",
        "Heat oil, add salt, chillies, onion and tomato.")
    recipe = process.make_recipe(TRANSCRIPT, "Test", use_bedrock=True, ask=mixed)
    assert recipe["steps"][0]["en"] == TRANSLATE_DRAFTS[0]             # rejected -> Translate
    assert recipe["steps"][1]["en"].startswith("Heat oil")             # accepted
    assert "rejected for step 1" in recipe["notes"]


def test_bedrock_failure_keeps_translate_steps():
    def broken(prompt):
        raise RuntimeError("AccessDeniedException")
    recipe = process.make_recipe(TRANSCRIPT, "Test", use_bedrock=True, ask=broken)
    assert [s["en"] for s in recipe["steps"]] == TRANSLATE_DRAFTS
    assert recipe["notes"].startswith("The Bedrock agent failed")


def test_bedrock_off_never_calls_the_agent():
    def must_not_run(prompt):
        raise AssertionError("agent was called")
    recipe = process.make_recipe(TRANSCRIPT, "Test", use_bedrock=False, ask=must_not_run)
    assert recipe["notes"].startswith("Made by the simple fallback extractor")


# ---------- Dec 20: Bedrock fully on, with fallback routing ----------

def test_a_verb_the_tamil_says_is_allowed_even_if_translate_missed_it():
    tamil = "வதக்கிவிட்டு 2 தக்காளியை அரைத்து ஆட் பண்ணிக்கொள்ளுங்கள்."
    draft = "Saute and grate 2 tomatoes and add the oats."   # Translate's real, wrong English
    english = "Sauté, then grind 2 tomatoes and add them."
    assert bedrock_agent.check_step(english, draft, [{"name_en": "tomato"}], tamil) is None


def test_a_verb_the_tamil_does_not_say_is_still_rejected():
    tamil = "அரிசியை சேர்த்து 2 நிமிடம் கிண்டிவிட்டு ஹாட் வாட்டர் ஆட் பண்ணுங்கள்."
    draft = "Add the rice, stir for 2 minutes and add hot water."
    english = "Add the rice, fry for 2 minutes and add hot water."
    assert "fry" in bedrock_agent.check_step(english, draft, [{"name_en": "rice"}, {"name_en": "water"}], tamil)


def agent_with_replies(*replies):
    """An `ask` that gives each reply in turn and remembers the prompts."""
    prompts, queue = [], list(replies)

    def ask(prompt):
        prompts.append(prompt)
        steps = queue.pop(0)
        return json.dumps({"steps": [{"n": n, "en": s} for n, s in enumerate(steps, 1)]})
    ask.prompts = prompts
    return ask


GOOD_STEP_2 = "Heat oil, add salt, chilli, onion and tomato, and the tomato chutney is ready."


def test_a_rejected_step_is_retried_once_with_the_reason():
    ask = agent_with_replies(
        ["For 1 glass of rice, add 1½ glasses of water and salt and boil for 10 to 15 minutes.",
         "Soak the onion, then add oil, salt, chilli and tomato."],     # invents soaking
        [GOOD_STEP_2],                                                         # the retry
    )
    recipe = process.make_recipe(TRANSCRIPT, use_bedrock=True, ask=ask)
    assert recipe["steps"][1]["en"] == GOOD_STEP_2
    assert len(ask.prompts) == 2 and "soak" in ask.prompts[1]
    assert "rejected" not in recipe["notes"]


def test_a_step_that_fails_twice_keeps_the_translate_wording():
    bad = "Soak the onion, then add oil, salt, chilli and tomato."
    ask = agent_with_replies(["For 1 glass of rice, add 1½ glasses of water, add salt and boil; the rice is ready in 10 to 15 minutes.", bad], [bad])
    recipe = process.make_recipe(TRANSCRIPT, use_bedrock=True, ask=ask)
    assert recipe["steps"][1]["en"] == TRANSLATE_DRAFTS[1]
    assert "rejected for step 2 (adds 'soak'" in recipe["notes"]


def test_a_failed_retry_call_keeps_the_translate_wording():
    def ask(prompt):
        if "was not used" in prompt:
            raise RuntimeError("Bedrock is down")
        return json.dumps({"steps": [{"n": 1, "en": "For 1 glass of rice, add 1½ glasses of water, add salt and boil; the rice is ready in 10 to 15 minutes."},
                                     {"n": 2, "en": "Soak the rice and add oil."}]})
    recipe = process.make_recipe(TRANSCRIPT, use_bedrock=True, ask=ask)
    assert recipe["steps"][1]["en"] == TRANSLATE_DRAFTS[1]
    assert recipe["steps"][0]["en"].startswith("For 1 glass")


def test_pour_is_not_read_as_soak():
    # ஊற்றி = pour; ஊற வைத்த = soaked
    assert not bedrock_agent._tamil_says("எண்ணெய் ஊற்றி", "soak")
    assert bedrock_agent._tamil_says("ஊற வைத்த அரிசி", "soak")


def test_one_empty_ai_step_falls_back_alone():
    full = "For 1 glass of rice, add 1½ glasses of water, add salt and boil; the rice is ready in 10 to 15 minutes."
    ask = agent_with_replies([full, ""], [""])
    recipe = process.make_recipe(TRANSCRIPT, use_bedrock=True, ask=ask)
    assert recipe["steps"][0]["en"] == full                 # the good AI step is kept
    assert recipe["steps"][1]["en"] == TRANSLATE_DRAFTS[1]  # the empty one falls back
    assert "step 2 (gave no English)" in recipe["notes"]


def test_an_ingredient_from_the_next_sentence_is_rejected():
    tamil = "அதோட 3 கட் பண்ணி தக்காளி சேர உப்பு ஆட் பண்ணிவிட்டு எண்ணெய் பிரிகிற அளவுக்கு வதக்கிக்கொள்ளுங்கள்."
    draft = "Add the 3 slices of panni tomatoes and add salt and sauté until the oil splashes."
    ingredients = [{"name_en": n} for n in ("tomato", "salt", "oil", "curd (yoghurt)")]
    moved = "Add three chopped tomatoes, salt, and sauté until oil separates, then add two tablespoons of curd."
    assert bedrock_agent.check_step(moved, draft, ingredients, tamil) is not None
    no_number = "Add chopped tomatoes, salt, and sauté until oil separates, then add curd."
    assert "curd" in bedrock_agent.check_step(no_number, draft, ingredients, tamil)
    right = "Add three chopped tomatoes and salt, and sauté until the oil separates."
    assert bedrock_agent.check_step(right, draft, ingredients, tamil) is None


def test_a_measure_the_sentence_does_not_say_is_rejected():
    tamil = "இப்போது 1/2 ஹோர் முன்னாடி ஊற வைத்த அரிசியை இதில் சேர்த்துவிட்டு 2 நிமிடம் நல்லா கிண்டிவிட்டு அதற்கு அப்புறமாக ஹாட் வாட்டர் ஆட் பண்ணிக்கொள்ளுங்கள்."
    draft = "Now add 1/2 hour of pre-soaked rice and simmer for 2 minutes and add hot water aside."
    ingredients = [{"name_en": "rice"}, {"name_en": "water"}]
    wrong = "Now add half a cup of pre-soaked rice, stir well for two minutes, then add hot water."
    assert "cup" in bedrock_agent.check_step(wrong, draft, ingredients, tamil)
    right = "Add the rice soaked for half an hour, stir well for two minutes, then add hot water."
    assert bedrock_agent.check_step(right, draft, ingredients, tamil) is None


def test_a_step_that_says_without_when_the_cook_did_not_is_rejected():
    tamil = "ஆயில்ல பட்டை, சோம்பு, வெங்காயம் போட்டு நல்லா வதக்கிவிட்டு."
    draft = "Add olive oil, anise, onion and sauté well."
    ingredients = [{"name_en": n} for n in ("oil", "cinnamon", "fennel seeds", "onion")]
    wrong = "In a pan without oil, add cinnamon, fennel seeds and onion and sauté well."
    assert "without" in bedrock_agent.check_step(wrong, draft, ingredients, tamil)
    right = "In oil, add cinnamon, fennel seeds and onion and sauté well."
    assert bedrock_agent.check_step(right, draft, ingredients, tamil) is None


def test_a_not_the_cook_said_is_allowed():
    tamil = "எப்படி காலி ஆகும் என்றே தெரியாது."
    assert bedrock_agent.check_step("You won't know how it empties so fast.",
                                    "I don't know how to make it empty.", [], tamil) is None
