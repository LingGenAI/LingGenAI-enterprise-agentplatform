"""Admin + gateway routes for the enterprise context service (V1.1 B9/B5).

Admin surface (dashboard session + ``context.manage``):

* ``GET/POST /context-sources``, ``POST /context-sources/{id}``,
  ``POST /context-sources/{id}/status`` — the org's knowledge-source registry
  (RAGFlow / Dify / plain HTTP retrieval endpoints). The upstream credential is
  stored Fernet-encrypted and never returned; responses carry ``has_secret``
  and ``key_hint`` (last 4 characters) only.
* ``GET/POST /mcp-servers``, ``POST /mcp-servers/{id}``,
  ``POST /mcp-servers/{id}/status`` — the org's MCP tool directory (B5).

Gateway surface (dashboard session or PAT via ``verify_gateway_token`` +
``agent.use``):

* ``GET /context/sources`` — active sources visible to the caller's roles.
* ``POST /context/sources/{id}/retrieve`` — proxy one retrieval to the
  upstream (payload shaped by ``context_proxy``; the upstream credential is
  injected server-side, so agents never see it). Audited as
  ``context.retrieve`` without the query text; bumps ``use_count`` and
  ``last_used_at``.
* ``GET /context/tools`` — active MCP servers visible to the caller's roles.

Gateway routes answer 401 for an unknown/expired bearer, 403 without
``agent.use``, and 404 for a source outside the caller's org, disabled, or
hidden by its role allow-list (invisible == absent).
"""

from __future__ import annotations

import base64
import binascii
import json
import os

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .context_catalog import (
    ContextSource,
    McpServer,
    create_mcp_server,
    create_source,
    get_source,
    list_mcp_servers,
    list_sources,
    record_source_use,
    set_mcp_server_secret,
    set_mcp_server_status,
    set_source_secret,
    set_source_status,
    source_secret_ciphertext,
    update_mcp_server,
    update_source,
)
from .context_proxy import (
    build_retrieve_request,
    normalize_retrieve_response,
    validate_query,
    validate_top_k,
)
from .credentials import CredentialCipher
from .database import Database
from .embeddings import (
    EmbeddingUnavailable,
    active_embedding_model,
    embed_texts,
    semantic_query,
)
from .http_common import authenticated_user, bearer_token
from .knowledge_base import (
    DEFAULT_PREVIEW_CHARS,
    MAX_BATCH_BYTES,
    MAX_BATCH_FILES,
    MAX_IMPORT_BYTES,
    MAX_PREVIEW_CHARS,
    MAX_TITLE_CHARS,
    add_document,
    delete_document,
    document_counts,
    extract_text,
    list_documents,
    preview_document,
    reindex_document,
    reindex_source,
    retrieve_builtin,
    serialize_document,
)
from .resource_grants import can_access, can_manage
from .model_catalog import user_role_ids
from .model_gateway import SyncTransport, urllib_transport
from .rbac import has_permission
from .service_accounts import GATEWAY_READ_SCOPES
from .tokens import verify_gateway_token


class SourceCreate(BaseModel):
    name: str
    kind: str
    endpoint_url: str = ""
    secret: str | None = None
    options: dict | None = None
    visible_roles: list[str] = []


class SourceUpdate(BaseModel):
    name: str | None = None
    kind: str | None = None
    endpoint_url: str | None = None
    secret: str | None = None
    options: dict | None = None
    visible_roles: list[str] | None = None


class SourceStatus(BaseModel):
    status: str


class RetrieveRequest(BaseModel):
    query: str
    top_k: int = 5


class DocumentInput(BaseModel):
    title: str
    text: str


class DocumentImport(BaseModel):
    filename: str
    content_base64: str
    title: str = ""


class BatchImportFile(BaseModel):
    filename: str
    content_base64: str
    title: str = ""


class DocumentBatchImport(BaseModel):
    files: list[BatchImportFile]


class McpServerCreate(BaseModel):
    name: str
    transport: str
    endpoint: str
    description: str = ""
    visible_roles: list[str] = []
    secret: str | None = None
    proxy_mode: str = "off"
    read_only_tools: list[str] = []


class McpServerUpdate(BaseModel):
    name: str | None = None
    transport: str | None = None
    endpoint: str | None = None
    description: str | None = None
    visible_roles: list[str] | None = None
    secret: str | None = None
    proxy_mode: str | None = None
    read_only_tools: list[str] | None = None


