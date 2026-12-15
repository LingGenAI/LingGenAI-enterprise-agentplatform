"""SHA256SUMS helpers and Gitee release sync (R9.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.release_tools import (
    GiteeReleaseClient,
    sync_release_directory,
    verify_checksums,
    write_checksums,
)


@pytest.fixture
def release_dir(tmp_path: Path) -> Path:
    (tmp_path / "app.dmg").write_bytes(b"dmgbinary")
    (tmp_path / "setup.exe").write_bytes(b"nsisbinary")
    return tmp_path


def test_checksums_roundtrip_and_tamper_detection(release_dir: Path) -> None:
    write_checksums(release_dir)
    assert verify_checksums(release_dir) == []
    text = (release_dir / "SHA256SUMS").read_text()
    assert "app.dmg" in text and "setup.exe" in text

    (release_dir / "app.dmg").write_bytes(b"forged")
    assert verify_checksums(release_dir) == ["app.dmg"]
    (release_dir / "setup.exe").unlink()
    assert set(verify_checksums(release_dir)) == {"app.dmg", "setup.exe"}


class _StubClient:
    def __init__(self) -> None:
        self.releases = []
        self.attachments = []

    def create_release(self, *, tag, name, body):
        self.releases.append((tag, name, body))
        return {"id": 42}

    def upload_attachment(self, release_id, path):
        self.attachments.append((release_id, path.name))
        return {}


def test_sync_verifies_then_uploads_every_file(release_dir: Path) -> None:
    write_checksums(release_dir)
    client = _StubClient()
    uploaded = sync_release_directory(client, release_dir, tag="v1.0.0", name="n", notes="b")
    assert uploaded == ["SHA256SUMS", "app.dmg", "setup.exe"]
    assert client.releases == [("v1.0.0", "n", "b")]
    assert {name for _rid, name in client.attachments} == set(uploaded)

    (release_dir / "app.dmg").write_bytes(b"forged")
    with pytest.raises(ValueError, match="checksum"):
        sync_release_directory(client, release_dir, tag="v1.0.1", name="n", notes="b")


def test_gitee_client_requires_token() -> None:
    with pytest.raises(ValueError, match="GITEE_TOKEN"):
        GiteeReleaseClient("owner", "repo", "")
