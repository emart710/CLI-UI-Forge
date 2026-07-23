# Memory Backup And Recovery

Snapshots are deterministic recovery points stored beside the user data database.

CLI UI Forge creates snapshots before import, project deletion, and reviewed promotion-like workflows.

Snapshots include:

- Database copy
- Schema version
- Active skill versions
- Configuration
- Integrity hash

Model files are not included. Restore copies the selected snapshot back over the active database and reruns migrations.
