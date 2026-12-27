"""Client release governance: version registry, canary rollout/rollback and minimum-version gate (B6).

The desktop client reports its version on ``POST /devices/heartbeat``; the control
plane answers with the release this device should run and whether it is below the
organization's minimum supported version. Semantics:

* **Releases** belong to an org and are unique by numeric dotted version
  (``0.3.1``, up to four components). Statuses: ``draft`` (registered, not
  served), ``canary`` (served to a deterministic ``canary_percent`` of devices),
  ``active`` (the stable release served to everyone else), ``retired``.
  Invariants enforced by ``set_release_status``: at most one ``active`` and one
  ``canary`` per org — activating a release retires the previous active one.
  **Rollback** is simply activating an older release again.
* **Target resolution** (``evaluate_device``): a device whose id falls in the
  canary bucket (sha256(org:device) mod 100 < percent) gets the canary release;
  every other device gets the active release. ``update_available`` is true only
  when the target version is newer than the device's current version, so a
  rollback never tells already-upgraded devices to downgrade.
* **Minimum supported version** (per-org policy): a device reporting a version
  below it is flagged ``upgrade_required`` on heartbeat and its device-token task
  pull is refused with 403 until it reports a supported version. Devices that
  never reported a version are not gated (older clients keep working).

Version comparison is numeric per component (``0.10.0`` > ``0.9.0``), never
lexicographic. All write helpers run on the caller's connection; no commits.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

RELEASE_STATUSES = ("draft", "canary", "active", "retired")
VERSION_PATTERN = re.compile(r"^[0-9]{1,6}(\.[0-9]{1,6}){0,3}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MAX_NOTES_CHARS = 2000
MAX_URL_CHARS = 500


class VersionError(ValueError):
    """Invalid version metadata or status transition (400/409 at the API)."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class ClientRelease:
    id: str
    org_id: str
    version: str
    status: str
    canary_percent: int
    notes: str
    download_url: str
    sha256: str
    created_at: str
    updated_at: str


_RELEASE_COLUMNS = (
    "id, org_id, version, status, canary_percent, notes, download_url, sha256, "
    "created_at, updated_at"
)


def _release_from_row(row: tuple) -> ClientRelease:
    return ClientRelease(
        id=row[0],
        org_id=row[1],
        version=row[2],
        status=row[3],
        canary_percent=row[4],
        notes=row[5],
        download_url=row[6],
        sha256=row[7],
        created_at=row[8],
        updated_at=row[9],
    )


def parse_version(raw: str) -> tuple[int, int, int, int]:
    """Validate a numeric dotted version and return a 4-part comparison key."""

    value = (raw or "").strip()
    if not VERSION_PATTERN.match(value):
        raise VersionError("version must be numeric dotted, e.g. 0.3.1")
    parts = [int(part) for part in value.split(".")]
    return tuple(parts + [0] * (4 - len(parts)))  # type: ignore[return-value]


def compare_versions(left: str, right: str) -> int:
    """-1 when left < right, 0 when equal, 1 when left > right (numeric per part)."""

    a, b = parse_version(left), parse_version(right)
    return (a > b) - (a < b)


