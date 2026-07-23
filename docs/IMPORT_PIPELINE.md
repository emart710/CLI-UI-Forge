# Repo-to-App Import Pipeline

Repo-to-App Studio starts every source as an intake record, not as executable code.

Supported first-slice inputs:

- Public GitHub, GitLab, or Git repository URLs, parsed without cloning.
- Local Git repositories and folders, inspected with deterministic file scanners.
- Executable paths and Python, Node, or shell scripts, recorded without help probing.
- Package-manager install commands such as `pipx install tool`, `npm install -g tool`, `cargo install tool`, `go install module@version`, `apt install package`, and `brew install package`.
- Archives, OpenAPI files, API URLs, installed command names, and unsupported inputs with explicit warnings.

The intake parser rejects shell control syntax, command chaining, redirection, command substitution, privileged wrappers, and `curl | sh` style bootstrap commands. Installation commands are parsed into package manager, package, version, flags, network need, expected install location, host modification risk, warnings, and approval requirements.

The current vertical slice does not clone remote sources, install packages, probe `--help`, run imported code, open network access, or package a desktop installer. It does generate and smoke-run a safe local inspection command using argument arrays, `shell=False`, a controlled working directory, temporary HOME, timeout, output limits, and captured stdout/stderr/exit status. Host app installation remains a future explicit approval gate.
