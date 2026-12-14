"""OIDC relying-party flow: authorization URL, code exchange, id_token checks.

The two network seams (``http_post`` for the token endpoint, ``http_get`` for
the JWKS document) are injected callables so tests never leave the machine and
the enterprise can pin its own transport. Verification enforces signature,
issuer, audience, expiry and the one-time nonce from the login request.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import jwt

from .config import OIDCConfig

HttpPost = Callable[[str, dict[str, str]], dict]
HttpGet = Callable[[str], dict]

_ALLOWED_ALGORITHMS = ("RS256", "ES256")
_TIMEOUT_SECONDS = 10


def urllib_post(url: str, form: dict[str, str]) -> dict:
    request = Request(
        url,
        data=urlencode(form).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def urllib_get(url: str) -> dict:
    with urlopen(url, timeout=_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def authorization_url(config: OIDCConfig, *, state: str, nonce: str) -> str:
    query = urlencode(
        {
            "response_type": "code",
            "client_id": config.client_id,
            "redirect_uri": config.redirect_uri,
            "scope": " ".join(config.scopes),
            "state": state,
            "nonce": nonce,
        }
    )
    return f"{config.authorization_endpoint}?{query}"


def exchange_code(config: OIDCConfig, code: str, http_post: HttpPost) -> str:
    payload = http_post(
        config.token_endpoint,
        {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "redirect_uri": config.redirect_uri,
        },
    )
    id_token = payload.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise ValueError("token response is missing id_token")
    return id_token


def _signing_key(jwks: dict, kid: str | None, algorithm: str):
    for material in jwks.get("keys", []):
        if kid is not None and material.get("kid") != kid:
            continue
        return jwt.PyJWK(material, algorithm=algorithm).key
    raise ValueError("no matching JWKS key for the id_token")


def decode_id_token(
    config: OIDCConfig,
    id_token: str,
    *,
    nonce: str,
    http_get: HttpGet,
) -> dict:
    """Verify signature, iss/aud/exp and the login request's nonce."""

    header = jwt.get_unverified_header(id_token)
    algorithm = header.get("alg")
    if algorithm not in _ALLOWED_ALGORITHMS:
        raise ValueError(f"disallowed id_token algorithm: {algorithm}")
    key = _signing_key(http_get(config.jwks_uri), header.get("kid"), algorithm)
    claims = jwt.decode(
        id_token,
        key=key,
        algorithms=[algorithm],
        audience=config.client_id,
        issuer=config.issuer,
    )
    if claims.get("nonce") != nonce:
        raise ValueError("id_token nonce does not match the login request")
    return claims


@dataclass(frozen=True, slots=True)
class MappedIdentity:
    org_id: str
    subject: str
    username: str
    roles: frozenset[str]


def map_claims(config: OIDCConfig, claims: dict) -> MappedIdentity:
    """Map IdP org_id/groups claims onto an organization and role names (R4.1)."""

    subject = claims.get("sub")
    org_id = claims.get(config.org_claim)
    if not subject or not org_id:
        raise ValueError("id_token is missing sub or the organization claim")
    username = (
        claims.get(config.username_claim) or claims.get("email") or subject
    )
    groups = claims.get(config.groups_claim) or []
    if not isinstance(groups, list):
        groups = [groups]
    roles = frozenset(
        config.role_map[group] for group in groups if group in config.role_map
    )
    return MappedIdentity(
        org_id=str(org_id),
        subject=str(subject),
        username=str(username),
        roles=roles or frozenset({config.default_role}),
    )


__all__ = [
    "HttpGet",
    "HttpPost",
    "MappedIdentity",
    "authorization_url",
    "decode_id_token",
    "exchange_code",
    "map_claims",
    "urllib_get",
    "urllib_post",
]
