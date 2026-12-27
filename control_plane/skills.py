"""Skill package library: ZIP validation, versioned storage, bindings and effective set (V1.1 B3).

An org admin uploads a Hermes skill package as a ZIP (one skill directory holding
``SKILL.md`` plus optional ``scripts/``, ``references/``, ``templates/``). The
archive is validated hard before anything is stored:

* bounded size (compressed ≤ 2 MiB, uncompressed ≤ 8 MiB, ≤ 200 files), no
  symlinks, no encrypted entries, no absolute or ``..`` paths, no backslashes;
* exactly one ``SKILL.md`` at the root or inside a single top-level directory;
  every file must live inside that directory;
* ``name`` / ``version`` / ``description`` come from the SKILL.md YAML
  frontmatter (query-string overrides allowed) and must match the Hermes skill
  naming convention (lowercase letters, digits, ``-``/``_``).

The validated archive is re-packed deterministically and kept as a BLOB on its
version row; versions are immutable, and the package points at its current
version (switchable for rollback).

Bindings: a preset binds a skill by naming it in ``presets.skills`` (the preset
API stays the single writer for that list; ``bind``/``unbind`` here update the
preset row), while direct user bindings live in ``skill_assignments``. A user's
*effective skills* are the active packages whose name is in their effective
preset (``presets.resolve_effective_preset``) or directly bound to them —
resolved at read time, so new users inherit their team preset's skills at once.

All write helpers run on the caller's connection and do not commit.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import uuid
import zipfile
from dataclasses import dataclass, field

from . import presets as preset_store

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VERSION_PATTERN = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$")
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 8 * 1024 * 1024
MAX_FILES = 200
MAX_DESCRIPTION_CHARS = 200
DEFAULT_VERSION = "1.0.0"
STATUSES = ("active", "disabled")
TARGET_TYPES = ("user", "preset")

_JUNK_NAMES = frozenset({".DS_Store", "Thumbs.db"})


@dataclass(frozen=True, slots=True)
class SkillVersion:
    id: str
    package_id: str
    version: str
    sha256: str
    size_bytes: int
    file_count: int
    created_at: str


@dataclass(frozen=True, slots=True)
class SkillPackage:
    id: str
    org_id: str
    name: str
    description: str
    status: str
    current_version_id: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ValidatedArchive:
    name: str
    description: str
    version: str
    archive: bytes
    sha256: str
    size_bytes: int
    file_count: int
    manifest: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EffectiveSkill:
    id: str
    name: str
    description: str
    version: str
    sha256: str
    size_bytes: int
    source: str


# --- ZIP validation ----------------------------------------------------------


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Read top-level ``key: value`` lines from a SKILL.md YAML frontmatter block."""

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    parsed: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return parsed
        if not line or line[0].isspace() or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key in ("name", "description", "version"):
            parsed[key] = value
    raise ValueError("SKILL.md frontmatter is not terminated")


def _validate_name(raw: str) -> str:
    name = (raw or "").strip()
    if not NAME_PATTERN.match(name):
        raise ValueError(
            "skill name must be 1-64 chars of lowercase letters, digits, '-' or '_'"
        )
    return name


def _validate_version(raw: str) -> str:
    version = (raw or "").strip()
    if not VERSION_PATTERN.match(version):
        raise ValueError("version must be 1-32 chars of letters, digits, '.', '-' or '_'")
    return version


def _validate_description(raw: str) -> str:
    description = (raw or "").strip()
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise ValueError(f"description must be at most {MAX_DESCRIPTION_CHARS} characters")
    return description


