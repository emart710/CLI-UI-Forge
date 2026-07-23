# Roadmap

CLI UI Forge v0.3.0 Alpha 1 is an experimental public preview. It is useful today for local CLI wrapping, optional local explanations, Second Brain inspection, and the first safe Repo-to-App Studio vertical slice.

## Alpha 1

- Stabilize the public release surface.
- Keep source intake, Repo X-Ray, capability schemas, blueprints, generated source export, and safe generated inspection commands local and reviewable.
- Preserve the existing CLI-to-wrapper workflow and optional Ollama Local Guide.
- Keep generated Studio app installation and desktop shortcuts out of scope.

## Beta Milestone

- Harden package installation and wheel data handling across Linux and macOS.
- Add richer public examples and screenshot refresh automation.
- Add signed release provenance and dependency review automation.
- Improve Studio project lifecycle controls, export metadata, and migration coverage.
- Decide which Windows workflows are supportable and add honest CI coverage.

## Later Milestones

- Remote repository cloning behind explicit approval gates.
- Package-manager installation plans behind explicit approval gates.
- Imported-code execution only inside reviewed sandbox boundaries.
- Tauri or equivalent packaging after generated app safety and lifecycle controls mature.
- 50-app, 5,000-app, and 20-node evaluation efforts after the alpha surface is stable.

## Out Of Scope For Alpha 1

- Complete Repo-to-App Studio automation.
- Automatic generated-app installation.
- Automatic generated-app desktop shortcuts.
- Cross-platform generated-app installers.
- 5,000-app corpus execution.
- 20-node evaluation pipeline.
