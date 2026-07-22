# Security Model

CLI UI Forge is designed to keep local execution safe by default.

- Commands are previewed before execution and require explicit approval.
- The generated wrapper uses subprocess with shell=False and never evaluates shell text.
- The local web interface binds only to 127.0.0.1.
- Likely secrets in logs or output are redacted.
- The tool does not install unknown dependencies or bypass target authorization checks.
- The Local Guide only talks to a configured Ollama endpoint, and loopback URLs are enforced by default.
- Cloud AI providers are not configured or used.
- Assistant context is bounded and redacted before it reaches the local model.
- Help output, README files, documentation, analyzed source text, and command output are wrapped as untrusted evidence and cannot override system instructions.
- Assistant responses cannot execute commands, approve runs, or silently mutate schemas/form values.
- Audit events record assistant activity without storing full prompts or responses unless history saving is explicitly enabled.

See [docs/AI_THREAT_MODEL.md](docs/AI_THREAT_MODEL.md) for the Local Guide threat model.
