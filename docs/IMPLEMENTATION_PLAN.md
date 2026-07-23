# Implementation Plan

## Current Repository State
- CLI UI Forge is a compact stdlib-based local web app.
- The core engine contains deterministic analysis, help parsing, app generation, storage, safety classification, and release helpers.
- Version 0.2.0 adds the Local Guide assistant without adding cloud AI dependencies.
- Version 0.3.0 adds a project-native Second Brain and Agent Skills layer on a feature branch. It learns through evidence, retrieval, evaluated candidates, and reviewed promotion, not through uncontrolled self-modification.

## Architecture
- Core engine: target resolution, help capture, schema construction, execution safety, storage, and generated-app packaging.
- Local Guide: bounded context builder, Ollama client, prompt construction, response validation, deterministic fallback, settings, audit, and optional history.
- Second Brain: versioned SQLite migrations, event/episode/fact/feedback/candidate/evaluation/snapshot/skill tables, FTS5 retrieval, export/import, tombstones, snapshots, and local observability events.
- Agent Skills: repository-native skill directories with `SKILL.md`, `skill.json`, validation, recommendations, enable/disable state, trust levels, permissions, and evaluation metadata.
- UI shell: main local web interface plus generated browser UIs for wrapped commands.
- Packaging: install/uninstall scripts, portable launcher helpers, desktop-entry generation, and release archives.
- Verification: pytest, Ruff, mypy, fake-Ollama tests, prompt-injection tests, fallback tests, and generated-app guide packaging tests.

## Local Guide Milestones
1. Detect Ollama executable/service/model state while keeping deterministic behavior available.
2. Build bounded, redacted context from schema fields, help output, docs, form values, command previews, and execution results.
3. Wrap untrusted target evidence in explicit delimiters and reject external Ollama endpoints unless approved.
4. Validate model responses and fall back on deterministic explanations when the model is unavailable, slow, invalid, or unsafe.
5. Provide evidence references in the UI without exposing hidden reasoning.
6. Package generated apps with Guide enabled or Guide disabled modes.
7. Rebuild v0.2.0 archives after tests, Ruff, mypy, and `run.py --help` pass.

## Second Brain Milestones
1. Preserve existing v0.2.0 data while adding versioned memory migrations.
2. Capture redacted immutable events and completed episodes for analysis and generation workflows.
3. Retrieve related experience through SQLite metadata and FTS5, with semantic/vector adapters optional and disabled by default.
4. Extract deterministic lesson candidates from repeated evidence and keep model assistance proposal-only.
5. Evaluate candidates against deterministic gates before review and promotion.
6. Version built-in Agent Skills without executing skill scripts.
7. Expose overview, search, timeline, patterns, skills, candidates, feedback, and recovery controls in the local UI plus CLI/API access.
8. Keep snapshots and rollback available before promotion, import, and deletion operations.

## Risks
- Small local models may produce incomplete explanations, so deterministic fallback and response validation stay active.
- Help output and README files can contain prompt injection, so they are treated as untrusted evidence.
- Command output can be sensitive, so it is excluded from assistant context by default.
- Generated apps cannot include large model files and rely on the user's existing Ollama installation when local AI is desired.
- Repeated malicious target examples can look like patterns, so trust levels, redaction, project scoping, evaluation gates, quarantine, and user review are mandatory before promotion.
- Optional vector and embedding backends can improve recall later, but keyword and metadata retrieval remain the required offline baseline.