def validate_skill_archive(
    data: bytes,
    *,
    name_override: str | None = None,
    version_override: str | None = None,
    description_override: str | None = None,
) -> ValidatedArchive:
    """Validate a skill ZIP and return the normalized archive plus metadata."""

    if not data:
        raise ValueError("skill archive is empty")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ValueError(f"skill archive exceeds {MAX_ARCHIVE_BYTES // (1024 * 1024)} MiB")
    try:
        source = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("not a valid ZIP archive") from exc

    files: dict[str, bytes] = {}
    uncompressed_total = 0
    with source:
        for info in source.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename
            if raw_name.startswith("__MACOSX/") or raw_name.rsplit("/", 1)[-1] in _JUNK_NAMES:
                continue
            if info.flag_bits & 0x1:
                raise ValueError("encrypted archive entries are not supported")
            if "\\" in raw_name:
                raise ValueError(f"archive entry uses a backslash: {raw_name}")
            parts = raw_name.split("/")
            if raw_name.startswith("/") or any(part in ("", ".", "..") for part in parts):
                raise ValueError(f"invalid archive entry path: {raw_name}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"symbolic links are not allowed: {raw_name}")
            if len(files) >= MAX_FILES:
                raise ValueError(f"skill archive must contain at most {MAX_FILES} files")
            try:
                content = source.read(info)
            except zipfile.BadZipFile as exc:
                raise ValueError(f"corrupt archive entry: {raw_name}") from exc
            uncompressed_total += len(content)
            if uncompressed_total > MAX_UNCOMPRESSED_BYTES:
                raise ValueError(
                    f"skill archive expands beyond {MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MiB"
                )
            files[raw_name] = content

    skill_md_paths = [
        path for path in files if path == "SKILL.md" or path.endswith("/SKILL.md")
    ]
    if len(skill_md_paths) != 1:
        raise ValueError(
            "archive must contain exactly one SKILL.md (at the root or inside a single skill directory)"
        )
    skill_md_path = skill_md_paths[0]
    root_prefix = "" if skill_md_path == "SKILL.md" else skill_md_path[: -len("SKILL.md")]
    if root_prefix.count("/") > 1:
        raise ValueError("SKILL.md must be at the archive root or inside one top-level directory")

    normalized: dict[str, bytes] = {}
    for path, content in files.items():
        if root_prefix:
            if not path.startswith(root_prefix):
                raise ValueError(
                    f"archive contains files outside the skill directory: {path}"
                )
            relative = path[len(root_prefix):]
        else:
            relative = path
        normalized[relative] = content
    if "SKILL.md" not in normalized:
        raise ValueError("archive must contain SKILL.md at the skill root")

    try:
        skill_md_text = normalized["SKILL.md"].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SKILL.md must be UTF-8 encoded") from exc
    frontmatter = _parse_frontmatter(skill_md_text)

    name = _validate_name(name_override if name_override is not None else frontmatter.get("name", ""))
    version = _validate_version(
        version_override
        if version_override is not None
        else frontmatter.get("version", DEFAULT_VERSION)
    )
    description = _validate_description(
        description_override
        if description_override is not None
        else frontmatter.get("description", "")
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for path in sorted(normalized):
            target.writestr(path, normalized[path])
    archive = buffer.getvalue()
    manifest = {
        "name": name,
        "description": description,
        "version": version,
        "files": [
            {"path": path, "size": len(normalized[path])} for path in sorted(normalized)
        ],
    }
    return ValidatedArchive(
        name=name,
        description=description,
        version=version,
        archive=archive,
        sha256=hashlib.sha256(archive).hexdigest(),
        size_bytes=len(archive),
        file_count=len(normalized),
        manifest=manifest,
    )


# --- package / version storage ----------------------------------------------


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


_PACKAGE_COLUMNS = "id, org_id, name, description, status, current_version_id, created_at, updated_at"
_VERSION_COLUMNS = "id, package_id, version, sha256, size_bytes, file_count, created_at"


def _package_from_row(row: tuple) -> SkillPackage:
    return SkillPackage(
        id=row[0],
        org_id=row[1],
        name=row[2],
        description=row[3],
        status=row[4],
        current_version_id=row[5],
        created_at=row[6],
        updated_at=row[7],
    )


def _version_from_row(row: tuple) -> SkillVersion:
    return SkillVersion(
        id=row[0],
        package_id=row[1],
        version=row[2],
        sha256=row[3],
        size_bytes=row[4],
        file_count=row[5],
        created_at=row[6],
    )


def upload_skill(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    data: bytes,
    name_override: str | None = None,
    version_override: str | None = None,
    description_override: str | None = None,
    created_by: str | None = None,
) -> tuple[SkillPackage, SkillVersion, bool]:
    """Store a validated archive as a new package or a new version of one.

    Returns ``(package, version, created_package)``.
    """

    validated = validate_skill_archive(
        data,
        name_override=name_override,
        version_override=version_override,
        description_override=description_override,
    )
    existing = conn.execute(
        f"SELECT {_PACKAGE_COLUMNS} FROM skill_packages WHERE org_id = ? AND name = ?",
        (org_id, validated.name),
    ).fetchone()
    version_id = _new_id("skillver")
    created_package = existing is None
    if existing is None:
        package_id = _new_id("skill")
        conn.execute(
            """
            INSERT INTO skill_packages (id, org_id, name, description, status, created_by)
            VALUES (?, ?, ?, ?, 'active', ?)
            """,
            (package_id, org_id, validated.name, validated.description, created_by),
        )
    else:
        package_id = existing[0]
        duplicate = conn.execute(
            "SELECT 1 FROM skill_versions WHERE package_id = ? AND version = ?",
            (package_id, validated.version),
        ).fetchone()
        if duplicate is not None:
            raise ValueError(
                f"version {validated.version} already exists for skill {validated.name}"
            )
    conn.execute(
        """
        INSERT INTO skill_versions (
            id, org_id, package_id, version, sha256, size_bytes, file_count,
            manifest_json, archive
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            version_id,
            org_id,
            package_id,
            validated.version,
            validated.sha256,
            validated.size_bytes,
            validated.file_count,
            json.dumps(validated.manifest, ensure_ascii=False),
            sqlite3.Binary(validated.archive),
        ),
    )
    if created_package:
        conn.execute(
            "UPDATE skill_packages SET current_version_id = ? WHERE id = ?",
            (version_id, package_id),
        )
    else:
        conn.execute(
            """
            UPDATE skill_packages
            SET current_version_id = ?, description = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (version_id, validated.description or existing[3], package_id),
        )
    package = get_package(conn, org_id, package_id)
    version = get_version(conn, org_id, version_id)
    assert package is not None and version is not None
    return package, version, created_package


def get_package(conn: sqlite3.Connection, org_id: str, skill_id: str) -> SkillPackage | None:
    row = conn.execute(
        f"SELECT {_PACKAGE_COLUMNS} FROM skill_packages WHERE org_id = ? AND id = ?",
        (org_id, skill_id),
    ).fetchone()
    return None if row is None else _package_from_row(row)


def get_package_by_name(conn: sqlite3.Connection, org_id: str, name: str) -> SkillPackage | None:
    row = conn.execute(
        f"SELECT {_PACKAGE_COLUMNS} FROM skill_packages WHERE org_id = ? AND name = ?",
        (org_id, name),
    ).fetchone()
    return None if row is None else _package_from_row(row)


def list_packages(conn: sqlite3.Connection, org_id: str) -> list[SkillPackage]:
    rows = conn.execute(
        f"SELECT {_PACKAGE_COLUMNS} FROM skill_packages WHERE org_id = ? ORDER BY name",
        (org_id,),
    ).fetchall()
    return [_package_from_row(row) for row in rows]


def get_version(conn: sqlite3.Connection, org_id: str, version_id: str) -> SkillVersion | None:
    row = conn.execute(
        f"SELECT {_VERSION_COLUMNS} FROM skill_versions WHERE id = ? AND org_id = ?",
        (version_id, org_id),
    ).fetchone()
    return None if row is None else _version_from_row(row)


def list_versions(conn: sqlite3.Connection, package_id: str) -> list[SkillVersion]:
    rows = conn.execute(
        f"SELECT {_VERSION_COLUMNS} FROM skill_versions WHERE package_id = ? "
        "ORDER BY created_at DESC, rowid DESC",
        (package_id,),
    ).fetchall()
    return [_version_from_row(row) for row in rows]


def switch_current_version(
    conn: sqlite3.Connection, *, org_id: str, skill_id: str, version_id: str
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM skill_versions WHERE id = ? AND package_id = ? AND org_id = ?",
        (version_id, skill_id, org_id),
    ).fetchone()
    if row is None:
        return False
    cursor = conn.execute(
        """
        UPDATE skill_packages SET current_version_id = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (version_id, skill_id, org_id),
    )
    return cursor.rowcount > 0


def set_skill_status(
    conn: sqlite3.Connection, *, org_id: str, skill_id: str, status: str
) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    cursor = conn.execute(
        """
        UPDATE skill_packages SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, skill_id, org_id),
    )
    return cursor.rowcount > 0


# --- bindings ----------------------------------------------------------------


def assign_skill_to_user(
    conn: sqlite3.Connection, *, org_id: str, skill_id: str, user_id: str
) -> bool:
    """Bind a skill package directly to a user; False when the skill is absent."""

    if get_package(conn, org_id, skill_id) is None:
        return False
    user = conn.execute(
        "SELECT 1 FROM users WHERE id = ? AND org_id = ?", (user_id, org_id)
    ).fetchone()
    if user is None:
        raise ValueError("user not found in this organization")
    conn.execute(
        "INSERT OR IGNORE INTO skill_assignments (org_id, skill_id, user_id) VALUES (?, ?, ?)",
        (org_id, skill_id, user_id),
    )
    return True


def unassign_skill_from_user(
    conn: sqlite3.Connection, *, org_id: str, skill_id: str, user_id: str
) -> bool:
    cursor = conn.execute(
        "DELETE FROM skill_assignments WHERE org_id = ? AND skill_id = ? AND user_id = ?",
        (org_id, skill_id, user_id),
    )
    return cursor.rowcount > 0


def bind_skill_to_preset(
    conn: sqlite3.Connection, *, org_id: str, package: SkillPackage, preset_id: str
) -> bool:
    """Append the package name to a preset's ``skills`` list; False when the preset is absent."""

    preset = preset_store.get_preset(conn, org_id, preset_id)
    if preset is None:
        return False
    if package.name not in preset.skills:
        preset_store.update_preset(
            conn, org_id=org_id, preset_id=preset_id, skills=[*preset.skills, package.name]
        )
    return True


def unbind_skill_from_preset(
    conn: sqlite3.Connection, *, org_id: str, package: SkillPackage, preset_id: str
) -> bool:
    preset = preset_store.get_preset(conn, org_id, preset_id)
    if preset is None or package.name not in preset.skills:
        return False
    preset_store.update_preset(
        conn,
        org_id=org_id,
        preset_id=preset_id,
        skills=[item for item in preset.skills if item != package.name],
    )
    return True


def skill_bindings(
    conn: sqlite3.Connection, org_id: str
) -> dict[str, dict[str, list[dict]]]:
    """Map package id → {"presets": [{id,name}], "users": [{id,username}]}."""

    preset_refs: dict[str, list[dict]] = {}
    for preset in preset_store.list_presets(conn, org_id):
        for skill_name in preset.skills:
            preset_refs.setdefault(skill_name, []).append(
                {"id": preset.id, "name": preset.name}
            )
    user_refs: dict[str, list[dict]] = {}
    for skill_id, user_id, username in conn.execute(
        """
        SELECT a.skill_id, u.id, u.username
        FROM skill_assignments a
        JOIN users u ON u.id = a.user_id
        WHERE a.org_id = ?
        ORDER BY u.username, u.id
        """,
        (org_id,),
    ):
        user_refs.setdefault(skill_id, []).append({"id": user_id, "username": username})
    bindings: dict[str, dict[str, list[dict]]] = {}
    for package in list_packages(conn, org_id):
        bindings[package.id] = {
            "presets": preset_refs.get(package.name, []),
            "users": user_refs.get(package.id, []),
        }
    return bindings


def pending_preset_skill_names(conn: sqlite3.Connection, org_id: str) -> list[str]:
    """Skill names referenced by presets but not (yet) uploaded to the org library."""

    known = {package.name for package in list_packages(conn, org_id)}
    referenced: set[str] = set()
    for preset in preset_store.list_presets(conn, org_id):
        referenced.update(preset.skills)
    return sorted(referenced - known)


# --- effective skills (gateway / desktop sync) -------------------------------


def resolve_effective_skills(
    conn: sqlite3.Connection, org_id: str, user_id: str
) -> list[EffectiveSkill]:
    """Active packages named by the user's effective preset, plus direct user bindings."""

    user = conn.execute(
        "SELECT 1 FROM users WHERE id = ? AND org_id = ?", (user_id, org_id)
    ).fetchone()
    if user is None:
        return []
    effective = preset_store.resolve_effective_preset(conn, org_id, user_id)
    preset_names = set(effective.preset.skills) if effective is not None else set()
    direct_ids = {
        row[0]
        for row in conn.execute(
            "SELECT skill_id FROM skill_assignments WHERE org_id = ? AND user_id = ?",
            (org_id, user_id),
        )
    }
    rows = conn.execute(
        """
        SELECT p.id, p.name, p.description, v.version, v.sha256, v.size_bytes
        FROM skill_packages p
        JOIN skill_versions v ON v.id = p.current_version_id
        WHERE p.org_id = ? AND p.status = 'active'
        ORDER BY p.name
        """,
        (org_id,),
    ).fetchall()
    effective_skills: list[EffectiveSkill] = []
    for package_id, name, description, version, sha256, size_bytes in rows:
        if name in preset_names:
            source = "preset"
        elif package_id in direct_ids:
            source = "user"
        else:
            continue
        effective_skills.append(
            EffectiveSkill(
                id=package_id,
                name=name,
                description=description,
                version=version,
                sha256=sha256,
                size_bytes=size_bytes,
                source=source,
            )
        )
    return effective_skills


def effective_skill_archive(
    conn: sqlite3.Connection, org_id: str, user_id: str, name: str
) -> tuple[EffectiveSkill, bytes] | None:
    """Return the effective skill's metadata and the current version's ZIP bytes."""

    skill = next(
        (item for item in resolve_effective_skills(conn, org_id, user_id) if item.name == name),
        None,
    )
    if skill is None:
        return None
    row = conn.execute(
        """
        SELECT v.archive FROM skill_packages p
        JOIN skill_versions v ON v.id = p.current_version_id
        WHERE p.org_id = ? AND p.id = ? AND p.status = 'active'
        """,
        (org_id, skill.id),
    ).fetchone()
    if row is None:
        return None
    return skill, bytes(row[0])


__all__ = [
    "DEFAULT_VERSION",
    "MAX_ARCHIVE_BYTES",
    "MAX_DESCRIPTION_CHARS",
    "NAME_PATTERN",
    "TARGET_TYPES",
    "EffectiveSkill",
    "SkillPackage",
    "SkillVersion",
    "ValidatedArchive",
    "assign_skill_to_user",
    "bind_skill_to_preset",
    "effective_skill_archive",
    "get_package",
    "get_package_by_name",
    "get_version",
    "list_packages",
    "list_versions",
    "pending_preset_skill_names",
    "resolve_effective_skills",
    "set_skill_status",
    "skill_bindings",
    "switch_current_version",
    "unassign_skill_from_user",
    "unbind_skill_from_preset",
    "upload_skill",
    "validate_skill_archive",
]
