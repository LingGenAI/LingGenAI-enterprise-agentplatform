"""Release helpers: portable SHA256SUMS and Gitee release attachment sync (R9.3).

``write_checksums``/``verify_checksums`` work without the coreutils binary so
Windows users get the same integrity check. ``GiteeReleaseClient`` mirrors a
reviewed local release directory to the Gitee release of the same tag; the token
only ever comes from the GITEE_TOKEN environment variable.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

CHECKSUMS_FILE = "SHA256SUMS"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(directory: Path) -> Path:
    """Hash every release file (excluding the checksum file itself), sorted."""

    lines = []
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.name != CHECKSUMS_FILE:
            lines.append(f"{sha256_file(path)}  {path.name}")
    target = directory / CHECKSUMS_FILE
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def verify_checksums(directory: Path) -> list[str]:
    """Return the list of mismatching/missing filenames; empty means all good."""

    failures = []
    for line in (directory / CHECKSUMS_FILE).read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        expected, name = line.split(None, 1)
        path = directory / name.strip()
        if not path.is_file() or sha256_file(path) != expected:
            failures.append(name.strip())
    return failures


class GiteeReleaseClient:
    def __init__(self, owner: str, repo: str, token: str, *, timeout: int = 30) -> None:
        if not token:
            raise ValueError("GITEE_TOKEN is required")
        self._base = f"https://gitee.com/api/v5/repos/{owner}/{repo}"
        self._token = token
        self._timeout = timeout

    def create_release(self, *, tag: str, name: str, body: str) -> dict:
        payload = json.dumps(
            {
                "access_token": self._token,
                "tag_name": tag,
                "name": name,
                "body": body,
            }
        ).encode("utf-8")
        request = Request(
            f"{self._base}/releases",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=self._timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def upload_attachment(self, release_id: int, path: Path) -> dict:
        """Multipart upload of one release attachment (Gitee attach_files)."""

        boundary = f"----eap-{uuid.uuid4().hex}"
        file_bytes = path.read_bytes()
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"access_token\"\r\n\r\n{self._token}\r\n".encode(),
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"{path.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode(),
            file_bytes,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        request = Request(
            f"{self._base}/releases/{release_id}/attach_files",
            data=b"\r\n".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urlopen(request, timeout=self._timeout) as response:
            return json.loads(response.read().decode("utf-8"))


def sync_release_directory(
    client: GiteeReleaseClient,
    directory: Path,
    *,
    tag: str,
    name: str,
    notes: str,
) -> list[str]:
    """Verify checksums first, then create the release and upload every file."""

    failures = verify_checksums(directory)
    if failures:
        raise ValueError(f"checksum verification failed for: {failures}")
    release = client.create_release(tag=tag, name=name, body=notes)
    uploaded = []
    for path in sorted(directory.iterdir()):
        if path.is_file():
            client.upload_attachment(release["id"], path)
            uploaded.append(path.name)
    return uploaded


__all__ = [
    "GiteeReleaseClient",
    "sha256_file",
    "sync_release_directory",
    "verify_checksums",
    "write_checksums",
]
