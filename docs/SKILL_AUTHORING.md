# Skill Authoring

Minimum `SKILL.md`:

```yaml
---
name: example-skill
description: Explain exactly what the skill helps CLI UI Forge do.
---
```

Minimum `skill.json`:

```json
{
  "skill_id": "example-skill",
  "name": "example-skill",
  "version": "0.1.0",
  "status": "candidate",
  "license": "MIT",
  "trust_level": "deterministically_observed",
  "permissions": []
}
```

Skill IDs must match their directory names. Licenses must be explicit. Permissions must be narrow and reviewable.
