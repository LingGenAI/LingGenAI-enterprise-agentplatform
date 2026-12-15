"""Mirror a reviewed release directory to Gitee Releases (R9.3).

Usage: GITEE_TOKEN=... python3 scripts/sync-gitee-release.py --tag v1.0.0 --dir dist/
The token is read from the environment only and never written to the repo.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from scripts.release_tools import GiteeReleaseClient, sync_release_directory


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--dir", type=Path, default=Path("dist"))
    parser.add_argument("--owner", default="zhoujiarongs")
    parser.add_argument("--repo", default="LingGenAI-EAP")
    parser.add_argument("--notes", default="见附件与 SHA256SUMS；升级回滚与 SmartScreen 指引见 deploy/RELEASE.md。")
    args = parser.parse_args()

    client = GiteeReleaseClient(args.owner, args.repo, os.environ.get("GITEE_TOKEN", ""))
    uploaded = sync_release_directory(
        client,
        args.dir,
        tag=args.tag,
        name=f"LingGenAI-enterprise-agent-platform {args.tag}",
        notes=args.notes,
    )
    print(f"ok: gitee release {args.tag} uploaded {len(uploaded)} file(s): {', '.join(uploaded)}")


if __name__ == "__main__":
    main()
