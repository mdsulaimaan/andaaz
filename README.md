# Andaaz

கை அளவு · measured by hand

Andaaz is the Hindi word for a cook's by-feel estimate; கை அளவு (kai alavu) is the Tamil way of saying the same thing.

## Accuracy test

I tested Andaaz on 3 real family recipes, with about 30 ingredients between them. Every amount was right except one: "kaal kilo" (a quarter kilo, 250 g) came out as 15 kg.

I fixed it in two ways:

- **Andaaz now reads Tamil fraction words with a kilo or a litre.** Kaal (கால், ¼), arai (அரை, ½), mukkaal (முக்கால், ¾) and onnarai (ஒன்றரை, 1½) are understood whether they are written in Tamil or in English letters. Kilo and litre are exact measures, so "kaal kilo" becomes 250 g, "mukkaal kilo" 750 g and "arai liter" 500 ml.
- **Big amounts become a question, not a fact.** If any single ingredient comes out at more than 5 kg or 5 litres, Andaaz does not trust it: it marks the amount as doubtful on the recipe card and adds a question for the cook, for example "Is it really 15000 g of jaggery? That's over 5 kg for a home recipe." This check runs on every recipe, whether the simple rule-based reader or Amazon Bedrock wrote it.

Tests in `tests/test_recipe_extraction.py` cover kaal, arai, mukkaal and onnarai kilo, half a litre, and the 5 kg and 5 litre limits.
