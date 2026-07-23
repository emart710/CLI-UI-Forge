# App Library

The App Library stores Repo-to-App Studio imports and generated runnable source exports in the local SQLite database and user data directory.

Each project record contains:

- Project ID, name, status, timestamps, and generated source directory.
- Immutable intake snapshot with original source, normalized source, fingerprint, trust status, warnings, approvals, license status, commit SHA, file count, and language summary.
- Repo X-Ray report.
- App Capability Schema.
- Three blueprint proposals.
- Build report with generated files, isolation level, executed safe command arrays, captured stdout/stderr/exit status, tests, security findings, license findings, and install blockers.
- Studio audit events.

The App Library also records a Second Brain episode and event for each import so future analysis, feedback, candidate lessons, and reviewed promotion can reuse successful patterns. Stored projects are local-first and do not publish, install, overwrite, or run imported software automatically.
