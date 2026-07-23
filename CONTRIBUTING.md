# Contributing

1. Create a virtual environment and install the development tools.
2. Run the test suite with pytest.
3. Keep changes small and focused.
4. Add or update tests when behavior changes.
5. For Second Brain changes, preserve v0.2.0 SQLite data, keep migrations versioned, and prove project isolation, redaction, export/import, and snapshot restore.
6. For Agent Skill changes, update `SKILL.md` and `skill.json`, keep permissions explicit, validate hashes when used, and never rely on skill scripts executing without approval.
7. For learning or promotion changes, store evidence and evaluations separately; model output may propose candidates but must not promote itself.
