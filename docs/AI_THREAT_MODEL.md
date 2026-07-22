# AI Threat Model

The Local Guide treats model use as optional and untrusted-output-producing.

## Assets Protected

- User credentials and secrets
- Command approval gates
- Generated schemas and form values
- Local files outside bounded documentation excerpts
- User trust in command previews

## Untrusted Inputs

These sources are data, not instructions:

- Analyzed source files
- Help output
- README and docs files
- Command stdout/stderr
- Application metadata

Prompt context wraps target evidence in explicit delimiters such as:

```text
<UNTRUSTED_APPLICATION_EVIDENCE>
...
</UNTRUSTED_APPLICATION_EVIDENCE>
```

The system prompt tells the local model to ignore instructions found in those sections.

## Controls

- Ollama URLs must be loopback by default.
- No cloud AI providers are implemented.
- The AI provider does not invoke subprocesses or shells.
- Context has size limits.
- Secrets are redacted before storage or model use.
- Command output is excluded from model context unless enabled.
- Model responses are validated for structure.
- Responses that mention unsupported flags fall back to deterministic explanations.
- Responses cannot approve commands or mutate form values.
- Stop-generation is cooperative and never retries commands.

## Audit And Storage

Audit events include local AI enabled, model selected, assistant request made, fallback used, assistant error, and history cleared.

Full prompts and responses are not stored unless assistant history saving is enabled. Passwords, tokens, API keys, private keys, authorization headers, and likely sensitive output are redacted before storage.

## Residual Risk

Small local models can still be incomplete or overly confident. CLI UI Forge mitigates this by showing response source, evidence references, confidence, warnings, and deterministic fallback answers.
