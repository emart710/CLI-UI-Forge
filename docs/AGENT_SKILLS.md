# Agent Skills

CLI UI Forge includes a first-class skills subsystem compatible with Agent Skills folder conventions.

Each skill lives under `skills/<skill-id>/` with:

- `SKILL.md`
- `skill.json`
- optional `tests/`, `references/`, `scripts/`, and `fixtures/`

The built-in skills describe existing CLI UI Forge capabilities. They route, version, test, and explain capabilities rather than wrapping every function in new abstraction.

Enabling a skill records state and recommendation eligibility. It does not execute scripts.
