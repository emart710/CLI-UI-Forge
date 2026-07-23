# Second Brain

CLI UI Forge v0.3.0 adds a project-native second brain. It learns by capturing evidence, retrieving related experience, proposing candidate lessons, evaluating them, and requiring review before promotion.

It does not train model weights, execute model-generated commands, modify production source automatically, or merge its own changes.

## Learning Cycle

Capture -> redact and normalize -> store immutable evidence -> retrieve related experiences -> extract candidates -> evaluate against baseline -> review -> promote, reject, quarantine, revise, or roll back.

Every step is inspectable through the UI, API, CLI, and SQLite records.

## Default Privacy

- Second brain: enabled
- Semantic embeddings: disabled
- Raw command output: not stored by default
- Assistant conversations: not stored by default
- Secrets: redacted or rejected
- Cross-project learning: disabled until explicitly configured
- Skill installation and promotion: manual
