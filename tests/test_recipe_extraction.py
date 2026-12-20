"""Tests for measures, the fallback extractor, sanity checks and the recipe shape.
Amazon Translate is replaced by a fake, so nothing here calls AWS."""

from decimal import Decimal

import pytest

from helpers import add_to_path

add_to_path("process")
import bedrock_agent  # noqa: E402
import fallback  # noqa: E402
import measures  # noqa: E402
import sanity  # noqa: E402
from recipe import normalize_recipe, to_dynamodb  # noqa: E402

# The real transcript from samples/test1.m4a (Dec 17 test).
TEST_TRANSCRIPT = (
    "ஒரு கிளாஸ். அரிசிக்கு ஒன்றரை கிளாஸ் தண்ணிர் ஊற்றி வேக வைத்து உப்பு போட்டு "
    "அப்புறமா கொதிக்க வைத்தால் ஒரு 10 டு 15 மினிட்ஸ்ல அரிசி ரெடி ஆகிவிடும். "
    "அப்புறம் நார்மலாக எண்ணெய் ஊற்றி உப்பு மிளகாய்லாம் போட்டு வெங்காயம் தக்காளி "
    "எல்லாம் போட்டால் தக்காளி சட்னி ரெடி"
)


@pytest.fixture(autouse=True)
def fake_translate(monkeypatch):
    """Pretend to translate: '[en] <tamil>'. Keeps tests offline."""
    monkeypatch.setattr(fallback, "translate_lines", lambda lines: [f"[en] {l}" for l in lines])


def by_name(recipe):
    return {i["name_en"]: i for i in recipe["ingredients"]}


# ---------- measures.json ----------

def test_every_household_unit_is_marked_starting_guess():
    # Household measures are guesses until the family measures them;
    # only kilo and litre are exact.
    for unit in measures.load_measures()["units"]:
        expected = "exact" if unit["unit_en"] in ("kilo", "litre") else "starting guess"
        assert unit["status"] == expected


def test_required_units_and_numbers_exist():
    unit_words = {w for u in measures.load_measures()["units"] for w in u["words"]}
    for w in ["கிளாஸ்", "டம்ளர்", "கரண்டி", "ஸ்பூன்", "டீஸ்பூன்", "டேபிள்ஸ்பூன்",
              "கைப்பிடி", "சிட்டிகை", "படி", "ஆழாக்கு", "உழக்கு"]:
        assert w in unit_words
    expected = {"ஒன்று": 1, "ஒண்ணு": 1, "ரெண்டு": 2, "மூணு": 3, "நாலு": 4, "அஞ்சு": 5,
                "அரை": 0.5, "கால்": 0.25, "முக்கால்": 0.75, "ஒன்றரை": 1.5,
                "ஒண்ணரை": 1.5, "ரெண்டரை": 2.5}
    for word, value in expected.items():
        assert measures.number_value(word) == value


def test_prefix_matching_handles_tamil_endings():
    assert measures.find_unit("கிளாஸ்ல")["unit_en"] == "glass"
    assert measures.find_unit("டீஸ்பூன்")["unit_en"] == "teaspoon"   # not plain "spoon"
    assert measures.find_ingredient("அரிசிக்கு")[0] == "அரிசி"
    assert measures.find_ingredient("மிளகாய்லாம்")[1]["name_en"] == "chilli"
    assert measures.tokenize("ஒரு டீ ஸ்பூன் உப்பு.") == ["ஒரு", "டீஸ்பூன்", "உப்பு"]


def test_metric_text():
    glass = measures.find_unit("கிளாஸ்")
    assert measures.metric_text(1.5, glass) == "300 ml"


def test_lookup_tool():
    result = measures.lookup(["கிளாஸ்", "xyz"], ["ஒன்றரை"])
    assert result["units"][0]["estimate"] == "200 ml"
    assert result["units"][1]["found"] is False
    assert result["numbers"][0]["value"] == 1.5


# ---------- fraction words with kilo and litre ----------