class McpServerStatus(BaseModel):
    status: str


def _cipher(settings: ControlPlaneConfig) -> CredentialCipher:
    try:
        return CredentialCipher.from_config(settings.credential_encryption_key)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _serialize_source(source: ContextSource, document_count: int = 0) -> dict:
    return {
        "id": source.id,
        "name": source.name,
        "kind": source.kind,
        "endpoint_url": source.endpoint_url,
        "document_count": document_count,
        "has_secret": source.has_secret,
        "key_hint": source.key_hint,
        "options": json.loads(source.options or "{}"),
        "visible_roles": list(source.visible_roles),
        "status": source.status,
        "use_count": source.use_count,
        "last_used_at": source.last_used_at,
        "created_at": source.created_at,
    }


def _serialize_mcp(server: McpServer) -> dict:
    return {
        "id": server.id,
        "name": server.name,
        "transport": server.transport,
        "endpoint": server.endpoint,
        "description": server.description,
        "visible_roles": list(server.visible_roles),
        "status": server.status,
        "proxy_mode": server.proxy_mode,
        "has_secret": server.has_secret,
        "key_hint": server.key_hint,
        "read_only_tools": list(server.read_only_tools),
        "use_count": server.use_count,
        "last_used_at": server.last_used_at,
        "created_at": server.created_at,
    }


