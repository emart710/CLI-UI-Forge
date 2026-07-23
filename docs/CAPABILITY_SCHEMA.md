# App Capability Schema

Repo-to-App Studio normalizes imported projects into an `AppCapabilitySchema`. The schema is the contract between analysis, blueprints, generated runnable source, tests, command adapters, packaging, and future rebuilds.

The current schema includes:

- `schema_version`
- `project_id`
- `commands`
- `subcommands`
- `file_inputs`
- `outputs`
- `environment_variables`
- `services`
- `permissions`
- `progress_patterns`
- `error_patterns`
- `risks`

Each command records an id, display name, description, argument list, base command binding when safely known, long-running/destructive flags, and whether it is safe to probe. The schema stores data only; it does not contain executable code.

Generated UI source binds to this schema by showing mapped commands, expected controls, required approvals, output expectations, safe execution results, and install blockers. A standalone validator enforces schema version, command ids, argument types, choices, flags, and safe-to-probe constraints before build. Future versions can migrate the schema forward without rewriting stored project history.
