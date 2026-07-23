# Dependency Decisions

CLI UI Forge v0.3.0 keeps the second-brain core project-native.

## Selected Runtime Dependencies

None.

SQLite and FTS5 remain the mandatory baseline. This keeps the application offline-capable, installable without model downloads, and usable on machines that cannot build large ML stacks.

## Optional Future Adapters

- `asg017/sqlite-vec` is suitable as an optional vector index adapter. It is Apache-2.0 and fits the existing SQLite storage model, but it is not required for v0.3.0 because keyword and metadata retrieval must work everywhere.
- `qdrant/fastembed` is suitable as an optional local embedding backend. It is Apache-2.0 and CPU-oriented, but model download and local cache management require explicit user approval.
- `huggingface/sentence-transformers` is rejected as a mandatory dependency because it can pull heavier ML frameworks. Its model-fingerprint and offline-cache concerns informed the optional embedding policy.

## Rejected As Direct Dependencies

- `mem0ai/mem0`, `letta-ai/letta`, `langchain-ai/langmem`, and `langchain-ai/memory-agent` are full memory frameworks. Their concepts are useful, but adopting one would add broad behavior and dependency surface that CLI UI Forge does not need for project-native memory.
- `promptfoo/promptfoo` and `confident-ai/deepeval` are useful evaluation references. The core evaluator stays local and deterministic so promotion gates do not depend on external services.
- OpenTelemetry, OpenInference, and Phoenix are observability references. CLI UI Forge records internal structured traces and may export later, but no telemetry server is required.

## Copied Code

No third-party source files or snippets were copied.
