# Repo X-Ray

Repo X-Ray is the deterministic analysis step that runs before any AI-assisted app generation.

The first implementation inspects local files only and detects:

- Languages by extension.
- Framework markers for common Python and web stacks.
- Package-manager markers such as `pyproject.toml`, `requirements.txt`, `package.json`, `Cargo.toml`, `go.mod`, `Gemfile`, and `composer.json`.
- Python entrypoints and `argparse.add_argument` definitions by AST.
- Documentation, tests, configuration files, existing UI files, license files, and risky source patterns.

Repo X-Ray deliberately avoids executing imported programs. Remote repositories and install commands receive a parsed report that explains which approvals are still required before clone, install, help probing, sandbox execution, or network access.

Tree-sitter, Git-aware repo maps, richer API/OpenAPI parsing, and optional similar-app research can extend this pipeline later. The fallback remains deterministic static inspection plus a generated safe inspection command, so clean local environments and CI can still analyze projects and prove a runnable app path without executing imported code.
