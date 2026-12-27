"""Built-in vector knowledge base: document chunks stored in SQLite with local embeddings (V1.1 B9).

A context source with ``kind = "builtin"`` needs no upstream retrieval service:
org admins upload documents through the control plane and the server answers
retrieval locally.

Embedding model
---------------
Offline, deterministic and dependency-free: a **hashing vector space model**.
Text is turned into features (ASCII words + CJK character bigrams), each
feature is signed-hashed into a fixed ``EMBEDDING_DIM``-dimension vector with
sub-linear term frequency weights and L2-normalized. Cosine similarity then
ranks chunks — a classic lexical vector-space retrieval that works for Chinese
without any model download. It is *not* a semantic embedding model: paraphrase
matching is limited to shared surface n-grams.

Chunking
--------
``chunk_text`` splits on a fixed window (``CHUNK_SIZE`` chars with
``CHUNK_OVERLAP``) and prefers a natural break (newline, sentence end) in the
tail of the window.

All write helpers run on the caller's connection and do not commit; every
query is scoped by ``org_id``.
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
import struct
import uuid
from dataclasses import dataclass

EMBEDDING_DIM = 512
CHUNK_SIZE = 480
CHUNK_OVERLAP = 60
MAX_DOCUMENT_CHARS = 200_000
MAX_TITLE_CHARS = 200

_WORD_RE = re.compile(r"[a-z0-9]+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_BREAKS = ("\n", "。", "！", "？", "；", ". ", "! ", "? ", "; ")


@dataclass(frozen=True, slots=True)
class KbDocument:
    id: str
    source_id: str
    title: str
    char_count: int
    chunk_count: int
    created_by: str | None
    created_at: str
    updated_at: str


# --- embedding ---------------------------------------------------------------


def _features(text: str) -> list[str]:
    lower = text.lower()
    features = ["w:" + word for word in _WORD_RE.findall(lower) if len(word) >= 2]
    for run in _CJK_RE.findall(lower):
        if len(run) == 1:
            features.append("c:" + run)
        else:
            features.extend("c:" + run[index : index + 2] for index in range(len(run) - 1))
    return features


def embed_text(text: str) -> list[float]:
    """Deterministic hashing embedding of ``text`` (unit vector, length EMBEDDING_DIM)."""

    counts: dict[str, int] = {}
    for feature in _features(text):
        counts[feature] = counts.get(feature, 0) + 1
    accumulator: dict[int, float] = {}
    for feature, count in counts.items():
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        index = value % EMBEDDING_DIM
        sign = 1.0 if (value >> 63) & 1 else -1.0
        weight = sign * (1.0 + math.log(count))
        accumulator[index] = accumulator.get(index, 0.0) + weight
    vector = [0.0] * EMBEDDING_DIM
    norm_sq = 0.0
    for index, weight in accumulator.items():
        vector[index] = weight
        norm_sq += weight * weight
    if norm_sq <= 0.0:
        return vector
    inverse = 1.0 / math.sqrt(norm_sq)
    return [weight * inverse for weight in vector]


def pack_embedding(vector: list[float]) -> bytes:
    return struct.pack(f"<{EMBEDDING_DIM}f", *vector)


def unpack_embedding(blob: bytes) -> tuple[float, ...]:
    if len(blob) != EMBEDDING_DIM * 4:
        return ()
    return struct.unpack(f"<{EMBEDDING_DIM}f", blob)


# --- chunking ----------------------------------------------------------------


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split ``text`` into overlapping windows, preferring natural boundaries."""

    clean = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return []
    chunks: list[str] = []
    start = 0
    total = len(clean)
    while start < total:
        end = min(start + size, total)
        if end < total:
            window = clean[start:end]
            cut = max(window.rfind(marker) for marker in _BREAKS)
            if cut >= int(size * 0.6):
                end = start + cut + (2 if window[cut : cut + 2] in (". ", "! ", "? ", "; ") else 1)
        piece = clean[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= total:
            break
        start = max(end - overlap, start + 1)
    return chunks


# --- documents ---------------------------------------------------------------


def _validate_title(title: str) -> str:
    clean = (title or "").strip()
    if not clean:
        raise ValueError("title must not be empty")
    if len(clean) > MAX_TITLE_CHARS:
        raise ValueError(f"title must be at most {MAX_TITLE_CHARS} characters")
    return clean


def _validate_text(text: str) -> str:
    body = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        raise ValueError("text must not be empty")
    if len(body) > MAX_DOCUMENT_CHARS:
        raise ValueError(f"text must be at most {MAX_DOCUMENT_CHARS} characters")
    return body


def _document_from_row(row: tuple) -> KbDocument:
    return KbDocument(
        id=row[0],
        source_id=row[1],
        title=row[2],
        char_count=row[3],
        chunk_count=row[4],
        created_by=row[5],
        created_at=row[6],
        updated_at=row[7],
    )


_DOCUMENT_COLUMNS = (
    "id, source_id, title, char_count, chunk_count, created_by, created_at, updated_at"
)


def add_document(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    title: str,
    text: str,
    created_by: str | None = None,
) -> tuple[str, int, bool]:
    """Add or replace (same title in the same source) one document.

    Returns ``(document_id, chunk_count, replaced)``.
    """

    clean_title = _validate_title(title)
    body = _validate_text(text)
    chunks = chunk_text(body)
    if not chunks:
        raise ValueError("text produced no chunks")
    existing = conn.execute(
        "SELECT id FROM kb_documents WHERE org_id = ? AND source_id = ? AND title = ?",
        (org_id, source_id, clean_title),
    ).fetchone()
    replaced = existing is not None
    if existing is not None:
        document_id = existing[0]
        conn.execute(
            "DELETE FROM kb_chunks WHERE org_id = ? AND document_id = ?", (org_id, document_id)
        )
        conn.execute(
            """
            UPDATE kb_documents
            SET char_count = ?, chunk_count = ?, created_by = COALESCE(?, created_by),
                updated_at = CURRENT_TIMESTAMP
            WHERE org_id = ? AND id = ?
            """,
            (len(body), len(chunks), created_by, org_id, document_id),
        )
    else:
        document_id = f"doc_{uuid.uuid4().hex}"
        conn.execute(
            """
            INSERT INTO kb_documents
                (id, org_id, source_id, title, char_count, chunk_count, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (document_id, org_id, source_id, clean_title, len(body), len(chunks), created_by),
        )
    conn.executemany(
        """
        INSERT INTO kb_chunks
            (id, org_id, source_id, document_id, chunk_index, text, embedding, dim)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                f"chk_{uuid.uuid4().hex}",
                org_id,
                source_id,
                document_id,
                index,
                chunk,
                pack_embedding(embed_text(chunk)),
                EMBEDDING_DIM,
            )
            for index, chunk in enumerate(chunks)
        ],
    )
    return document_id, len(chunks), replaced


