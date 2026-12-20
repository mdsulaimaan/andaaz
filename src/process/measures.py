"""Read data/measures.json and data/ingredients.json, and recognise Tamil
measure words, number words and ingredient words in a transcript.

Used by both extractors: the fallback extractor reads the words directly, and
the Bedrock agent's lookup_measure tool calls lookup().
"""

import json
import re
from functools import lru_cache
from pathlib import Path

# In Lambda, data/ is copied next to this file; locally src/process/data is a
# link to the project's data/ folder.
DATA_DIR = Path(__file__).resolve().parent / "data"

# Some measures are spoken as two words; join them before matching.
TWO_WORD_UNITS = {
    "டீ ஸ்பூன்": "டீஸ்பூன்",
    "டேபிள் ஸ்பூன்": "டேபிள்ஸ்பூன்",
}

# Punctuation to strip from the edges of each word.
_EDGE_PUNCTUATION = ".,!?;:\"'()[]-–—…"


@lru_cache(maxsize=None)
def load_measures():
    return json.loads((DATA_DIR / "measures.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def load_ingredients():
    return json.loads((DATA_DIR / "ingredients.json").read_text(encoding="utf-8"))["ingredients"]


@lru_cache(maxsize=None)
def _ingredient_phrases():
    """Ingredient names said as several words ("கரம் மசாலா"), longest first."""
    phrases = {w for entry in load_ingredients() for w in entry["words"] if " " in w}
    return sorted(phrases, key=len, reverse=True)


def tokenize(text):
    """Split Tamil text into words, with the punctuation stripped off.
    Measures and ingredient names of several words become one word first,
    so "ஒரு ஸ்பூன் கரம் மசாலா" reads as amount + one ingredient."""
    for two_words, one_word in TWO_WORD_UNITS.items():
        text = text.replace(two_words, one_word)
    for phrase in _ingredient_phrases():
        text = text.replace(phrase, phrase.replace(" ", ""))
    words = (w.strip(_EDGE_PUNCTUATION) for w in text.split())
    return [w for w in words if w]


def _longest_prefix_match(word, entries):
    """Return the entry whose word starts `word` (longest match wins), or None.
    Prefix matching lets "அரிசிக்கு" (for rice) match "அரிசி" (rice).
    Lower-casing lets "Kilo" match "kilo" (Tamil letters have no case)."""
    word = word.lower()
    best, best_len = None, 0
    for entry in entries:
        for w in entry["words"]:
            if word.startswith(w) and len(w) > best_len:
                best, best_len = entry, len(w)
    return best


def number_value(word):
    """'ஒன்றரை' -> 1.5, 'kaal' -> 0.25, '15' -> 15, 'அரிசி' -> None. Exact match
    only, so 'கால்' (quarter) doesn't fire inside a longer word."""
    word = word.lower()
    if re.fullmatch(r"\d+(\.\d+)?", word):
        value = float(word)
        return int(value) if value.is_integer() else value
    for entry in load_measures()["numbers"]:
        if word in entry["words"]:
            return entry["value"]
    return None


def find_unit(word):
    """'கிளாஸ்ல' -> the glass entry, 'kilo' -> the kilo entry, else None."""
    return _longest_prefix_match(word, load_measures()["units"])


def find_vague(word):
    """'கொஞ்சம்' -> {"meaning_en": "a little", ...}, else None."""
    return _longest_prefix_match(word, load_measures()["vague_amounts"])


def find_ingredient(word):
    """'அரிசிக்கு' -> (the matched Tamil word 'அரிசி', the entry), else (None, None)."""
    best_word, best_entry, best_len = None, None, 0
    for entry in load_ingredients():
        for name in entry["words"]:
            joined = name.replace(" ", "")   # several-word names were joined by tokenize()
            if word.startswith(joined) and len(joined) > best_len:
                # Give back the name as written ("கரம் மசாலா"), for the card.
                best_word, best_entry, best_len = name, entry, len(joined)
    return best_word, best_entry


def metric_text(quantity, unit_entry):
    """1.5 x glass(200 ml) -> '300 ml'; 0.25 x kilo(1000 g) -> '250 g'.
    None if either is unknown."""
    if quantity is None or unit_entry is None:
        return None
    amount = quantity * unit_entry["estimate"]
    amount = round(amount, 1)
    if float(amount).is_integer():
        amount = int(amount)
    return f"{amount} {unit_entry['metric_unit']}"


def lookup(unit_words, number_words):
    """For the Bedrock agent's tool: explain each unit word and number word."""
    units = []
    for word in unit_words or []:
        entry = find_unit(word)
        units.append({
            "word": word,
            "found": entry is not None,
            "unit_en": entry["unit_en"] if entry else None,
            "estimate": f"{entry['estimate']} {entry['metric_unit']}" if entry else None,
            "status": entry["status"] if entry else "unknown unit - ask the cook",
        })
    numbers = [{"word": w, "value": number_value(w)} for w in number_words or []]
    return {"units": units, "numbers": numbers}
