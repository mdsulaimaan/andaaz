# AI tools used in Andaaz

The hackathon writeup must list every AI tool used. Keep this file current.

## Used to build the project

| Tool | What it did |
|------|-------------|
| Claude Code (Anthropic) | Coding assistant: wrote and explained code, the SAM template and project docs. |

## Used inside the product

| Tool | What it does in Andaaz |
|------|------------------------|
| Amazon Transcribe | Turns the cook's Tamil voice note into Tamil text. |
| Amazon Translate | Translates the Tamil text into English. |
| Amazon Bedrock (`amazon.nova-lite-v1:0`, ap-southeast-2) | Reads the translated text and extracts the recipe, measurements and questions for unclear amounts. Optional: when `USE_BEDROCK=false`, a rule-based fallback extractor is used instead. |
