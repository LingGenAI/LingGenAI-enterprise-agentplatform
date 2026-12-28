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

Semantic vectors (V1.2): when the organization has an active embedding model
(:mod:`embeddings`), ingestion also stores an L2-normalized embedding per chunk
(``semantic_embedding`` / ``semantic_dim`` / ``semantic_model``) and retrieval
fuses semantic cosine (weight ``SEMANTIC_WEIGHT``) with the lexical hashing
score (weight ``LEXICAL_WEIGHT``). Chunks ingested before an embedding model
existed carry no semantic vector and score lexical-only until ``reindex_source``
re-embeds them; an embedding failure never blocks ingestion or retrieval.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import sqlite3
import struct
import uuid
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from .embeddings import EmbeddingUnavailable

EMBEDDING_DIM = 512
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_DOCX_XML_BYTES = 20 * 1024 * 1024
IMPORT_FORMATS = ("docx", "markdown", "txt")
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SEMANTIC_WEIGHT = 0.65
LEXICAL_WEIGHT = 0.35
CHUNK_SIZE = 480
CHUNK_OVERLAP = 60
MAX_DOCUMENT_CHARS = 200_000
MAX_TITLE_CHARS = 200
MAX_BATCH_FILES = 20
MAX_BATCH_BYTES = 10 * 1024 * 1024
MAX_PREVIEW_CHARS = 5_000
DEFAULT_PREVIEW_CHARS = 2_000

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
    semantic_chunks: int = 0


@dataclass(frozen=True, slots=True)
class IngestResult:
    """Outcome of ``add_document``: lexical chunks plus optional semantic vectors."""

    document_id: str
    chunk_count: int
    replaced: bool
    semantic_chunks: int = 0
    semantic_dim: int = 0
    semantic_model: str | None = None
    semantic_error: str | None = None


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


def pack_vector(vector: list[float]) -> bytes:
    """Pack an arbitrary-dimension float32 vector (semantic embeddings)."""

    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(blob: bytes, dim: int) -> tuple[float, ...]:
    if dim <= 0 or len(blob) != dim * 4:
        return ()
    return struct.unpack(f"<{dim}f", blob)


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
        semantic_chunks=row[8],
    )


_DOCUMENT_COLUMNS = (
    "d.id, d.source_id, d.title, d.char_count, d.chunk_count, d.created_by, "
    "d.created_at, d.updated_at, "
    "(SELECT COUNT(*) FROM kb_chunks c WHERE c.document_id = d.id AND c.semantic_dim > 0)"
)


