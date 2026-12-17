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
