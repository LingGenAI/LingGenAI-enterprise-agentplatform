"""Bind the enterprise control plane's model gateway into the local model picker.

``hermes enterprise sync`` is the single call that turns "signed in to an organisation" into
"the organisation's models are in the picker":

* read the desktop session (``$HERMES_HOME/enterprise-auth.json``, 0600, written by the desktop
  on login) and ask the control plane's ``GET /me/bootstrap`` which chat models this account
  may call;
* write ONE named custom provider row (``providers.<key>``) whose ``base_url`` is the control
  plane's ``/v1`` gateway and whose bearer is a ``key_cmd`` — never an ``api_key``: the token
  stays in the session file and is re-minted per request, so ``config.yaml`` never holds a
  secret;
* option: point ``model`` at a gateway model (``--set-default``, or when no provider is set yet).

Idempotent. Nothing is written when there is no session, the session expired, or the catalog
has no visible chat model — an unreachable or unconfigured control plane must never break a
working local model setup.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from hermes_constants import get_hermes_home

PROVIDER_KEY = "linggen-enterprise"
PROVIDER_LABEL = "企业模型"
SESSION_FILE_NAME = "enterprise-auth.json"
SESSION_FILE_ENV = "LINGGEN_ENTERPRISE_AUTH_FILE"
TOKEN_HELPER_RELATIVE = ("bin", "enterprise-gateway-token")
_BOOTSTRAP_TIMEOUT_SECONDS = 10.0
# Model-section keys an earlier endpoint left behind; stale values would override this provider.
_MODEL_ENDPOINT_KEYS = ("base_url", "api_key", "key_env", "api_key_env", "api_mode")

# token helper written next to the session file; prints the session token as JSON for key_cmd
_TOKEN_HELPER_TEMPLATE = '''#!{python}
"""Print the LingGen enterprise session token for Hermes key_cmd.

Written by `hermes enterprise sync`; reads the desktop session file on every call so the
token is never copied into config.yaml. Prints JSON: access_token (+ expires_in).
"""

import json
import os
import sys
from datetime import datetime, timezone

SESSION_FILE = {session_file!r}
SESSION_FILE_ENV = {session_file_env!r}


def fail(reason):
    sys.stderr.write("enterprise token helper: " + reason + "\\n")
    raise SystemExit(1)


def main():
    path = os.environ.get(SESSION_FILE_ENV) or SESSION_FILE
    try:
        with open(path, encoding="utf-8") as handle:
            session = json.load(handle)
    except FileNotFoundError:
        fail("no session file at " + path)
    except (OSError, ValueError) as exc:
        fail("unreadable session file: " + str(exc))
    token = str(session.get("token") or "").strip()
    if not token:
        fail("session file carries no token")
    expires_at = str(session.get("expires_at") or "").strip()
    if not expires_at:
        print(json.dumps({{"access_token": token}}))
        return
    try:
        deadline = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        print(json.dumps({{"access_token": token}}))
        return
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        fail("session expired; sign in again")
    print(json.dumps({{"access_token": token, "expires_in": int(remaining)}}))


if __name__ == "__main__":
    main()
'''


class EnterpriseSyncError(RuntimeError):
    """A sync step could not complete; ``reason`` is the machine-readable code."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class EnterpriseSession:
    control_plane_url: str
    token: str
    expires_at: str


@dataclass(frozen=True)
class EnterpriseModel:
    name: str
    display_name: str


@dataclass(frozen=True)
class SyncResult:
    status: str
    message: str
    provider_key: str = PROVIDER_KEY
    base_url: str = ""
    models: tuple[EnterpriseModel, ...] = ()
    default_model: str | None = None
    default_applied: bool = False

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "message": self.message,
            "provider": {
                "key": self.provider_key,
                "label": PROVIDER_LABEL,
                "base_url": self.base_url,
                "models": [{"name": m.name, "display_name": m.display_name} for m in self.models],
            },
            "default_model": self.default_model,
            "default_applied": self.default_applied,
        }


