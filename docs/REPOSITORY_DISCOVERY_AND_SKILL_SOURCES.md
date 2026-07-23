# Repository Discovery and Skill Sources

CLI UI Forge can opt into local repository discovery from the home page or Settings.
Discovery is local-first and bounded to common project folders or user-added roots.

The scanner:

- does not scan the whole filesystem by default
- skips hidden folders, symlinks, dependency caches, build output, network/removable-drive style roots, and sensitive home folders by default
- uses read-only Git commands with `shell=False`, `GIT_TERMINAL_PROMPT=0`, and `GIT_OPTIONAL_LOCKS=0`
- never runs repository code, package installs, hooks, pull, fetch, or submodule updates
- stores paths, fingerprints, summaries, worktrees, remotes, and approved intelligence packets, not full source files

Online repository intelligence is separate from local discovery. GitHub lookup requires an explicit approved research action and uses remote metadata only. Local source code is not uploaded.

Skill Sources are managed under Settings -> AI and Skills. Adding a source records metadata only. GitHub skill sources must be inspected, pinned to a commit, quarantined after download approval, reviewed, approved for retrieval, and then enabled. Enabling a source does not grant terminal permission or execute scripts.

Terminal recipes are stored as data. Unsafe shell features such as `sudo`, pipes, redirects, chained commands, command substitution, and destructive commands are rejected or held for elevated review. Saved recipes are never run silently.