@pytest.mark.parametrize("said, grams", [
    ("kaal kilo", "250 g"), ("arai kilo", "500 g"), ("mukkaal kilo", "750 g"),
    ("கால் கிலோ", "250 g"), ("அரை கிலோ", "500 g"), ("முக்கால் கிலோ", "750 g"),
    ("onnarai kilo", "1500 g"), ("ஒன்றரை கிலோ", "1500 g"),
])
def test_fraction_of_a_kilo(said, grams):
    recipe = sanity.check_recipe(fallback.extract(f"{said} வெல்லம் போடவும்"))
    jaggery = by_name(recipe)["jaggery"]
    assert jaggery["unit"] == "kilo"
    assert jaggery["metric_estimate"] == grams
    assert jaggery["confidence"] == "high"          # a kilo is exact
    assert not any("kilo" in q for q in recipe["questions_for_cook"])


def test_half_a_litre_and_capitals():
    recipe = sanity.check_recipe(fallback.extract("Arai Liter பால் ஊற்றவும்"))
    assert by_name(recipe)["milk"]["metric_estimate"] == "500 ml"


# ---------- fallback extractor on the real test transcript ----------

def test_fallback_on_test_transcript():
    recipe = sanity.check_recipe(fallback.extract(TEST_TRANSCRIPT, "Test"), TEST_TRANSCRIPT)
    items = by_name(recipe)

    assert items["rice"]["quantity"] == 1 and items["rice"]["unit"] == "glass"
    assert items["water"]["amount_said"] == "ஒன்றரை கிளாஸ்"
    assert items["water"]["quantity"] == 1.5
    assert items["water"]["metric_estimate"] == "300 ml"
    for name in ["salt", "oil", "chilli", "onion", "tomato"]:
        assert items[name]["quantity"] is None
        assert items[name]["confidence"] == "low"
        assert items[name]["check_with_cook"]
    # Nothing invented: only words that were actually said.
    assert set(items) == {"rice", "water", "salt", "oil", "chilli", "onion", "tomato"}
    # Steps: the short "ஒரு கிளாஸ்." is joined to the next sentence.
    assert len(recipe["steps"]) == 2
    assert recipe["steps"][0]["ta"].startswith("ஒரு கிளாஸ். அரிசிக்கு")
    assert any("glass" in q for q in recipe["questions_for_cook"])


# ---------- sanity checks ----------

def test_dec16_fifteen_glasses_slip_is_flagged():
    transcript = "அரிசிக்கு ஒரு ஒரு கிளாஸ் 15 கிளாஸ் தண்ணீர் ஊற்றி"
    recipe = sanity.check_recipe(fallback.extract(transcript), transcript)
    water = by_name(recipe)["water"]
    assert water["quantity"] == 15
    assert water["confidence"] == "low"
    assert "Did the cook say 1.5 glasses or 15?" in water["check_with_cook"]
    assert "ஒரு ஒரு கிளாஸ் 15 கிளாஸ்" in water["amount_said"]


def test_more_than_ten_glasses_is_flagged():
    recipe = normalize_recipe({"ingredients": [
        {"name_en": "milk", "quantity": 12, "unit": "glass", "confidence": "high"}]})
    sanity.check_recipe(recipe)
    assert recipe["ingredients"][0]["confidence"] == "low"


def test_too_much_water_for_the_rice_is_flagged():
    recipe = normalize_recipe({"ingredients": [
        {"name_en": "rice", "quantity": 1, "unit": "glass", "metric_estimate": "200 ml", "confidence": "high"},
        {"name_en": "water", "quantity": 8, "unit": "glass", "metric_estimate": "1600 ml", "confidence": "high"},
    ]})
    sanity.check_recipe(recipe)
    items = by_name(recipe)
    assert items["water"]["confidence"] == "low"
    assert items["rice"]["confidence"] == "high"


def test_normal_amounts_are_not_flagged():
    recipe = normalize_recipe({"ingredients": [
        {"name_en": "rice", "quantity": 1, "unit": "glass", "metric_estimate": "200 ml", "confidence": "high"},
        {"name_en": "water", "quantity": 2, "unit": "glass", "metric_estimate": "400 ml", "confidence": "high"},
    ]})
    sanity.check_recipe(recipe)
    assert all(i["confidence"] == "high" for i in recipe["ingredients"])