def session_file_path(home: Path | None = None) -> Path:
    """Session file location: explicit env override → ``$HERMES_HOME/enterprise-auth.json``."""
    override = os.environ.get(SESSION_FILE_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return (home or get_hermes_home()) / SESSION_FILE_NAME


def token_helper_path(home: Path | None = None) -> Path:
    return (home or get_hermes_home()).joinpath(*TOKEN_HELPER_RELATIVE)


def session_expired(expires_at: str, now: datetime | None = None) -> bool:
    text = expires_at.strip()
    if not text:
        return False
    try:
        deadline = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return deadline <= (now or datetime.now(timezone.utc))


def load_session(path: Path) -> EnterpriseSession:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise EnterpriseSyncError("no-session", f"未找到企业登录会话：{path}") from None
    except (OSError, ValueError) as exc:
        raise EnterpriseSyncError("bad-session", f"企业登录会话无法读取：{exc}") from exc
    if not isinstance(raw, dict):
        raise EnterpriseSyncError("bad-session", "企业登录会话格式无效")
    token = str(raw.get("token") or "").strip()
    control_plane_url = str(raw.get("control_plane_url") or "").strip().rstrip("/")
    expires_at = str(raw.get("expires_at") or "").strip()
    if not token or not control_plane_url:
        raise EnterpriseSyncError("bad-session", "企业登录会话缺少 token 或控制面地址")
    if session_expired(expires_at):
        raise EnterpriseSyncError("expired-session", "企业登录会话已过期，请在灵畿α助手重新登录")
    return EnterpriseSession(control_plane_url=control_plane_url, token=token, expires_at=expires_at)


def fetch_bootstrap(session: EnterpriseSession, *, timeout: float = _BOOTSTRAP_TIMEOUT_SECONDS) -> dict:
    request = urllib.request.Request(
        f"{session.control_plane_url}/me/bootstrap",
        headers={"Authorization": f"Bearer {session.token}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise EnterpriseSyncError("bootstrap-failed", f"控制面 /me/bootstrap 返回 {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise EnterpriseSyncError("bootstrap-unreachable", f"无法连接控制面 {session.control_plane_url}：{exc}") from exc
    except ValueError as exc:
        raise EnterpriseSyncError("bootstrap-failed", f"控制面 /me/bootstrap 响应不是 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise EnterpriseSyncError("bootstrap-failed", "控制面 /me/bootstrap 响应格式无效")
    return payload


def gateway_models(payload: dict) -> tuple[EnterpriseModel, ...]:
    """Chat models the caller may use, in catalog order, deduped by name."""
    entries = payload.get("models")
    models: list[EnterpriseModel] = []
    seen: set[str] = set()
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        display = str(entry.get("display_name") or "").strip() or name
        models.append(EnterpriseModel(name=name, display_name=display))
    return tuple(models)


def write_token_helper(helper: Path, session_file: Path) -> None:
    """Write the key_cmd helper next to the session file (idempotent, 0700)."""
    body = _TOKEN_HELPER_TEMPLATE.format(
        python=sys.executable,
        session_file=str(session_file),
        session_file_env=SESSION_FILE_ENV,
    )
    helper.parent.mkdir(parents=True, exist_ok=True)
    if helper.exists() and helper.read_text(encoding="utf-8") == body:
        helper.chmod(0o700)
        return
    helper.write_text(body, encoding="utf-8")
    helper.chmod(0o700)


def key_cmd_for(helper: Path) -> str:
    """Shell command for config.yaml ``key_cmd``: current interpreter + helper path."""
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(helper))}"


def apply_provider(cfg: dict, *, base_url: str, models: tuple[EnterpriseModel, ...], key_cmd: str) -> bool:
    """Write/replace ``providers.<PROVIDER_KEY>``. Return whether the config changed.

    Mirrors the wizard's provider write: no synthesized ``api_key`` (the credential lives in
    ``key_cmd``), explicit ``models`` (the bootstrap catalogue is the authority on what this
    account may call, so the picker does not depend on a discovery round trip), and
    ``discover_models: false`` for the same reason.
    """
    providers = cfg.get("providers")
    if not isinstance(providers, dict):
        providers = {}
        cfg["providers"] = providers
    names = [m.name for m in models]
    desired = {
        "name": PROVIDER_LABEL,
        "base_url": base_url,
        "key_cmd": key_cmd,
        "default_model": names[0],
        "models": names,
        "discover_models": False,
    }
    if providers.get(PROVIDER_KEY) == desired:
        return False
    providers[PROVIDER_KEY] = desired
    return True


def provider_slug() -> str:
    """``model.provider`` value that resolves to this row."""
    from hermes_cli.providers import custom_provider_slug

    return custom_provider_slug(PROVIDER_LABEL, PROVIDER_KEY)


def _set_default_model(cfg: dict, model_name: str, slug: str) -> None:
    model = cfg.get("model")
    if not isinstance(model, dict):
        model = {"default": model} if isinstance(model, str) and model else {}
        cfg["model"] = model
    model["default"] = model_name
    model["provider"] = slug
    for key in _MODEL_ENDPOINT_KEYS:
        model.pop(key, None)


def sync(
    home: Path | None,
    *,
    set_default: bool = False,
    timeout: float = _BOOTSTRAP_TIMEOUT_SECONDS,
) -> SyncResult:
    """Fetch the catalog and write the provider row (+ optional default model)."""
    from hermes_cli.config import load_config, save_config

    resolved_home = home or get_hermes_home()
    session_file = session_file_path(resolved_home)
    session = load_session(session_file)
    payload = fetch_bootstrap(session, timeout=timeout)
    models = gateway_models(payload)
    base_url = f"{session.control_plane_url}/v1"
    if not models:
        return SyncResult(
            status="no-models",
            message="控制面未对该账号开放任何对话模型，本机模型配置未改动",
            base_url=base_url,
        )

    helper = token_helper_path(resolved_home)
    write_token_helper(helper, session_file)
    cfg = load_config()
    changed = apply_provider(cfg, base_url=base_url, models=models, key_cmd=key_cmd_for(helper))

    names = [m.name for m in models]
    slug = provider_slug()
    current = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    current_provider = str(current.get("provider") or "").strip()
    current_default = str(current.get("default") or "").strip()
    switch = set_default or current_provider in ("", slug)
    selected: str | None = None
    applied = False
    if switch:
        keep = current_provider == slug and current_default in names
        selected = current_default if keep else names[0]
        before = dict(current)
        _set_default_model(cfg, selected, slug)
        applied = cfg["model"] != before

    if changed or applied:
        save_config(cfg)
        if applied:
            from hermes_cli.auth import deactivate_provider

            deactivate_provider()

    status = "synced" if changed or applied else "unchanged"
    message = f"已接入企业模型 {len(names)} 个：{PROVIDER_LABEL} ({base_url})"
    return SyncResult(
        status=status,
        message=message,
        base_url=base_url,
        models=models,
        default_model=selected,
        default_applied=applied,
    )


def remove(home: Path | None = None) -> SyncResult:
    """Drop the provider row, its key_cmd helper, and a ``model`` that pointed at it."""
    from hermes_cli.config import load_config, save_config

    resolved_home = home or get_hermes_home()
    cfg = load_config()
    providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    row = providers.pop(PROVIDER_KEY, None)
    own_models = [str(n) for n in (row or {}).get("models", []) if n] if isinstance(row, dict) else []
    slug = provider_slug()
    model = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    applied = False
    if str(model.get("provider") or "").strip() == slug:
        for key in ("provider", *_MODEL_ENDPOINT_KEYS):
            model.pop(key, None)
        if str(model.get("default") or "").strip() in own_models:
            model.pop("default", None)
        applied = True
    changed = row is not None or applied
    if changed:
        save_config(cfg)
    helper = token_helper_path(resolved_home)
    try:
        helper.unlink()
    except FileNotFoundError:
        pass
    return SyncResult(
        status="removed" if changed else "unchanged",
        message="已移除企业模型配置" if changed else "本机没有企业模型配置",
        default_applied=applied,
    )


def has_provider(cfg: dict) -> bool:
    providers = cfg.get("providers")
    return isinstance(providers, dict) and PROVIDER_KEY in providers
