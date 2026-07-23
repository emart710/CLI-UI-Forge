from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from .migrations import run_migrations
from .repository import BrainRepository
from .provenance import stable_json

FRONTMATTER = re.compile(r"^---\n(?P<body>.*?)\n---", re.S)
SAFE_SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,80}$")


@dataclass
class SkillRecord:
    skill_id: str
    name: str
    description: str
    version: str
    status: str
    trust_level: str
    license: str
    permissions: list[str]
    supported_frameworks: list[str]
    content_hash: str
    path: str
    enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "status": self.status,
            "trust_level": self.trust_level,
            "license": self.license,
            "permissions": self.permissions,
            "supported_frameworks": self.supported_frameworks,
            "content_hash": self.content_hash,
            "path": self.path,
            "enabled": self.enabled,
        }


class SkillRegistry:
    def __init__(self, skills_root: Path, repository: BrainRepository | None = None) -> None:
        self.skills_root = skills_root.expanduser().resolve()
        self.repository = repository

    def list_skills(self) -> list[SkillRecord]:
        skills = []
        if not self.skills_root.exists():
            return []
        for path in sorted(item for item in self.skills_root.iterdir() if item.is_dir()):
            try:
                skills.append(self.load_skill(path.name))
            except ValueError:
                continue
        return skills

    def invalid_skills(self) -> list[dict[str, str]]:
        if not self.skills_root.exists():
            return []
        invalid = []
        for path in sorted(item for item in self.skills_root.iterdir() if item.is_dir()):
            try:
                self.load_skill(path.name)
            except ValueError as exc:
                invalid.append({"skill_id": path.name, "error": str(exc)})
        return invalid

    def load_skill(self, skill_id: str) -> SkillRecord:
        if not SAFE_SKILL_NAME.match(skill_id):
            raise ValueError("Invalid skill id.")
        skill_dir = (self.skills_root / skill_id).resolve()
        if not _within(skill_dir, self.skills_root) or not skill_dir.is_dir():
            raise ValueError("Skill not found.")
        skill_md = skill_dir / "SKILL.md"
        manifest_path = skill_dir / "skill.json"
        if not skill_md.is_file() or not manifest_path.is_file():
            raise ValueError("Skill requires SKILL.md and skill.json.")
        frontmatter = _parse_frontmatter(skill_md.read_text("utf-8"))
        manifest = json.loads(manifest_path.read_text("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("skill.json must contain an object.")
        name = str(frontmatter.get("name") or manifest.get("name") or skill_id)
        if name != skill_id:
            raise ValueError("Skill name must match directory id.")
        description = str(frontmatter.get("description") or manifest.get("description") or "")
        if not description:
            raise ValueError("Skill description is required.")
        permissions = [str(item) for item in manifest.get("permissions", []) if isinstance(item, str)]
        if "execute_without_approval" in permissions:
            raise ValueError("Skills may not execute before approval.")
        db_state = self._state_for(str(manifest.get("skill_id") or skill_id), str(manifest.get("version") or "0.1.0"))
        record = SkillRecord(
            skill_id=str(manifest.get("skill_id") or skill_id),
            name=name,
            description=description[:500],
            version=str(manifest.get("version") or "0.1.0"),
            status=db_state.get("status") or str(manifest.get("status") or "built_in"),
            trust_level=str(manifest.get("trust_level") or "system_verified"),
            license=str(manifest.get("license") or "MIT"),
            permissions=permissions,
            supported_frameworks=[
                str(item) for item in manifest.get("supported_frameworks", []) if isinstance(item, str)
            ],
            content_hash=_content_hash(skill_dir),
            path=str(skill_dir),
            enabled=bool(db_state.get("enabled", manifest.get("enabled", False))),
        )
        expected_hash = str(manifest.get("content_hash") or "")
        if expected_hash and expected_hash != record.content_hash:
            raise ValueError("Skill content hash mismatch.")
        return record

    def register_builtins(self) -> list[SkillRecord]:
        records = self.list_skills()
        if not self.repository:
            return records
        with self.repository._connect() as conn:  # noqa: SLF001 - repository owns the schema and transaction.
            run_migrations(conn)
            for record in records:
                conn.execute(
                    """
                    INSERT INTO memory_skill_versions (
                        skill_id, version, status, origin, trust_level, manifest, content_hash, enabled, updated_at
                    ) VALUES (?, ?, ?, 'built_in', ?, ?, ?, ?, datetime('now'))
                    ON CONFLICT(skill_id, version) DO UPDATE SET
                        status = CASE
                            WHEN memory_skill_versions.status IN ('active', 'quarantined', 'rejected', 'deprecated')
                            THEN memory_skill_versions.status
                            ELSE excluded.status
                        END,
                        trust_level = excluded.trust_level,
                        manifest = excluded.manifest,
                        content_hash = excluded.content_hash,
                        updated_at = excluded.updated_at
                    """,
                    (
                        record.skill_id,
                        record.version,
                        record.status,
                        record.trust_level,
                        stable_json(record.to_dict()),
                        record.content_hash,
                        1 if record.enabled else 0,
                    ),
                )
            conn.commit()
        return records

    def enable(self, skill_id: str) -> None:
        record = self.load_skill(skill_id)
        if not self.repository:
            return
        with self.repository._connect() as conn:  # noqa: SLF001
            run_migrations(conn)
            conn.execute(
                """
                UPDATE memory_skill_versions
                SET enabled = 1, status = 'active', updated_at = datetime('now')
                WHERE skill_id = ? AND version = ?
                """,
                (record.skill_id, record.version),
            )
            conn.commit()
        self.repository.append_event("skill_enabled", {"skill_id": skill_id, "version": record.version})

    def disable(self, skill_id: str) -> None:
        record = self.load_skill(skill_id)
        if not self.repository:
            return
        with self.repository._connect() as conn:  # noqa: SLF001
            run_migrations(conn)
            conn.execute(
                """
                UPDATE memory_skill_versions
                SET enabled = 0,
                    status = CASE WHEN status = 'active' THEN 'built_in' ELSE status END,
                    updated_at = datetime('now')
                WHERE skill_id = ? AND version = ?
                """,
                (record.skill_id, record.version),
            )
            conn.commit()
        self.repository.append_event("skill_disabled", {"skill_id": skill_id, "version": record.version})

    def recommend(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        framework = str(context.get("framework") or "").lower()
        language = str(context.get("language") or "").lower()
        packaging = str(context.get("packaging_target") or "").lower()
        failed = bool(context.get("previous_failure"))
        interactive = bool(context.get("interactive"))
        recommendations = []
        for skill in self.list_skills():
            reasons = []
            if framework and framework in {item.lower() for item in skill.supported_frameworks}:
                reasons.append(f"matches detected framework {framework}")
            if not skill.supported_frameworks and language in {"", "python", "go", "rust", "node"}:
                reasons.append("supports general CLI UI Forge workflow")
            if interactive and skill.skill_id == "interactive-cli-detection":
                reasons.append("previous evidence suggests interactive behavior")
            if failed and skill.skill_id == "execution-failure-diagnosis":
                reasons.append("previous runs include a failure signature")
            if packaging and "launcher" in packaging and skill.skill_id == "desktop-launcher-validation":
                reasons.append("packaging target includes launcher validation")
            if not reasons:
                continue
            recommendations.append(
                {
                    "skill_id": skill.skill_id,
                    "why": reasons,
                    "evidence": {"framework": framework, "language": language, "packaging_target": packaging},
                    "required_permissions": skill.permissions,
                    "dependencies": [],
                    "license": skill.license,
                    "trust_level": skill.trust_level,
                    "installed_status": skill.status,
                    "expected_benefit": "Reuse a versioned project skill instead of relying on a one-off inference.",
                    "risks": [] if skill.trust_level == "system_verified" else ["Review non-system skill provenance."],
                    "test_coverage": "manifest validation",
                    "requires_network": False,
                }
            )
        return recommendations[:8]

    def _state_for(self, skill_id: str, version: str) -> dict[str, Any]:
        if not self.repository:
            return {}
        try:
            with self.repository._connect() as conn:  # noqa: SLF001
                row = conn.execute(
                    """
                    SELECT status, enabled FROM memory_skill_versions
                    WHERE skill_id = ? AND version = ?
                    """,
                    (skill_id, version),
                ).fetchone()
        except Exception:
            return {}
        if not row:
            return {}
        return {"status": str(row["status"]), "enabled": bool(row["enabled"])}


def default_skills_root(preferred: Path | None = None) -> Path:
    if preferred and preferred.exists():
        return preferred.expanduser().resolve()
    try:
        packaged = resources.files("cli_ui_forge").joinpath("builtin_skills")
    except ModuleNotFoundError:
        return (preferred or Path("skills")).expanduser().resolve()
    if packaged.is_dir():
        return Path(str(packaged)).resolve()
    return (preferred or Path("skills")).expanduser().resolve()


def validate_skill(path: Path) -> SkillRecord:
    return SkillRegistry(path.parent).load_skill(path.name)


def _parse_frontmatter(text: str) -> dict[str, str]:
    match = FRONTMATTER.match(text)
    if not match:
        raise ValueError("SKILL.md requires YAML frontmatter.")
    result: dict[str, str] = {}
    for line in match.group("body").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = value.strip().strip('"')
    return result


def _content_hash(path: Path) -> str:
    digest = hashlib.sha256()
    for file in sorted(item for item in path.rglob("*") if item.is_file()):
        if file.name == "skill.json":
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, dict):
                data.pop("content_hash", None)
                content = json.dumps(data, sort_keys=True).encode("utf-8")
            else:
                content = file.read_bytes()
        else:
            content = file.read_bytes()
        digest.update(str(file.relative_to(path)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest()


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
