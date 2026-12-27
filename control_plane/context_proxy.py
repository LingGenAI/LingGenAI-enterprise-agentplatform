"""Upstream request/response shaping for context-source retrieval (V1.1 B9).

The gateway takes one canonical retrieve payload (``query``, ``top_k``) and each
source ``kind`` maps it onto its own upstream schema:

- ``http``:    POST ``endpoint_url`` with ``{"query", "top_k"}``; the upstream
               JSON is returned as ``raw`` and, when it carries a
               ``hits``/``results``/``chunks``/``documents`` list, normalized
               into ``hits``.
- ``ragflow``: POST the RAGFlow retrieval endpoint with ``{"question",
               "dataset_ids", "top_k"}`` (dataset ids from ``options``); hits
               come from ``data.chunks``.
- ``dify``:    POST the Dify dataset retrieve endpoint with ``{"query",
               "retrieval_model": {...}}`` (``retrieval_model`` from ``options``
               with ``top_k`` applied); hits come from ``records[].segment``.

Every normalized hit is ``{"text", "score", "source"}`` with unknown parts
``None``. Normalization never raises on an unexpected upstream shape: it
returns no hits and callers still pass the untouched ``raw`` body back.
"""

from __future__ import annotations

import json

MAX_QUERY_CHARS = 4000
MAX_TOP_K = 20


def validate_query(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ValueError("query must not be empty")
    if len(clean) > MAX_QUERY_CHARS:
        raise ValueError(f"query must be at most {MAX_QUERY_CHARS} characters")
    return clean


def validate_top_k(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_TOP_K:
        raise ValueError(f"top_k must be an integer between 1 and {MAX_TOP_K}")
    return value


def build_retrieve_request(
    kind: str,
    endpoint_url: str,
    options_text: str,
    secret: str | None,
    query: str,
    top_k: int,
) -> tuple[str, dict, dict[str, str]]:
    """Return ``(url, json_payload, headers)`` for one upstream retrieval call."""

    try:
        options = json.loads(options_text or "{}")
    except json.JSONDecodeError:
        options = {}
    if not isinstance(options, dict):
        options = {}
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    if kind == "ragflow":
        dataset_ids = [item for item in options.get("dataset_ids") or [] if isinstance(item, str)]
        payload: dict = {"question": query, "dataset_ids": dataset_ids, "top_k": top_k}
    elif kind == "dify":
        retrieval_model = options.get("retrieval_model")
        retrieval_model = dict(retrieval_model) if isinstance(retrieval_model, dict) else {}
        retrieval_model["top_k"] = top_k
        payload = {"query": query, "retrieval_model": retrieval_model}
    else:
        payload = {"query": query, "top_k": top_k}
    return endpoint_url, payload, headers


def normalize_retrieve_response(kind: str, body: object) -> list[dict]:
    """Map an upstream response body onto ``[{"text", "score", "source"}]``."""

    if kind == "ragflow":
        return _ragflow_hits(body)
    if kind == "dify":
        return _dify_hits(body)
    return _generic_hits(body)


def _ragflow_hits(body: object) -> list[dict]:
    data = body.get("data") if isinstance(body, dict) else None
    chunks = data.get("chunks") if isinstance(data, dict) else None
    if not isinstance(chunks, list):
        return []
    hits = []
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        source = chunk.get("document_keyword") or chunk.get("document_id") or chunk.get("document_name")
        hits.append(_hit(chunk.get("content"), chunk.get("similarity"), source))
    return hits


def _dify_hits(body: object) -> list[dict]:
    records = body.get("records") if isinstance(body, dict) else None
    if not isinstance(records, list):
        return []
    hits = []
    for record in records:
        if not isinstance(record, dict):
            continue
        segment = record.get("segment") if isinstance(record.get("segment"), dict) else {}
        document = segment.get("document") if isinstance(segment.get("document"), dict) else {}
        hits.append(_hit(segment.get("content"), record.get("score"), document.get("name")))
    return hits


def _generic_hits(body: object) -> list[dict]:
    items = body
    if isinstance(body, dict):
        items = None
        for key in ("hits", "results", "chunks", "documents"):
            candidate = body.get(key)
            if isinstance(candidate, list):
                items = candidate
                break
        if items is None:
            return []
    if not isinstance(items, list):
        return []
    return [_generic_hit(item) for item in items]


def _generic_hit(item: object) -> dict:
    if isinstance(item, dict):
        text = item.get("text")
        if text is None:
            text = item.get("content")
        if text is None:
            text = item.get("chunk")
        if text is not None and not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        score = item.get("score") if "score" in item else item.get("similarity")
        source = item.get("source") or item.get("title") or item.get("document") or item.get("doc")
        return _hit(text, score, source if isinstance(source, str) else None)
    if isinstance(item, str):
        return {"text": item, "score": None, "source": None}
    return {"text": json.dumps(item, ensure_ascii=False), "score": None, "source": None}


def _hit(text: object, score: object, source: object) -> dict:
    return {
        "text": text if isinstance(text, str) else ("" if text is None else str(text)),
        "score": score if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
        "source": source if isinstance(source, str) and source else None,
    }


__all__ = [
    "MAX_QUERY_CHARS",
    "MAX_TOP_K",
    "build_retrieve_request",
    "normalize_retrieve_response",
    "validate_query",
    "validate_top_k",
]