def test_over_five_kilos_is_a_question_not_a_fact():
    transcript = "ஆறு கிலோ அரிசி போடவும்"
    recipe = sanity.check_recipe(fallback.extract(transcript), transcript)
    rice = by_name(recipe)["rice"]
    assert rice["metric_estimate"] == "6000 g"
    assert rice["confidence"] == "low"
    assert "over 5 kg" in rice["check_with_cook"]
    assert rice["check_with_cook"] in recipe["questions_for_cook"]


def test_over_five_litres_from_bedrock_is_flagged():
    # Bedrock writes its own metric text, so check its wording too.
    recipe = normalize_recipe({"ingredients": [
        {"name_en": "milk", "quantity": 6, "unit": "litre", "metric_estimate": "about 6 litres", "confidence": "high"},
        {"name_en": "oil", "quantity": 2.5, "unit": "kg", "metric_estimate": "2.5 kg", "confidence": "high"},
    ]})
    sanity.check_recipe(recipe)
    items = by_name(recipe)
    assert items["milk"]["confidence"] == "low" and "over 5 litres" in items["milk"]["check_with_cook"]
    assert items["oil"]["confidence"] == "high"     # 2.5 kg is fine


def test_exactly_five_kilos_is_not_flagged():
    recipe = normalize_recipe({"ingredients": [
        {"name_en": "rice", "quantity": 5, "unit": "kilo", "metric_estimate": "5000 g", "confidence": "high"}]})
    sanity.check_recipe(recipe)
    assert recipe["ingredients"][0]["confidence"] == "high"


def test_huge_amount_is_asked_about_only_once():
    recipe = normalize_recipe({"ingredients": [
        {"name_en": "milk", "quantity": 12, "unit": "glass", "metric_estimate": "2400 ml", "confidence": "high"},
        {"name_en": "sugar", "quantity": 30, "unit": "kilo", "metric_estimate": "30000 g", "confidence": "high"}]})
    sanity.check_recipe(recipe)
    sugar = by_name(recipe)["sugar"]
    assert sugar["confidence"] == "low"
    assert "over 5 kg" not in sugar["check_with_cook"]   # check 2 already asked


# ---------- recipe shape and storage ----------

def test_normalize_fills_missing_fields():
    recipe = normalize_recipe({"ingredients": [{"name_ta": "உப்பு", "confidence": "sure"}],
                               "steps": ["Boil"]})
    assert recipe["ingredients"][0]["confidence"] == "low"
    assert recipe["ingredients"][0]["check_with_cook"] is None
    assert recipe["steps"] == [{"step": 1, "en": "Boil", "ta": None}]
    assert recipe["servings_guess"] is None


def test_floats_become_decimal_for_dynamodb():
    assert to_dynamodb({"q": 1.5})["q"] == Decimal("1.5")


def test_bedrock_reply_json_is_found_inside_fences():
    reply = 'Here you go:\n```json\n{"title": "Tomato chutney", "ingredients": []}\n```'
    assert bedrock_agent._parse_json(reply)["title"] == "Tomato chutney"


# ---------- Dec 20: a tomato rice video (மல்லி read as jasmine, and more) ----------

# Part of the real transcript of a YouTube tomato rice recipe.
TOMATO_RICE = (
    "ஆயில்‌ல பட்டை, சோம்பு, வெங்காயம் போட்டு நல்லா வதக்கிவிட்டு இதோட இரண்டு பச்சை மிளகாய், "
    "ஒரு கைப்பிடி மல்லி புதினா சேர்த்து வதக்கிவிட்டு, இதோட ஒரு ஸ்பூன் இஞ்சி பூண்டு பேஸ்ட் "
    "சேர்த்து வதக்கிவிட்டு, ஒரு ஸ்பூன் மிளகாய்த்தூள், ஒரு ஸ்பூன் கரம் மசாலா, ஒரு ஸ்பூன் "
    "மல்லி தூள் சேர்த்து. ஒரு கப் அரிசிக்கு 1.34 கப் ஹாட் வாட்டர் ஆட் பண்ணிவிட்டு குளோஸ் பண்ணி."
)