def add_document(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    title: str,
    text: str,
    created_by: str | None = None,
    embed_many=None,
    semantic_model: str | None = None,
) -> IngestResult:
    """Add or replace (same title in the same source) one document.

    ``embed_many`` (optional) maps the chunk texts to L2-normalized semantic
    vectors; an :class:`EmbeddingUnavailable` from it degrades the ingest to
    lexical-only and is reported in ``semantic_error``.
    """

    clean_title = _validate_title(title)
    body = _validate_text(text)
    chunks = chunk_text(body)
    if not chunks:
        raise ValueError("text produced no chunks")
    semantic_vectors: list[list[float]] | None = None
    semantic_error: str | None = None
    if embed_many is not None:
        try:
            vectors = embed_many(chunks)
            if len(vectors) != len(chunks):
                raise EmbeddingUnavailable("embedding upstream returned an unexpected number of vectors")
            semantic_vectors = vectors
        except EmbeddingUnavailable as exc:
            semantic_error = str(exc)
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
                updated_at = CURRENT_TIMESTAMP, content = ?
            WHERE org_id = ? AND id = ?
            """,
            (len(body), len(chunks), created_by, body, org_id, document_id),
        )
    else:
        document_id = f"doc_{uuid.uuid4().hex}"
        conn.execute(
            """
            INSERT INTO kb_documents
                (id, org_id, source_id, title, char_count, chunk_count, created_by, content)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (document_id, org_id, source_id, clean_title, len(body), len(chunks), created_by, body),
        )
    semantic_dim = len(semantic_vectors[0]) if semantic_vectors else 0
    conn.executemany(
        """
        INSERT INTO kb_chunks
            (id, org_id, source_id, document_id, chunk_index, text, embedding, dim,
             semantic_embedding, semantic_dim, semantic_model)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                pack_vector(semantic_vectors[index]) if semantic_vectors else None,
                semantic_dim if semantic_vectors else 0,
                semantic_model if semantic_vectors else None,
            )
            for index, chunk in enumerate(chunks)
        ],
    )
    return IngestResult(
        document_id=document_id,
        chunk_count=len(chunks),
        replaced=replaced,
        semantic_chunks=len(chunks) if semantic_vectors else 0,
        semantic_dim=semantic_dim,
        semantic_model=semantic_model if semantic_vectors else None,
        semantic_error=semantic_error,
    )


def list_documents(conn: sqlite3.Connection, org_id: str, source_id: str) -> list[KbDocument]:
    rows = conn.execute(
        f"""
        SELECT {_DOCUMENT_COLUMNS} FROM kb_documents d
        WHERE d.org_id = ? AND d.source_id = ? ORDER BY d.title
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
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    query: str,
    top_k: int,
    semantic_query: list[float] | None = None,
) -> list[dict]:
    """Rank one source's chunks → ``[{text, score, source, lexical_score, semantic_score}]``.

    Without ``semantic_query`` the score is the lexical hashing cosine; with it
    the score fuses ``SEMANTIC_WEIGHT`` × semantic cosine (clipped at 0) and
    ``LEXICAL_WEIGHT`` × lexical cosine. Chunks that carry no semantic vector of
    the same dimension keep their lexical part only, scaled by the lexical weight.
    """

    query_vector = embed_text(query)
    semantic_dim = len(semantic_query) if semantic_query else 0
    has_lexical = any(query_vector)
    if not has_lexical and not semantic_dim:
        return []
    rows = conn.execute(
        """
        SELECT c.text, c.embedding, c.dim, c.semantic_embedding, c.semantic_dim,
               d.title, c.chunk_index
        FROM kb_chunks c
        JOIN kb_documents d ON d.id = c.document_id
        WHERE c.org_id = ? AND c.source_id = ?
        ORDER BY d.title, c.chunk_index
        """,
        (org_id, source_id),
    ).fetchall()
    scored: list[tuple[float, str, int, str, float, float | None]] = []
    for text, blob, dim, semantic_blob, chunk_semantic_dim, title, chunk_index in rows:
        lexical = 0.0
        if has_lexical and dim == EMBEDDING_DIM:
            vector = unpack_embedding(blob)
            if vector:
                lexical = sum(a * b for a, b in zip(query_vector, vector))
        semantic: float | None = None
        if semantic_dim and chunk_semantic_dim == semantic_dim and semantic_blob:
            semantic_vector = unpack_vector(semantic_blob, semantic_dim)
            if semantic_vector:
                semantic = sum(a * b for a, b in zip(semantic_query, semantic_vector))
        if semantic is None:
            fused = max(lexical, 0.0) if not semantic_dim else LEXICAL_WEIGHT * max(lexical, 0.0)
        else:
            fused = SEMANTIC_WEIGHT * max(semantic, 0.0) + LEXICAL_WEIGHT * max(lexical, 0.0)
        if fused > 0.0:
            scored.append((fused, title, chunk_index, text, lexical, semantic))
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    return [
        {
            "text": text,
            "score": round(fused, 4),
            "source": title,
            "lexical_score": round(lexical, 4),
            "semantic_score": round(semantic, 4) if semantic is not None else None,
        }
        for fused, title, _, text, lexical, semantic in scored[:top_k]
    ]


def retrieve_builtin(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    query: str,
    top_k: int,
    semantic_query: list[float] | None = None,
    semantic_model: str | None = None,
    semantic_error: str | None = None,
) -> tuple[list[dict], dict]:
    """Retrieve from a builtin source → ``(hits, raw)`` matching the proxy contract."""

    hits = search(
        conn,
        org_id=org_id,
        source_id=source_id,
        query=query,
        top_k=top_k,
        semantic_query=semantic_query,
    )
    hybrid = semantic_query is not None
    raw = {
        "engine": "hybrid-hashing+embedding" if hybrid else "builtin-hashing-vector",
        "dim": EMBEDDING_DIM,
        "hits": hits,
        "semantic_model": semantic_model,
        "semantic_error": semantic_error,
    }
    return hits, raw


