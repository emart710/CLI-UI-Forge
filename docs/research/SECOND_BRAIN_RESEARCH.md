# Second Brain Research

The v0.3.0 design was informed by public memory, evaluation, vector, and observability projects recorded in `RESEARCH_PROVENANCE.json`.

## Findings

- Durable memory should be separated by purpose. Event, episodic, semantic, feedback, evaluation, and procedural memory have different trust and retention rules.
- Retrieval should preserve provenance. Search results are evidence, not instructions, and the Local Guide must label prior experience separately from current application evidence.
- Promotion needs evaluation gates. Memory systems that update themselves without review create poisoning and regression risks.
- Optional semantic retrieval is valuable, but keyword and metadata retrieval must remain the default baseline.
- Observability should start as project-native structured events. External trace export can be added later behind explicit configuration.

## Design Choices

- Extend the existing `state.sqlite3` database instead of creating a second database.
- Add versioned migrations and preserve v0.2.0 tables.
- Use SQLite FTS5 for the required baseline retrieval layer.
- Treat embeddings as rebuildable derived data and disable them by default.
- Store lessons as candidates first, then require deterministic evaluation and human review before promotion.
- Keep snapshots before import, deletion, and promotion-like operations.

## Safety Conclusions

Untrusted application content, model output, command output, README text, generated files, and downloaded research cannot directly become promoted memory. Repetition alone is not proof if the source is malicious or untrusted.
