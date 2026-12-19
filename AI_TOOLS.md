# AI tools used in Andaaz

The hackathon writeup must list every AI tool used. Keep this file current.

## Used to build the project

| Tool | What it did |
|------|-------------|
| Claude Code (Anthropic) | Coding assistant: wrote and explained code, the SAM template, IAM policies and project docs. |

## Used to make the demo video

| Tool | What it did |
|------|-------------|
| Kokoro TTS (open source, run locally) | Read the English voiceover. |
| Whisper (OpenAI's open-source speech model, run locally) | Timed the voiceover words so on-screen captions land on the right word. |

## Used inside the product

| Tool | What it does in Andaaz |
|------|------------------------|
| Amazon Transcribe | Turns the cook's Tamil voice note (ta-IN) into Tamil text. |
| Amazon Translate | Fallback extractor: translates the Tamil steps (and unknown ingredient names) into English (source `ta`, target `en`). |
| Amazon Bedrock — Amazon Nova Lite (`amazon.nova-lite-v1:0`, ap-southeast-2, in-region) | Optional (`UseBedrock=true`), hybrid mode: rewrites each step in clear English from the cook's own Tamil sentence. It does NOT decide ingredients or amounts. A code check rejects any AI step that mentions an ingredient or a risky action (soak, drain, …) the cook didn't say. |
| Strands Agents SDK (`strands-agents`, open source) | The agent framework that runs Nova Lite, with one tool, `lookup_measure`, which reads our Tamil measures file. |

In both modes the ingredients and amounts come from a rule-based extractor
(Tamil measure and number words from `data/measures.json`), and sanity checks
flag unlikely amounts. We tried letting the model write the whole recipe
(Dec 17): it invented "soak" and "drain" steps and called chilli "pepper",
so the model now only writes the English wording of the steps.
