#!/usr/bin/env bash
# Push the current branch to both product remotes (origin=GitHub, gitee=Gitee)
# and verify that both expose the identical commit. Never pushes to upstream.
# Credentials come from the user's git credential helper or SSH configuration;
# no tokens are stored in this script or in remote URLs.
set -euo pipefail

branch="$(git rev-parse --abbrev-ref HEAD)"
if [ "$branch" = "HEAD" ]; then
  echo "error: detached HEAD; check out a branch first" >&2
  exit 1
fi

git push origin "$branch"
python3 scripts/sync-gitee-slim.py --source "$branch" --remote gitee

local_sha="$(git rev-parse "$branch")"
slim_sha="$(git rev-parse refs/heads/gitee-slim)"
github_sha="$(git ls-remote origin "refs/heads/$branch" | cut -f1)"
gitee_sha="$(git ls-remote gitee "refs/heads/$branch" | cut -f1)"

if [ -z "$github_sha" ] || [ -z "$gitee_sha" ]; then
  echo "error: could not read remote refs" >&2
  exit 1
fi

if [ "$local_sha" != "$github_sha" ]; then
  echo "error: GitHub does not match local $branch" >&2
  echo "  local:  $local_sha" >&2
  echo "  github: $github_sha" >&2
  exit 1
fi

if [ "$slim_sha" != "$gitee_sha" ]; then
  echo "error: Gitee does not match the latest slim snapshot" >&2
  echo "  slim:  $slim_sha" >&2
  echo "  gitee: $gitee_sha" >&2
  exit 1
fi

echo "ok: $branch on GitHub at $local_sha; Gitee slim snapshot at $slim_sha"
