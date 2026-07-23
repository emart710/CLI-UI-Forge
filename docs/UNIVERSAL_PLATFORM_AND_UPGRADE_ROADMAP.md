# CLI UI Forge Universal Platform and Upgrade Roadmap

CLI UI Forge is moving toward a connected Repo-to-App Studio family without weakening its local-first defaults. This roadmap records the intended platform architecture, honest support labels, and upgrade sequence. It is a planning and architecture contract, not a claim that every platform is already supported.

## Support Labels

- `SUPPORTED`: implemented and proven on the named platform.
- `PARTIALLY SUPPORTED`: implemented in a limited form with explicit gaps.
- `COMPANION ONLY`: usable only through an approved full-builder host.
- `NOT TESTED`: designed but not yet proven in CI or on real hardware.
- `UNSUPPORTED`: intentionally unavailable in the current release.

No platform may be labeled supported without CI evidence and at least one real-device or real-machine smoke where the milestone requires it.

## Product Family

- CLI UI Forge Core
- macOS Full Builder
- Windows Full Builder
- Linux Full Builder
- Browser/PWA Companion
- iPhone Companion
- iPad Companion
- Android Companion
- Samsung/DeX Companion
- Optional Android Local-Lite Mode

Full builders may scan local repositories, use Git, create processes, run sandboxed builds, use local LLMs, package apps, and request desktop integration after explicit approval. Companion platforms browse projects, review Repo X-Ray packets, edit blueprints, approve or cancel work, view logs, inspect test results, use Second Brain, and preview generated UIs through a paired full-builder host.

## Foundation Architecture

The first milestone creates `cli_ui_forge/platforms/` with explicit adapters for:

- paths
- application data directories
- temporary directories
- process creation
- process-tree cancellation
- file permissions
- opening URLs
- desktop shortcuts
- installer behavior
- secret storage
- notifications
- network discovery
- firewall guidance
- code signing
- package formats

Operating-system capability checks should live behind these adapters rather than being scattered through unrelated modules.

## Capability Manifest

Every Studio project and generated app receives a versioned `platform_capability_manifest` with:

- required capabilities such as subprocess, Git, repository scan, network, filesystem read/write, elevated privilege, long-running process, and desktop integration
- target decisions for macOS, Windows, Linux, iOS, iPadOS, Android, and Android local-lite
- reasons explaining companion-hosted, full-local, PWA, local-lite, unsupported, or untested decisions

The manifest must never silently remove unsupported capabilities. If a target cannot satisfy a requirement, the manifest records why.

## Milestone Order

1. `feat/universal-platform-foundation-v1`: platform adapters, doctor platform report, and generated app capability manifests.
2. `feat/windows-support-v1`: Windows CI and real-machine smoke before support claims.
3. `feat/mobile-pwa-companion-v1`: responsive PWA shell and mobile/tablet layouts.
4. `feat/secure-device-pairing-v1`: short-lived local pairing with scoped permissions and revocation.
5. `feat/tauri-desktop-packaging-v1`: reviewable desktop packaging with provenance and SBOMs.
6. `feat/build-sandbox-v1`: sandbox providers for untrusted builds.
7. `feat/approved-remote-build-v1`: approval-gated remote repository build flow.
8. `feat/visual-builder-v1`: declarative visual builder with previews and accessibility review.
9. `feat/local-model-manager-v1`: local model discovery, health, routing, and policy.
10. `feat/skill-source-execution-gates-v1`: complete skill source lifecycle with executable skills disabled by default.
11. `feat/reference-corpus-50-v1`: verified 50-app corpus before scale.
12. `feat/review-pipeline-20-node-v1`: independent structured reviewer pipeline.
13. `feat/cross-device-brain-sync-v1`: optional encrypted user-owned sync, disabled by default.
14. `feat/reference-corpus-scale-v1`: staged corpus growth toward 5,000 apps.

Each milestone starts from verified `origin/main`, uses an isolated worktree, preserves existing local data, runs focused and full tests, builds the package, checks migrations, scans for secrets/provenance issues, opens a draft PR, waits for CI, and merges only after final review.

## Current Foundation Boundaries

- Loopback remains the default server binding.
- LAN pairing and network discovery remain unavailable until a pairing milestone.
- Mobile and tablet targets are companion-hosted when subprocess, repository, Git, filesystem-write, long-running, elevated, or desktop capabilities are required.
- Android local-lite remains unsupported until explicit device capability, storage permission, and packaged-command gates exist.
- Windows is a full-builder target but remains `NOT TESTED` until Windows CI and real-machine proof pass.
- Desktop packaging, code signing, notifications, strong sandboxing, and remote build flows remain later milestones.
