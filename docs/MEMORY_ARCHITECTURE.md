# Memory Architecture

The second brain extends the existing `state.sqlite3` database.

## Memory Classes

- Event memory: append-only facts such as analysis, generation, feedback, evaluation, and promotion events.
- Episodic memory: complete experiences for one analyzed or generated application version.
- Semantic memory: generalized lessons promoted from evaluated candidates.
- Procedural memory: versioned Agent Skills and usage records.
- Feedback memory: explicit user feedback only.
- Evaluation memory: deterministic benchmark and regression results.

## Storage

Migrations create `memory_events`, `memory_episodes`, `memory_artifacts`, `memory_facts`, `memory_feedback`, `memory_candidates`, `memory_evaluations`, `memory_skill_versions`, `memory_retrieval_log`, `memory_tombstones`, and `memory_snapshots`.

SQLite foreign keys are enabled for every brain connection. Existing v0.2.0 tables remain intact.

## Retrieval

The mandatory baseline combines SQLite metadata filters with FTS5 keyword search. Optional semantic retrieval can be added later through rebuildable embeddings.