def _apply_semantic_vectors(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    rows: list[tuple],
    embed_many,
    semantic_model: str,
) -> dict:
    """Embed ``rows`` (``SELECT id, text``) and write the vectors back (all-or-nothing).

    Vectors are computed before any write, so an :class:`EmbeddingUnavailable`
    leaves the stored vectors untouched. Returns
    ``{chunks, semantic_chunks, semantic_dim, semantic_model}``.
    """

    if not rows:
        return {
            "chunks": 0,
            "semantic_chunks": 0,
            "semantic_dim": 0,
            "semantic_model": semantic_model,
        }
    vectors = embed_many([row[1] for row in rows])
    if len(vectors) != len(rows):
        raise EmbeddingUnavailable("embedding upstream returned an unexpected number of vectors")
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1:
        raise EmbeddingUnavailable("embedding upstream returned inconsistent dimensions")
    dim = dimensions.pop()
    conn.executemany(
        """
        UPDATE kb_chunks
        SET semantic_embedding = ?, semantic_dim = ?, semantic_model = ?
        WHERE id = ? AND org_id = ?
        """,
        [
            (pack_vector(vector), dim, semantic_model, row[0], org_id)
            for row, vector in zip(rows, vectors)
        ],
    )
    return {
        "chunks": len(rows),
        "semantic_chunks": len(rows),
        "semantic_dim": dim,
        "semantic_model": semantic_model,
    }


def reindex_source(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    embed_many,
    semantic_model: str,
) -> dict:
    """Recompute semantic vectors for every chunk of one source (all-or-nothing)."""

    rows = conn.execute(
        """
        SELECT id, text FROM kb_chunks
        WHERE org_id = ? AND source_id = ?
        ORDER BY document_id, chunk_index
        """,
        (org_id, source_id),
    ).fetchall()
    return _apply_semantic_vectors(
        conn, org_id=org_id, rows=rows, embed_many=embed_many, semantic_model=semantic_model
    )


def reindex_document(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    document_id: str,
    embed_many,
    semantic_model: str,
) -> dict | None:
    """Recompute semantic vectors for one document's chunks (all-or-nothing).

    Returns ``None`` when the document is not in ``source_id``; otherwise
    ``{chunks, semantic_chunks, semantic_dim, semantic_model}``.
    """

    exists = conn.execute(
        "SELECT 1 FROM kb_documents WHERE org_id = ? AND source_id = ? AND id = ?",
        (org_id, source_id, document_id),
    ).fetchone()
    if exists is None:
        return None
    rows = conn.execute(
        """
        SELECT id, text FROM kb_chunks
        WHERE org_id = ? AND source_id = ? AND document_id = ?
        ORDER BY chunk_index
        """,
        (org_id, source_id, document_id),
    ).fetchall()
    return _apply_semantic_vectors(
        conn, org_id=org_id, rows=rows, embed_many=embed_many, semantic_model=semantic_model
    )


def _content_from_chunks(
    conn: sqlite3.Connection, org_id: str, source_id: str, document_id: str
) -> str:
    """Reassemble a legacy document's text from its chunks (documents ingested before
    the ``content`` column existed) — chunk overlap stripped where it can be matched."""

    chunks = [
        row[0]
        for row in conn.execute(
            """
            SELECT text FROM kb_chunks
            WHERE org_id = ? AND source_id = ? AND document_id = ?
            ORDER BY chunk_index
            """,
            (org_id, source_id, document_id),
        ).fetchall()
    ]
    assembled = ""
    for chunk in chunks:
        if not chunk:
            continue
        if not assembled:
            assembled = chunk
            continue
        limit = min(CHUNK_OVERLAP, len(assembled), len(chunk))
        overlap = 0
        for size in range(limit, 0, -1):
            if assembled.endswith(chunk[:size]):
                overlap = size
                break
        assembled += chunk[overlap:] if overlap else "\n" + chunk
    return assembled


def preview_document(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    document_id: str,
    offset: int = 0,
    limit: int = DEFAULT_PREVIEW_CHARS,
) -> dict | None:
    """Document metadata plus the ``[offset, offset + limit)`` window of its text.

    ``content`` is stored from migration v28 on; documents ingested earlier fall
    back to their chunk texts. ``None`` when the document is not in ``source_id``.
    """

    row = conn.execute(
        f"""
        SELECT {_DOCUMENT_COLUMNS}, d.content FROM kb_documents d
        WHERE d.org_id = ? AND d.source_id = ? AND d.id = ?
        """,
        (org_id, source_id, document_id),
    ).fetchone()
    if row is None:
        return None
    document = _document_from_row(row)
    content = row[9] or _content_from_chunks(conn, org_id, source_id, document_id)
    total = len(content)
    start = min(max(offset, 0), total)
    end = min(start + limit, total)
    return {
        **serialize_document(document),
        "offset": start,
        "limit": limit,
        "total_chars": total,
        "text": content[start:end],
        "has_more": end < total,
        "next_offset": end if end < total else None,
    }


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text.replace("\r\n", "\n").replace("\r", "\n").strip()
    raise ValueError("text file must be encoded as UTF-8 or GB18030")