def register_context_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
    *,
    transport: SyncTransport | None = None,
) -> None:
    proxy_transport = transport or urllib_transport

    def _require_context_admin(conn, user_id: str) -> None:
        if not has_permission(conn, user_id, "context.manage"):
            raise HTTPException(status_code=403, detail="context.manage is required")

    def _require_manage(conn, user_id: str, org_id: str, resource_type: str, resource_id: str) -> None:
        """Module permission or a delegated manage grant on one source/server (V1.1 B8)."""

        if not can_manage(
            conn, org_id=org_id, resource_type=resource_type, resource_id=resource_id, actor_id=user_id
        ):
            raise HTTPException(status_code=403, detail="context.manage is required")

    def _gateway_actor(conn, authorization: str | None, *, read: bool = False) -> tuple:
        require_any = GATEWAY_READ_SCOPES if read else None
        row = verify_gateway_token(conn, bearer_token(authorization), require_any=require_any)
        if row is None:
            raise HTTPException(status_code=401, detail="unknown or expired token")
        if not has_permission(conn, row[1], "agent.use"):
            raise HTTPException(status_code=403, detail="agent.use is required")
        return row

    # -- admin: knowledge sources -----------------------------------------

    @application.get("/context-sources")
    def context_source_inventory(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_context_admin(conn, actor[1])
            counts = document_counts(conn, actor[5])
            return {
                "sources": [
                    _serialize_source(source, counts.get(source.id, 0))
                    for source in list_sources(conn, actor[5])
                ]
            }

    @application.post("/context-sources", status_code=201)
    def context_source_create(
        body: SourceCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_context_admin(conn, actor[1])
            try:
                source_id = create_source(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    kind=body.kind,
                    endpoint_url=body.endpoint_url,
                    options=body.options,
                    visible_roles=body.visible_roles,
                    created_by=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if body.secret:
                set_source_secret(
                    conn,
                    org_id=actor[5],
                    source_id=source_id,
                    cipher=_cipher(settings),
                    secret=body.secret,
                )
            record_event(
                conn,
                action="context_source.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=source_id,
                detail={
                    "name": body.name,
                    "kind": body.kind,
                    "has_secret": bool(body.secret),
                },
            )
            return {"source_id": source_id, "status": "active"}

    @application.post("/context-sources/{source_id}")
    def context_source_update(
        source_id: str,
        body: SourceUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            try:
                updated = update_source(
                    conn,
                    org_id=actor[5],
                    source_id=source_id,
                    name=body.name,
                    kind=body.kind,
                    endpoint_url=body.endpoint_url,
                    options=body.options,
                    visible_roles=body.visible_roles,
                )
                if updated and "secret" in body.model_fields_set:
                    cipher = _cipher(settings) if body.secret else None
                    updated = set_source_secret(
                        conn,
                        org_id=actor[5],
                        source_id=source_id,
                        cipher=cipher,
                        secret=body.secret,
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="context source not found")
            record_event(
                conn,
                action="context_source.update",
                actor_id=actor[1],
                org_id=actor[5],
                target=source_id,
                detail={"fields": sorted(body.model_fields_set)},
            )
            return {"source_id": source_id, "updated": True}

    @application.post("/context-sources/{source_id}/status")
    def context_source_status(
        source_id: str,
        body: SourceStatus,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            try:
                updated = set_source_status(
                    conn, org_id=actor[5], source_id=source_id, status=body.status
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="context source not found")
            record_event(
                conn,
                action="context_source.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=source_id,
                detail={"status": body.status},
            )
            return {"source_id": source_id, "status": body.status}


    # -- admin: builtin knowledge base documents -----------------------------

    def _require_builtin_source(conn, org_id: str, source_id: str) -> ContextSource:
        source = get_source(conn, org_id, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="context source not found")
        if source.kind != "builtin":
            raise HTTPException(
                status_code=400, detail="documents are only supported for builtin sources"
            )
        return source

    @application.get("/context-sources/{source_id}/documents")
    def context_source_documents(
        source_id: str,
        offset: int = Query(default=0, ge=0),
        limit: int | None = Query(default=None, ge=1, le=500),
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            documents = list_documents(conn, actor[5], source_id)
            total = len(documents)
            if limit is not None:
                documents = documents[offset : offset + limit]
            return {
                "source_id": source.id,
                "source_name": source.name,
                "total": total,
                "offset": offset,
                "limit": limit,
                "documents": [serialize_document(document) for document in documents],
            }

    @application.post("/context-sources/{source_id}/documents", status_code=201)
    def context_source_document_add(
        source_id: str,
        body: DocumentInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            embedding_model = active_embedding_model(conn, actor[5])
            embed_many = (
                (lambda texts: embed_texts(
                    conn, settings, org_id=actor[5], model=embedding_model, texts=texts
                ))
                if embedding_model is not None
                else None
            )
            try:
                result = add_document(
                    conn,
                    org_id=actor[5],
                    source_id=source.id,
                    title=body.title,
                    text=body.text,
                    created_by=actor[1],
                    embed_many=embed_many,
                    semantic_model=embedding_model.name if embedding_model is not None else None,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="context_source.document.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=source.id,
                detail={
                    "document_id": result.document_id,
                    "title": body.title.strip(),
                    "chunk_count": result.chunk_count,
                    "replaced": result.replaced,
                    "semantic_chunks": result.semantic_chunks,
                    "semantic_model": result.semantic_model,
                    "semantic_error": result.semantic_error is not None,
                },
            )
            return {
                "document_id": result.document_id,
                "title": body.title.strip(),
                "chunk_count": result.chunk_count,
                "replaced": result.replaced,
                "semantic_chunks": result.semantic_chunks,
                "semantic_dim": result.semantic_dim,
                "semantic_model": result.semantic_model,
                "semantic_error": result.semantic_error,
            }

    @application.post("/context-sources/{source_id}/documents/{document_id}/delete")
    def context_source_document_delete(
        source_id: str,
        document_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            _require_builtin_source(conn, actor[5], source_id)
            if not delete_document(conn, actor[5], source_id, document_id):
                raise HTTPException(status_code=404, detail="document not found")
            record_event(
                conn,
                action="context_source.document.delete",
                actor_id=actor[1],
                org_id=actor[5],
                target=source_id,
                detail={"document_id": document_id},
            )
            return {"source_id": source_id, "document_id": document_id, "deleted": True}

    def _import_document_payload(
        conn,
        *,
        actor: tuple,
        source_id: str,
        embedding_model,
        filename: str,
        content_base64: str,
        title: str = "",
    ) -> dict:
        """Decode one uploaded file and add it to a builtin source (raises HTTPException)."""

        clean_name = os.path.basename(filename.strip())
        if not clean_name or len(clean_name) > 255:
            raise HTTPException(status_code=400, detail="filename must be 1-255 characters")
        encoded = content_base64.strip()
        if encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail="content_base64 is not valid base64"
            ) from exc
        if len(raw) > MAX_IMPORT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"file exceeds the {MAX_IMPORT_BYTES} byte import limit",
            )
        try:
            source_format, text = extract_text(clean_name, raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        resolved_title = title.strip()
        if not resolved_title:
            resolved_title = os.path.splitext(clean_name)[0].strip() or clean_name
        resolved_title = resolved_title[:MAX_TITLE_CHARS]
        embed_many = (
            (
                lambda texts: embed_texts(
                    conn, settings, org_id=actor[5], model=embedding_model, texts=texts
                )
            )
            if embedding_model is not None
            else None
        )
        try:
            result = add_document(
                conn,
                org_id=actor[5],
                source_id=source_id,
                title=resolved_title,
                text=text,
                created_by=actor[1],
                embed_many=embed_many,
                semantic_model=embedding_model.name if embedding_model is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "document_id": result.document_id,
            "title": resolved_title,
            "filename": clean_name,
            "format": source_format,
            "char_count": len(text),
            "chunk_count": result.chunk_count,
            "replaced": result.replaced,
            "semantic_chunks": result.semantic_chunks,
            "semantic_dim": result.semantic_dim,
            "semantic_model": result.semantic_model,
            "semantic_error": result.semantic_error,
        }

    @application.post("/context-sources/{source_id}/documents/import")
    def context_source_document_import(
        source_id: str,
        body: DocumentImport,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            embedding_model = active_embedding_model(conn, actor[5])
            result = _import_document_payload(
                conn,
                actor=actor,
                source_id=source.id,
                embedding_model=embedding_model,
                filename=body.filename,
                content_base64=body.content_base64,
                title=body.title,
            )
            record_event(
                conn,
                action="context_source.document.import",
                actor_id=actor[1],
                org_id=actor[5],
                target=source.id,
                detail={
                    "document_id": result["document_id"],
                    "title": result["title"],
                    "filename": result["filename"],
                    "format": result["format"],
                    "char_count": result["char_count"],
                    "chunk_count": result["chunk_count"],
                    "replaced": result["replaced"],
                    "semantic_chunks": result["semantic_chunks"],
                    "semantic_model": result["semantic_model"],
                    "semantic_error": result["semantic_error"] is not None,
                },
            )
            return result

    @application.post("/context-sources/{source_id}/documents/import-batch")
    def context_source_document_import_batch(
        source_id: str,
        body: DocumentBatchImport,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            if not body.files:
                raise HTTPException(status_code=400, detail="files must contain at least one entry")
            if len(body.files) > MAX_BATCH_FILES:
                raise HTTPException(
                    status_code=400, detail=f"at most {MAX_BATCH_FILES} files per batch"
                )
            estimated = sum(len(item.content_base64.strip()) for item in body.files) * 3 // 4
            if estimated > MAX_BATCH_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"batch exceeds the {MAX_BATCH_BYTES} byte import limit",
                )
            embedding_model = active_embedding_model(conn, actor[5])
            results: list[dict] = []
            for item in body.files:
                try:
                    outcome = _import_document_payload(
                        conn,
                        actor=actor,
                        source_id=source.id,
                        embedding_model=embedding_model,
                        filename=item.filename,
                        content_base64=item.content_base64,
                        title=item.title,
                    )
                    results.append({"ok": True, **outcome})
                except HTTPException as exc:
                    results.append(
                        {
                            "ok": False,
                            "filename": os.path.basename(item.filename.strip()),
                            "error": str(exc.detail),
                        }
                    )
            succeeded = sum(1 for item in results if item["ok"])
            record_event(
                conn,
                action="context_source.document.import_batch",
                actor_id=actor[1],
                org_id=actor[5],
                target=source.id,
                detail={
                    "total": len(results),
                    "succeeded": succeeded,
                    "failed": len(results) - succeeded,
                    "filenames": [item["filename"] for item in results],
                },
            )
            return {
                "source_id": source.id,
                "total": len(results),
                "succeeded": succeeded,
                "failed": len(results) - succeeded,
                "results": results,
            }

    @application.get("/context-sources/{source_id}/documents/{document_id}/preview")
    def context_source_document_preview(
        source_id: str,
        document_id: str,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=DEFAULT_PREVIEW_CHARS, ge=1, le=MAX_PREVIEW_CHARS),
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            preview = preview_document(
                conn,
                org_id=actor[5],
                source_id=source.id,
                document_id=document_id,
                offset=offset,
                limit=limit,
            )
            if preview is None:
                raise HTTPException(status_code=404, detail="document not found")
            return {"source_id": source.id, **preview}

    @application.post("/context-sources/{source_id}/documents/{document_id}/reindex")
    def context_source_document_reindex(
        source_id: str,
        document_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            embedding_model = active_embedding_model(conn, actor[5])
            if embedding_model is None:
                raise HTTPException(
                    status_code=400,
                    detail="no active embedding model is configured (register a model with kind=embedding)",
                )
            try:
                result = reindex_document(
                    conn,
                    org_id=actor[5],
                    source_id=source.id,
                    document_id=document_id,
                    embed_many=lambda texts: embed_texts(
                        conn, settings, org_id=actor[5], model=embedding_model, texts=texts
                    ),
                    semantic_model=embedding_model.name,
                )
            except EmbeddingUnavailable as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            if result is None:
                raise HTTPException(status_code=404, detail="document not found")
            record_event(
                conn,
                action="context_source.document.reindex",
                actor_id=actor[1],
                org_id=actor[5],
                target=source.id,
                detail={
                    "document_id": document_id,
                    "chunks": result["chunks"],
                    "semantic_chunks": result["semantic_chunks"],
                    "semantic_dim": result["semantic_dim"],
                    "semantic_model": result["semantic_model"],
                },
            )
            return {"source_id": source.id, "document_id": document_id, **result}

    @application.post("/context-sources/{source_id}/reindex")
    def context_source_reindex(
        source_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "context_source", source_id)
            source = _require_builtin_source(conn, actor[5], source_id)
            embedding_model = active_embedding_model(conn, actor[5])
            if embedding_model is None:
                raise HTTPException(
                    status_code=400,
                    detail="no active embedding model is configured (register a model with kind=embedding)",
                )
            try:
                result = reindex_source(
                    conn,
                    org_id=actor[5],
                    source_id=source.id,
                    embed_many=lambda texts: embed_texts(
                        conn, settings, org_id=actor[5], model=embedding_model, texts=texts
                    ),
                    semantic_model=embedding_model.name,
                )
            except EmbeddingUnavailable as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            record_event(
                conn,
                action="context_source.reindex",
                actor_id=actor[1],
                org_id=actor[5],
                target=source.id,
                detail={
                    "chunks": result["chunks"],
                    "semantic_chunks": result["semantic_chunks"],
                    "semantic_dim": result["semantic_dim"],
                    "semantic_model": result["semantic_model"],
                },
            )
            return {"source_id": source.id, **result}

    # -- admin: MCP tool directory ----------------------------------------

    @application.get("/mcp-servers")
    def mcp_server_inventory(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_context_admin(conn, actor[1])
            return {
                "servers": [_serialize_mcp(server) for server in list_mcp_servers(conn, actor[5])]
            }

    @application.post("/mcp-servers", status_code=201)
    def mcp_server_create(
        body: McpServerCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_context_admin(conn, actor[1])
            try:
                server_id = create_mcp_server(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    transport=body.transport,
                    endpoint=body.endpoint,
                    description=body.description,
                    visible_roles=body.visible_roles,
                    proxy_mode=body.proxy_mode,
                    read_only_tools=body.read_only_tools,
                    created_by=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if body.secret:
                set_mcp_server_secret(
                    conn,
                    org_id=actor[5],
                    server_id=server_id,
                    cipher=_cipher(settings),
                    secret=body.secret,
                )
            record_event(
                conn,
                action="mcp_server.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=server_id,
                detail={
                    "name": body.name,
                    "transport": body.transport,
                    "proxy_mode": body.proxy_mode,
                    "has_secret": bool(body.secret),
                },
            )
            return {"server_id": server_id, "status": "active"}

    @application.post("/mcp-servers/{server_id}")
    def mcp_server_update(
        server_id: str,
        body: McpServerUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "mcp_server", server_id)
            try:
                updated = update_mcp_server(
                    conn,
                    org_id=actor[5],
                    server_id=server_id,
                    name=body.name,
                    transport=body.transport,
                    endpoint=body.endpoint,
                    description=body.description,
                    visible_roles=body.visible_roles,
                    proxy_mode=body.proxy_mode,
                    read_only_tools=body.read_only_tools,
                )
                if updated and "secret" in body.model_fields_set:
                    cipher = _cipher(settings) if body.secret else None
                    updated = set_mcp_server_secret(
                        conn,
                        org_id=actor[5],
                        server_id=server_id,
                        cipher=cipher,
                        secret=body.secret,
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="MCP server not found")
            record_event(
                conn,
                action="mcp_server.update",
                actor_id=actor[1],
                org_id=actor[5],
                target=server_id,
                detail={"fields": sorted(body.model_fields_set)},
            )
            return {"server_id": server_id, "updated": True}

    @application.post("/mcp-servers/{server_id}/status")
    def mcp_server_status(
        server_id: str,
        body: McpServerStatus,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], "mcp_server", server_id)
            try:
                updated = set_mcp_server_status(
                    conn, org_id=actor[5], server_id=server_id, status=body.status
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="MCP server not found")
            record_event(
                conn,
                action="mcp_server.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=server_id,
                detail={"status": body.status},
            )
            return {"server_id": server_id, "status": body.status}

    # -- gateway: visible context and tools --------------------------------

    @application.get("/context/sources")
    def my_context_sources(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            row = _gateway_actor(conn, authorization, read=True)
            role_ids = user_role_ids(conn, row[1])
            sources = [
                source
                for source in list_sources(conn, row[5])
                if source.status == "active"
                and can_access(
                    conn,
                    org_id=row[5],
                    resource_type="context_source",
                    resource_id=source.id,
                    user_id=row[1],
                    role_ids=role_ids,
                    visible_roles=source.visible_roles,
                )
            ]
            return {
                "sources": [
                    {"id": source.id, "name": source.name, "kind": source.kind}
                    for source in sources
                ]
            }

    @application.post("/context/sources/{source_id}/retrieve")
    def retrieve_context(
        source_id: str,
        body: RetrieveRequest,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            row = _gateway_actor(conn, authorization, read=True)
            try:
                query = validate_query(body.query)
                top_k = validate_top_k(body.top_k)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            role_ids = user_role_ids(conn, row[1])
            source = get_source(conn, row[5], source_id)
            if (
                source is None
                or source.status != "active"
                or not can_access(
                    conn,
                    org_id=row[5],
                    resource_type="context_source",
                    resource_id=source.id,
                    user_id=row[1],
                    role_ids=role_ids,
                    visible_roles=source.visible_roles,
                )
            ):
                raise HTTPException(status_code=404, detail="context source not found")
            if source.kind == "builtin":
                semantic = semantic_query(conn, settings, org_id=row[5], query=query)
                hits, upstream = retrieve_builtin(
                    conn,
                    org_id=row[5],
                    source_id=source.id,
                    query=query,
                    top_k=top_k,
                    semantic_query=semantic.vector,
                    semantic_model=semantic.model,
                    semantic_error=semantic.error,
                )
            else:
                secret: str | None = None
                if source.has_secret:
                    ciphertext = source_secret_ciphertext(conn, row[5], source_id)
                    if not ciphertext:
                        raise HTTPException(status_code=503, detail="context source credential is missing")
                    try:
                        secret = _cipher(settings).decrypt(ciphertext)
                    except ValueError as exc:
                        raise HTTPException(status_code=503, detail=str(exc)) from exc
                url, payload, headers = build_retrieve_request(
                    source.kind, source.endpoint_url, source.options, secret, query, top_k
                )
                try:
                    upstream = proxy_transport(url, payload, headers)
                except (OSError, ValueError) as exc:
                    raise HTTPException(status_code=502, detail="context source endpoint failed") from exc
                hits = normalize_retrieve_response(source.kind, upstream)
            record_source_use(conn, source.id)
            record_event(
                conn,
                action="context.retrieve",
                actor_id=row[1],
                org_id=row[5],
                target=source.id,
                detail={
                    "source": source.name,
                    "top_k": top_k,
                    "query_chars": len(query),
                    "hits": len(hits),
                },
            )
            return {
                "source_id": source.id,
                "source_name": source.name,
                "kind": source.kind,
                "count": len(hits),
                "hits": hits,
                "raw": upstream,
            }

    @application.get("/context/tools")
    def my_context_tools(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            row = _gateway_actor(conn, authorization, read=True)
            role_ids = user_role_ids(conn, row[1])
            servers = [
                server
                for server in list_mcp_servers(conn, row[5])
                if server.status == "active"
                and can_access(
                    conn,
                    org_id=row[5],
                    resource_type="mcp_server",
                    resource_id=server.id,
                    user_id=row[1],
                    role_ids=role_ids,
                    visible_roles=server.visible_roles,
                )
            ]
            return {
                "tools": [
                    {
                        "id": server.id,
                        "name": server.name,
                        "transport": server.transport,
                        "endpoint": server.endpoint,
                        "description": server.description,
                        "proxy_mode": server.proxy_mode,
                    }
                    for server in servers
                ]
            }


__all__ = ["register_context_routes"]
