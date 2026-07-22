# Local AI Guide

CLI UI Forge 0.2.0 adds a **Local Guide** panel to the main app and to guide-enabled generated wrappers.

## What It Can Do

- Explain how to use CLI UI Forge itself.
- Explain an analyzed command using schema fields and captured help output.
- Identify required and optional fields.
- Explain the current command preview.
- Provide beginner, standard, or technical explanations.
- Explain failed runs using command arguments, exit code, stderr/stdout when settings allow it, working directory, and target metadata.
- Summarize matching local documentation excerpts.

## What It Cannot Do

- It cannot execute commands.
- It cannot approve a run.
- It cannot silently change form values or schemas.
- It cannot install Ollama or download a model.
- It cannot guarantee perfect understanding of every CLI.
- It does not use OpenAI, Anthropic, Gemini, or other cloud APIs.

## Response Sources

Every answer is labeled:

- **Local AI explanation** means the answer came from Ollama running on the configured local endpoint.
- **Built-in deterministic explanation** means the built-in guide answered from templates and local metadata.

CLI UI Forge uses deterministic fallback when Ollama is unavailable, disabled, missing the selected model, times out, returns invalid JSON, or returns a response that fails validation.

## Evidence Grounding

The guide builds bounded context from:

- Application schema
- Captured `--help` or `-h` output
- Detected framework
- Safety warnings
- Local README/docs excerpts
- Current form values
- Command preview
- Last execution result when available

The **Why this answer?** section shows concise evidence references. It does not expose hidden chain-of-thought.

## Settings

Open **Local AI settings** to configure:

- Enable local AI
- Ollama base URL
- Selected model
- Request timeout
- Maximum response tokens
- Explanation level
- Assistant history
- Command-output inclusion
- Local README/docs inclusion
- Schema evidence inclusion
- Generated-app assistant
- Deterministic preference for simple questions

Safe defaults keep command output and history off. Non-loopback Ollama URLs are rejected unless explicitly approved.

## Generated Apps

Generated wrappers can be packaged with:

- **Guide enabled**, which includes deterministic fallback and optional Ollama support.
- **Guide disabled**, which hides the Local Guide panel.

Generated apps read shared Local AI settings from `~/.local/share/cli-ui-forge/local_ai_settings.json` when present. They do not package model files.
