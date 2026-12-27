"""Organization embedding model calls for the builtin knowledge base (V1.2).

An embedding model is a model-catalog entry with ``kind = "embedding"``: its
``upstream_url`` is an OpenAI-compatible ``/embeddings`` endpoint and it draws
keys from the org credential pool of its ``provider`` (the same pool as chat
models; the knowledge base belongs to the organization, so personal keys never
apply). The first active embedding model of the org, ordered by name, is used.

Semantic vectors are optional: when no active embedding model exists, or the
upstream call fails, the builtin knowledge base keeps answering from its local
hashing vectors alone and the caller records the degradation
(``semantic_error``).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import ControlPlaneConfig
from .credentials import CredentialCipher, PoolEmptyError, acquire_credential
from .model_catalog import ModelEntry, list_active_models

EMBEDDING_BATCH_SIZE = 16
EMBEDDING_TIMEOUT_SECONDS = 60
MAX_INPUT_CHARS = 8000


class EmbeddingUnavailable(Exception):
    """No embedding vector could be produced (config, pool or upstream problem)."""


@dataclass(frozen=True, slots=True)
class SemanticQuery:
    """Result of embedding a retrieval query: vector or the reason it is missing."""

    vector: list[float] | None
    model: str | None
    error: str | None


def active_embedding_model(conn: sqlite3.Connection, org_id: str) -> ModelEntry | None:
    """First active ``kind = "embedding"`` entry of the org (ordered by name)."""

    for entry in list_active_models(conn, org_id):
        if entry.kind == "embedding":
            return entry
    return None


def _post_json(url: str, payload: dict, headers: dict[str, str]) -> dict:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urlopen(request, timeout=EMBEDDING_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _normalize(vector: list[float]) -> list[float]:
    norm_sq = sum(value * value for value in vector)
    if norm_sq <= 0.0:
        raise ValueError("embedding vector is empty")
    inverse = 1.0 / norm_sq**0.5
    return [value * inverse for value in vector]


def _parse_embeddings(response: dict, expected: int) -> list[list[float]]:
    """Validate the OpenAI ``{"data":[{"index","embedding"}]}`` shape → unit vectors."""

    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, list) or len(data) != expected:
        raise ValueError("embedding upstream returned an unexpected number of vectors")
    ordered: list[list[float] | None] = [None] * expected
    for position, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError("embedding upstream returned a malformed item")
        slot = item.get("index", position)
        if not isinstance(slot, int) or not 0 <= slot < expected or ordered[slot] is not None:
            raise ValueError("embedding upstream returned a malformed index")
        vector = item.get("embedding")
        if (
            not isinstance(vector, list)
            or not vector
            or not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in vector)
        ):
            raise ValueError("embedding upstream returned a malformed vector")
        ordered[slot] = _normalize([float(value) for value in vector])
    return [vector for vector in ordered if vector is not None]


def embed_texts(
    conn: sqlite3.Connection,
    settings: ControlPlaneConfig,
    *,
    org_id: str,
    model: ModelEntry,
    texts: list[str],
) -> list[list[float]]:
    """Embed ``texts`` with ``model`` → L2-normalized vectors, same order as input.

    Raises :class:`EmbeddingUnavailable` on any credential, upstream or parse
    failure. Inputs are truncated to ``MAX_INPUT_CHARS`` characters and sent in
    batches of ``EMBEDDING_BATCH_SIZE``.
    """

    if not texts:
        return []
    try:
        cipher = CredentialCipher.from_config(settings.credential_encryption_key)
    except ValueError as exc:
        raise EmbeddingUnavailable(str(exc)) from exc
    try:
        credential = acquire_credential(conn, cipher, org_id=org_id, provider=model.provider)
    except PoolEmptyError as exc:
        raise EmbeddingUnavailable(str(exc)) from exc
    headers = {"Authorization": f"Bearer {credential.secret}"}
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = [text[:MAX_INPUT_CHARS] for text in texts[start : start + EMBEDDING_BATCH_SIZE]]
        payload = {"model": model.upstream_model, "input": batch}
        try:
            response = _post_json(model.upstream_url, payload, headers)
        except HTTPError as exc:
            raise EmbeddingUnavailable(
                f"embedding upstream returned HTTP {exc.code}"
            ) from exc
        except (URLError, OSError, ValueError) as exc:
            raise EmbeddingUnavailable("embedding upstream request failed") from exc
        try:
            vectors.extend(_parse_embeddings(response, len(batch)))
        except ValueError as exc:
            raise EmbeddingUnavailable(str(exc)) from exc
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1:
        raise EmbeddingUnavailable("embedding upstream returned inconsistent dimensions")
    return vectors


def semantic_query(
    conn: sqlite3.Connection,
    settings: ControlPlaneConfig,
    *,
    org_id: str,
    query: str,
) -> SemanticQuery:
    """Embed one retrieval query when an embedding model is active; never raises."""

    model = active_embedding_model(conn, org_id)
    if model is None:
        return SemanticQuery(vector=None, model=None, error=None)
    try:
        vectors = embed_texts(conn, settings, org_id=org_id, model=model, texts=[query])
    except EmbeddingUnavailable as exc:
        return SemanticQuery(vector=None, model=model.name, error=str(exc))
    return SemanticQuery(vector=vectors[0], model=model.name, error=None)


__all__ = [
    "EMBEDDING_BATCH_SIZE",
    "EMBEDDING_TIMEOUT_SECONDS",
    "MAX_INPUT_CHARS",
    "EmbeddingUnavailable",
    "SemanticQuery",
    "active_embedding_model",
    "embed_texts",
    "semantic_query",
]
