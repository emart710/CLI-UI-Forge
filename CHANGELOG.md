# Changelog

## 0.3.0a1 - 2026-07-23
- Prepared the first public experimental alpha release with CI, public project files, release audit artifacts, packaged built-in skills, and a wheel-installable `cli-ui-forge doctor` command.
- Added project-native Second Brain storage with event, episodic, semantic, feedback, evaluation, retrieval-log, tombstone, snapshot, and skill-version tables.
- Added SQLite migration tests that preserve v0.2.0 data and use FTS5/metadata retrieval as the mandatory local baseline.
- Added deterministic reflection, candidate lesson storage, local evaluation records, promotion gates, rollback snapshots, export/import, and FTS rebuild controls.
- Added 18 built-in Agent Skills with `SKILL.md` and `skill.json` manifests, validation, enable/disable state, recommendations, and script-execution protections.
- Added Second Brain UI pages, local API endpoints, CLI `brain` and `skills` commands, Local Guide memory retrieval, and expanded doctor reporting.
- Added research provenance and dependency decisions for memory frameworks, skill ecosystems, vector search, embeddings, evaluation, and observability references.
- Added the first Repo-to-App Studio slice with safe import parsing, deterministic Repo X-Ray reports, App Capability Schema generation, three UI blueprints, runnable generated source exports with safe command execution proof, App Library storage, audit events, API endpoints, and CLI `import`/`apps` commands.
- Explicitly deferred remote cloning, package-manager installation, imported-code execution, Tauri packaging, generated Studio app installation, desktop shortcuts, the 5,000-app corpus, and the 20-node evaluation pipeline.

## 0.2.0
- Added the Local Guide assistant panel with CLI UI Forge, analyzed-app, form, error, and documentation modes.
- Added local Ollama detection, model listing, loopback URL enforcement, response validation, timeout/error handling, and deterministic fallback explanations.
- Added Local AI settings, privacy-safe audit events, opt-in assistant history, and generated-app guide packaging modes.
- Added prompt-injection isolation, context limits, secret redaction before model use, and evidence references for "Why this answer?".
- Expanded doctor checks, documentation, tests, and release artifacts for the optional local AI workflow.

## 0.1.0
- Initial local-first CLI-to-GUI wrapper implementation.
- Deterministic help parsing and generated local web UI.
- Desktop launcher and install script support.
- Added storage, classification, and redaction helpers for release readiness.