def list_documents(conn: sqlite3.Connection, org_id: str, source_id: str) -> list[KbDocument]:
    rows = conn.execute(
        f"""
        SELECT {_DOCUMENT_COLUMNS} FROM kb_documents
        WHERE org_id = ? AND source_id = ? ORDER BY title
        """,
        (org_id, source_id),
    ).fetchall()
    return [_document_from_row(row) for row in rows]


def delete_document(conn: sqlite3.Connection, org_id: str, source_id: str, document_id: str) -> bool:
    conn.execute(
        "DELETE FROM kb_chunks WHERE org_id = ? AND source_id = ? AND document_id = ?",
        (org_id, source_id, document_id),
    )
    cursor = conn.execute(
        "DELETE FROM kb_documents WHERE org_id = ? AND source_id = ? AND id = ?",
        (org_id, source_id, document_id),
    )
    return cursor.rowcount > 0


def document_counts(conn: sqlite3.Connection, org_id: str) -> dict[str, int]:
    """``source_id -> document count`` for the org (used by listings)."""

    rows = conn.execute(
        "SELECT source_id, COUNT(*) FROM kb_documents WHERE org_id = ? GROUP BY source_id",
        (org_id,),
    ).fetchall()
    return {row[0]: row[1] for row in rows}


# --- retrieval ---------------------------------------------------------------


def search(
    conn: sqlite3.Connection, *, org_id: str, source_id: str, query: str, top_k: int
) -> list[dict]:
    """Cosine similarity over one source's chunks → ``[{text, score, source}]``."""

    query_vector = embed_text(query)
    if not any(query_vector):
        return []
    rows = conn.execute(
        """
        SELECT c.text, c.embedding, c.dim, d.title, c.chunk_index
        FROM kb_chunks c
        JOIN kb_documents d ON d.id = c.document_id
        WHERE c.org_id = ? AND c.source_id = ?
        ORDER BY d.title, c.chunk_index
        """,
        (org_id, source_id),
    ).fetchall()
    scored: list[tuple[float, str, int, str]] = []
    for text, blob, dim, title, chunk_index in rows:
        if dim != EMBEDDING_DIM:
            continue
        vector = unpack_embedding(blob)
        if not vector:
            continue
        score = sum(a * b for a, b in zip(query_vector, vector))
        if score > 0.0:
            scored.append((score, title, chunk_index, text))
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    return [
        {"text": text, "score": round(score, 4), "source": title}
        for score, title, _, text in scored[:top_k]
    ]


def retrieve_builtin(
    conn: sqlite3.Connection, *, org_id: str, source_id: str, query: str, top_k: int
) -> tuple[list[dict], dict]:
    """Retrieve from a builtin source → ``(hits, raw)`` matching the proxy contract."""

    hits = search(conn, org_id=org_id, source_id=source_id, query=query, top_k=top_k)
    raw = {"engine": "builtin-hashing-vector", "dim": EMBEDDING_DIM, "hits": hits}
    return hits, raw


def serialize_document(document: KbDocument) -> dict:
    return {
        "id": document.id,
        "source_id": document.source_id,
        "title": document.title,
        "char_count": document.char_count,
        "chunk_count": document.chunk_count,
        "created_by": document.created_by,
        "created_at": document.created_at,
        "updated_at": document.updated_at,
    }


__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "EMBEDDING_DIM",
    "MAX_DOCUMENT_CHARS",
    "MAX_TITLE_CHARS",
    "KbDocument",
    "add_document",
    "chunk_text",
    "delete_document",
    "document_counts",
    "embed_text",
    "list_documents",
    "pack_embedding",
    "retrieve_builtin",
    "search",
    "serialize_document",
    "unpack_embedding",
]
