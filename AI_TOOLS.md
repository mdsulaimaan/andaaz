# AI tools used in Andaaz

The hackathon writeup must list every AI tool used. Keep this file current.

## Used to build the project

| Tool | What it did |
|------|-------------|
| Claude Code (Anthropic) | Coding assistant: wrote and explained code, the SAM template, IAM policies and project docs. |

## Used inside the product

| Tool | What it does in Andaaz |
|------|------------------------|
| Amazon Transcribe | Turns the cook's Tamil voice note (ta-IN) into Tamil text. |
| Amazon Translate | Fallback extractor: translates the Tamil steps (and unknown ingredient names) into English (source `ta`, target `en`). |
| Amazon Bedrock — Amazon Nova Lite (`amazon.nova-lite-v1:0`, ap-southeast-2, in-region) | Optional (`UseBedrock=true`): reads the transcript and writes the structured recipe, keeping the cook's own words and asking questions where amounts are unclear. |
| Strands Agents SDK (`strands-agents`, open source) | The agent framework that runs Nova Lite with one tool, `lookup_measure`, which reads our Tamil measures file. |

When `UseBedrock=false` (the default for now) no AI model writes the recipe:
a rule-based extractor matches Tamil measure and number words from
`data/measures.json`, and simple sanity checks flag unlikely amounts.