def test_malli_is_coriander_in_a_recipe_not_jasmine():
    found = by_name(fallback.extract(TOMATO_RICE))
    assert "jasmine flowers" not in found
    assert found["coriander leaves"]["amount_said"] == "ஒரு கைப்பிடி"
    assert found["coriander powder"]["amount_said"] == "ஒரு ஸ்பூன்"


def test_jasmine_is_still_jasmine():
    assert measures.find_ingredient("மல்லிகை")[1]["name_en"] == "jasmine flowers"


def test_a_handful_after_the_chillies_belongs_to_the_next_ingredient():
    found = by_name(fallback.extract(TOMATO_RICE))
    assert found["green chilli"]["amount_said"] is None        # "இரண்டு" has no measure word
    assert found["chilli powder"]["amount_said"] == "ஒரு ஸ்பூன்"
    assert "chilli" not in found


def test_names_of_several_words_are_read_as_one_ingredient():
    found = by_name(fallback.extract(TOMATO_RICE))
    for name in ("ginger-garlic paste", "garam masala", "mint", "cinnamon", "fennel seeds"):
        assert name in found
    assert "ginger" not in found and "garlic" not in found


def test_hot_water_gets_its_own_amount_not_the_rice():
    found = by_name(fallback.extract(TOMATO_RICE))
    assert found["rice"]["amount_said"] == "ஒரு கப்"
    assert found["rice"]["check_with_cook"] is None
    assert found["water"]["metric_estimate"] == "268 ml"


def test_agent_step_that_turns_rice_into_curry_is_rejected():
    draft = "It is enough to make a tomato rice and eat it hot and tasty."
    ingredients = [{"name_en": "tomato"}, {"name_en": "rice"}]
    problem = bedrock_agent.check_step("A tasty tomato curry is enough.", draft, ingredients)
    assert "curry" in problem
    assert bedrock_agent.check_step("A hot, tasty tomato rice is enough.", draft, ingredients) is None


def test_agent_step_that_leaves_out_an_ingredient_is_rejected():
    draft = "Add the soaked rice and stir for 2 minutes."
    problem = bedrock_agent.check_step("Add it and stir for 2 minutes.", draft, [{"name_en": "rice"}])
    assert "rice" in problem


def test_agent_step_with_a_number_from_another_sentence_is_rejected():
    tamil = ("இப்போது 1/2 ஹோர் முன்னாடி ஊற வைத்த அரிசியை இதில் சேர்த்துவிட்டு 2 நிமிடம் "
             "நல்லா கிண்டிவிட்டு அதற்கு அப்புறமாக ஹாட் வாட்டர் ஆட் பண்ணிக்கொள்ளுங்கள்.")
    draft = "Now add the rice soaked 1/2 hour before, stir for 2 minutes and add hot water."
    ingredients = [{"name_en": "rice"}, {"name_en": "water"}]
    shifted = "For one cup of rice, add 1.34 cups of hot water and close the lid."
    assert bedrock_agent.check_step(shifted, draft, ingredients, tamil) is not None
    assert "1.34" in bedrock_agent.check_step("Add 1.34 cups of hot water to the rice.", draft, ingredients, tamil)
    right = "Add the rice soaked for 1/2 hour, stir for 2 minutes, then add hot water."
    assert bedrock_agent.check_step(right, draft, ingredients, tamil) is None


def test_spoken_tamil_numbers_count_as_said():
    tamil = "அதற்கு அப்புறமாக இரண்டு ஸ்பூன் தயிர் சேர்த்துவிட்டு ஒரு 5 மினிட்ஸ் விட்டுவிடுங்கள்."
    english = "Add 2 spoons of curd and leave it for 5 minutes."
    assert bedrock_agent.check_step(english, "Leave it for five minutes.", [{"name_en": "curd (yoghurt)"}], tamil) is None


def test_names_of_several_words_keep_their_space_on_the_card():
    found = by_name(fallback.extract(TOMATO_RICE))
    assert found["garam masala"]["name_ta"] == "கரம் மசாலா"
    assert found["ginger-garlic paste"]["name_ta"] == "இஞ்சி பூண்டு பேஸ்ட்"