def _normalize_sha256(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if value and not SHA256_PATTERN.match(value):
        raise VersionError("sha256 must be 64 hex characters")
    return value


# --- releases ------------------------------------------------------------------


def list_releases(conn: sqlite3.Connection, org_id: str) -> list[ClientRelease]:
    rows = conn.execute(
        f"SELECT {_RELEASE_COLUMNS} FROM client_releases WHERE org_id = ?", (org_id,)
    ).fetchall()
    releases = [_release_from_row(row) for row in rows]
    releases.sort(key=lambda item: parse_version(item.version), reverse=True)
    return releases


def get_release(conn: sqlite3.Connection, org_id: str, release_id: str) -> ClientRelease | None:
    row = conn.execute(
        f"SELECT {_RELEASE_COLUMNS} FROM client_releases WHERE org_id = ? AND id = ?",
        (org_id, release_id),
    ).fetchone()
    return None if row is None else _release_from_row(row)


def create_release(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    version: str,
    notes: str = "",
    download_url: str = "",
    sha256: str = "",
) -> ClientRelease:
    """Register a draft release; the version is unique per org."""

    normalized = (version or "").strip()
    parse_version(normalized)
    notes = (notes or "").strip()
    if len(notes) > MAX_NOTES_CHARS:
        raise VersionError(f"notes must be at most {MAX_NOTES_CHARS} characters")
    download_url = (download_url or "").strip()
    if len(download_url) > MAX_URL_CHARS:
        raise VersionError(f"download_url must be at most {MAX_URL_CHARS} characters")
    digest = _normalize_sha256(sha256)
    duplicate = conn.execute(
        "SELECT 1 FROM client_releases WHERE org_id = ? AND version = ?",
        (org_id, normalized),
    ).fetchone()
    if duplicate is not None:
        raise VersionError(f"version {normalized} is already registered", status_code=409)
    release_id = f"rel_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO client_releases (id, org_id, version, status, notes, download_url, sha256)
        VALUES (?, ?, ?, 'draft', ?, ?, ?)
        """,
        (release_id, org_id, normalized, notes, download_url, digest),
    )
    release = get_release(conn, org_id, release_id)
    assert release is not None
    return release


def update_release(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    release_id: str,
    notes: str | None = None,
    download_url: str | None = None,
    sha256: str | None = None,
) -> ClientRelease | None:
    current = get_release(conn, org_id, release_id)
    if current is None:
        return None
    new_notes = current.notes if notes is None else notes.strip()
    if len(new_notes) > MAX_NOTES_CHARS:
        raise VersionError(f"notes must be at most {MAX_NOTES_CHARS} characters")
    new_url = current.download_url if download_url is None else download_url.strip()
    if len(new_url) > MAX_URL_CHARS:
        raise VersionError(f"download_url must be at most {MAX_URL_CHARS} characters")
    new_sha = current.sha256 if sha256 is None else _normalize_sha256(sha256)
    conn.execute(
        """
        UPDATE client_releases
        SET notes = ?, download_url = ?, sha256 = ?, updated_at = CURRENT_TIMESTAMP
        WHERE org_id = ? AND id = ?
        """,
        (new_notes, new_url, new_sha, org_id, release_id),
    )
    return get_release(conn, org_id, release_id)


def set_release_status(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    release_id: str,
    status: str,
    canary_percent: int | None = None,
) -> tuple[ClientRelease, list[ClientRelease]] | None:
    """Move a release to ``status``; returns (release, demoted releases) or None.

    ``active`` retires the previous active release, ``canary`` retires the
    previous canary release; ``canary`` needs an explicit 1..99 percent.
    """

    if status not in RELEASE_STATUSES:
        raise VersionError(f"status must be one of {RELEASE_STATUSES}")
    release = get_release(conn, org_id, release_id)
    if release is None:
        return None
    demoted: list[ClientRelease] = []
    percent = 0
    if status == "canary":
        if canary_percent is None or not 1 <= canary_percent <= 99:
            raise VersionError("canary_percent must be an integer between 1 and 99")
        percent = canary_percent
        for other in list_releases(conn, org_id):
            if other.status == "canary" and other.id != release_id:
                conn.execute(
                    """
                    UPDATE client_releases
                    SET status = 'retired', canary_percent = 0, updated_at = CURRENT_TIMESTAMP
                    WHERE org_id = ? AND id = ?
                    """,
                    (org_id, other.id),
                )
                demoted.append(other)
    elif status == "active":
        for other in list_releases(conn, org_id):
            if other.status == "active" and other.id != release_id:
                conn.execute(
                    """
                    UPDATE client_releases
                    SET status = 'retired', canary_percent = 0, updated_at = CURRENT_TIMESTAMP
                    WHERE org_id = ? AND id = ?
                    """,
                    (org_id, other.id),
                )
                demoted.append(other)
    conn.execute(
        """
        UPDATE client_releases
        SET status = ?, canary_percent = ?, updated_at = CURRENT_TIMESTAMP
        WHERE org_id = ? AND id = ?
        """,
        (status, percent, org_id, release_id),
    )
    updated = get_release(conn, org_id, release_id)
    assert updated is not None
    return updated, demoted


# --- minimum supported version policy ------------------------------------------


def get_min_supported_version(conn: sqlite3.Connection, org_id: str) -> str:
    row = conn.execute(
        "SELECT min_supported_version FROM client_version_policies WHERE org_id = ?",
        (org_id,),
    ).fetchone()
    return row[0] if row else ""


def set_min_supported_version(
    conn: sqlite3.Connection, *, org_id: str, version: str
) -> str:
    """Set (or clear with an empty string) the org's minimum supported version."""

    value = (version or "").strip()
    if value:
        parse_version(value)
    conn.execute(
        """
        INSERT INTO client_version_policies (org_id, min_supported_version, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(org_id) DO UPDATE SET
            min_supported_version = excluded.min_supported_version,
            updated_at = CURRENT_TIMESTAMP
        """,
        (org_id, value),
    )
    return value


# --- rollout resolution + dashboard -------------------------------------------


def canary_bucket(org_id: str, device_id: str) -> int:
    """Stable 0..99 bucket for a device (the rollout decides by this number)."""

    digest = hashlib.sha256(f"{org_id}:{device_id}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 100


def _serving_releases(conn: sqlite3.Connection, org_id: str) -> tuple[ClientRelease | None, ClientRelease | None]:
    active = canary = None
    for release in list_releases(conn, org_id):
        if release.status == "active" and active is None:
            active = release
        elif release.status == "canary" and canary is None:
            canary = release
    return active, canary


def _serialize_release(release: ClientRelease | None) -> dict | None:
    if release is None:
        return None
    return {
        "version": release.version,
        "notes": release.notes,
        "download_url": release.download_url,
        "sha256": release.sha256,
    }


def evaluate_device(
    conn: sqlite3.Connection, *, org_id: str, device_id: str, current_version: str | None
) -> dict:
    """What this device should run, and whether it is below the minimum version."""

    minimum = get_min_supported_version(conn, org_id)
    active, canary = _serving_releases(conn, org_id)
    target: ClientRelease | None = None
    channel: str | None = None
    if canary is not None and canary_bucket(org_id, device_id) < canary.canary_percent:
        target, channel = canary, "canary"
    elif active is not None:
        target, channel = active, "stable"

    current = (current_version or "").strip() or None
    known = current is not None and bool(VERSION_PATTERN.match(current))
    upgrade_required = bool(known and minimum and compare_versions(current, minimum) < 0)
    update_available = bool(
        known and target is not None and compare_versions(target.version, current) > 0
    )
    return {
        "current_version": current,
        "min_supported_version": minimum or None,
        "channel": channel,
        "target_version": target.version if target else None,
        "update_available": update_available,
        "upgrade_required": upgrade_required,
        "blocked": upgrade_required,
        "release": _serialize_release(target),
    }


def record_device_version(
    conn: sqlite3.Connection, *, org_id: str, device_id: str, version: str
) -> dict:
    """Persist the version a device reported and return its evaluation."""

    normalized = (version or "").strip()
    parse_version(normalized)
    conn.execute(
        """
        UPDATE devices
        SET client_version = ?, client_version_seen_at = ?
        WHERE id = ? AND org_id = ?
        """,
        (normalized, datetime.now(UTC).isoformat(), device_id, org_id),
    )
    return evaluate_device(conn, org_id=org_id, device_id=device_id, current_version=normalized)


def version_gate_error(conn: sqlite3.Connection, *, org_id: str, device_id: str) -> str | None:
    """Blocking message when the device's reported version is below the minimum, else None."""

    row = conn.execute(
        "SELECT client_version FROM devices WHERE id = ? AND org_id = ?", (device_id, org_id)
    ).fetchone()
    current = row[0] if row else None
    if not current:
        return None
    minimum = get_min_supported_version(conn, org_id)
    if minimum and compare_versions(current, minimum) < 0:
        return (
            f"客户端版本 {current} 低于最低支持版本 {minimum}，请升级后重试（升级要求：upgrade_required）"
        )
    return None


def version_summary(conn: sqlite3.Connection, org_id: str) -> dict:
    """Active devices grouped by reported client version, with below-minimum counts."""

    minimum = get_min_supported_version(conn, org_id)
    rows = conn.execute(
        """
        SELECT client_version, COUNT(*) FROM devices
        WHERE org_id = ? AND status = 'active'
        GROUP BY client_version
        """,
        (org_id,),
    ).fetchall()
    points: list[dict] = []
    total = 0
    below = 0
    unknown = 0
    for version, count in rows:
        total += count
        if not version:
            unknown += count
            continue
        is_below = bool(minimum and compare_versions(version, minimum) < 0)
        if is_below:
            below += count
        points.append({"version": version, "count": count, "below_min": is_below})
    points.sort(key=lambda item: parse_version(item["version"]), reverse=True)
    result: dict = {
        "devices_total": total,
        "devices_below_min": below,
        "by_version": points,
    }
    if unknown:
        result["unknown_version"] = unknown
    return result


__all__ = [
    "MAX_NOTES_CHARS",
    "MAX_URL_CHARS",
    "RELEASE_STATUSES",
    "VERSION_PATTERN",
    "ClientRelease",
    "VersionError",
    "canary_bucket",
    "compare_versions",
    "create_release",
    "evaluate_device",
    "get_min_supported_version",
    "get_release",
    "list_releases",
    "parse_version",
    "record_device_version",
    "set_min_supported_version",
    "set_release_status",
    "update_release",
    "version_gate_error",
    "version_summary",
]
