# Security Model

CLI UI Forge is designed to keep local execution safe by default.

## Reporting Vulnerabilities Privately

Please do not open a public issue for a vulnerability.

Use GitHub's private vulnerability reporting flow for this repository:

```text
https://github.com/emart710/CLI-UI-Forge/security/advisories/new
```

If that link is unavailable, open a public issue titled `Security contact request` without exploit details, secrets, logs, or reproduction steps. A maintainer will arrange a private channel.

Include the affected version, operating system, impact, and sanitized reproduction details. Do not include real tokens, private keys, passwords, or third-party confidential data.

## Current Boundaries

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
- Second Brain entries are redacted before storage, scoped by project/application where applicable, and labeled with trust levels.
- Untrusted application content and model-inferred lessons cannot become promoted semantic memory without evidence, evaluation, and human approval.
- Rejected and quarantined memories remain traceable but are excluded from normal retrieval.
- Agent Skills use validated `SKILL.md` and `skill.json` metadata. Enabling a skill records state; it does not execute scripts or grant implicit command permissions.
- Memory export/import, snapshots, FTS rebuilds, feedback changes, candidate promotion, and skill enable/disable operations are local, CSRF-protected, and audited.
- Repo-to-App Studio Alpha 1 does not clone remote repositories, install unknown packages, execute imported applications, install generated Studio apps, or create generated Studio desktop shortcuts.

See [docs/AI_THREAT_MODEL.md](docs/AI_THREAT_MODEL.md) for the Local Guide threat model.
See [docs/MEMORY_POISONING_THREAT_MODEL.md](docs/MEMORY_POISONING_THREAT_MODEL.md) and [docs/SKILL_SECURITY.md](docs/SKILL_SECURITY.md) for the v0.3.0 memory and skills threat models.