def _docx_paragraph_text(paragraph: ElementTree.Element) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == f"{_W_NS}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{_W_NS}tab":
            parts.append("\t")
        elif node.tag in (f"{_W_NS}br", f"{_W_NS}cr"):
            parts.append("\n")
    return "".join(parts)


def _docx_lines(element: ElementTree.Element) -> list[str]:
    """Flatten a WordprocessingML body: paragraphs (incl. tables) → text lines.

    A paragraph's runs are concatenated; table rows become ``cell | cell`` lines.
    Nested paragraphs (text boxes inside a run) are not walked separately so
    their text appears exactly once, inline in the owning paragraph.
    """

    if element.tag == f"{_W_NS}p":
        return [_docx_paragraph_text(element)]
    if element.tag == f"{_W_NS}tbl":
        lines: list[str] = []
        for row in element.findall(f"{_W_NS}tr"):
            cells = []
            for cell in row.findall(f"{_W_NS}tc"):
                cell_text = " ".join(line for line in _docx_lines(cell) if line)
                if cell_text:
                    cells.append(cell_text)
            if cells:
                lines.append(" | ".join(cells))
        return lines
    lines = []
    for child in element:
        lines.extend(_docx_lines(child))
    return lines


def _extract_docx(content: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise ValueError("invalid docx file: not a zip archive") from exc
    with archive:
        try:
            info = archive.getinfo("word/document.xml")
        except KeyError as exc:
            raise ValueError("invalid docx file: word/document.xml is missing") from exc
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise ValueError("invalid docx file: document.xml is too large")
        try:
            root = ElementTree.fromstring(archive.read(info))
        except ElementTree.ParseError as exc:
            raise ValueError("invalid docx file: document.xml is not valid XML") from exc
    body = root.find(f"{_W_NS}body")
    lines = _docx_lines(body if body is not None else root)
    text = "\n".join(line.strip() for line in lines if line.strip())
    if not text:
        raise ValueError("docx file contains no extractable text")
    return text


def extract_text(filename: str, content: bytes) -> tuple[str, str]:
    """Extract plain text from an uploaded document → ``(format, text)``.

    Supports ``.docx`` (stdlib zip + WordprocessingML), ``.md`` / ``.markdown``
    (stored as plain text, line endings normalized) and ``.txt`` (UTF-8 or
    GB18030). Raises ``ValueError`` for unsupported / oversized / broken files.
    """

    if len(content) > MAX_IMPORT_BYTES:
        raise ValueError(f"file exceeds the {MAX_IMPORT_BYTES} byte import limit")
    extension = os.path.splitext(filename)[1].lower()
    if extension == ".docx":
        return "docx", _extract_docx(content)
    if extension in (".md", ".markdown"):
        return "markdown", _decode_text(content)
    if extension == ".txt":
        return "txt", _decode_text(content)
    raise ValueError(
        f"unsupported document format {extension or '(none)'} (supported: .docx, .md, .markdown, .txt)"
    )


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
        "semantic_chunks": document.semantic_chunks,
    }


__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "DEFAULT_PREVIEW_CHARS",
    "EMBEDDING_DIM",
    "IMPORT_FORMATS",
    "LEXICAL_WEIGHT",
    "MAX_BATCH_BYTES",
    "MAX_BATCH_FILES",
    "MAX_DOCUMENT_CHARS",
    "MAX_DOCX_XML_BYTES",
    "MAX_IMPORT_BYTES",
    "MAX_PREVIEW_CHARS",
    "MAX_TITLE_CHARS",
    "SEMANTIC_WEIGHT",
    "IngestResult",
    "KbDocument",
    "add_document",
    "chunk_text",
    "delete_document",
    "document_counts",
    "embed_text",
    "extract_text",
    "list_documents",
    "pack_embedding",
    "pack_vector",
    "preview_document",
    "reindex_document",
    "reindex_source",
    "retrieve_builtin",
    "search",
    "serialize_document",
    "unpack_embedding",
    "unpack_vector",
]
