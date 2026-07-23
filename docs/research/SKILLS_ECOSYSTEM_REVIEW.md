# Skills Ecosystem Review

CLI UI Forge adopts the Agent Skills folder shape without copying third-party code.

## Compatible Concepts

- `SKILL.md` with YAML frontmatter provides concise discoverability.
- `skill.json` adds project-specific metadata such as trust level, permissions, license, capabilities, and evaluation score.
- Skills should be testable and versioned.
- Skills can route existing behavior without wrapping every production function.

## Project Rules

- A skill is metadata and instruction until approved.
- Enabling a skill never executes scripts.
- Candidate skills can be validated, tested, rejected, quarantined, or promoted.
- Content hashes protect against unnoticed edits.
- Skills with `execute_without_approval` are invalid.
- Skills with missing licenses or mismatched IDs are invalid.

## Initial Built-Ins

v0.3.0 includes built-in skill manifests for analysis, parser fallback, widget selection, command arrays, failure diagnosis, redaction, prompt-injection review, generated-app verification, installer review, launcher validation, license review, release verification, memory poisoning review, schema-correction learning, and Local Guide evidence grounding.
