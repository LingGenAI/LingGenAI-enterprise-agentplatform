"""Curated external OpenAPI 3.1 document for the gateway surface (V1.1 B7).

The control plane's built-in ``/openapi.json`` lists every admin route; external
integrators should see only the stable, token-authenticated API. This module
serves a hand-curated OpenAPI 3.1 document at ``GET /public-api/openapi.json``
(public documentation, no auth) covering the gateway surface: the model gateway,
context service, presets, skills, client heartbeat and the platform MCP endpoint.

``servers[0].url`` is ``/api`` because the console edge proxies ``/api/*`` to the
control plane (paths below omit the prefix). The console renders this document
on its「对外 API」page.
"""

from __future__ import annotations

from fastapi import FastAPI

from .config import VERSION

_BEARER_DESCRIPTION = (
    "网关令牌：控制台会话令牌、个人访问令牌（eap_pat_…，见 POST /pats）"
    "或服务账号令牌（eap_svc_…，由管理员在「服务账号」签发）。"
    "调用方需具备 agent.use 权限。"
)


def _error_response(description: str) -> dict:
    return {
        "description": description,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/Error"},
            }
        },
    }


def build_public_openapi(version: str = VERSION) -> dict:
    """The external API contract (OpenAPI 3.1)."""

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "LingGenAI Enterprise Server — External API",
            "version": version,
            "description": (
                "企业服务器对外集成 API（模型网关 / 上下文服务 / 预设 / 技能包 / 设备心跳 / MCP 端点）。"
                "管理面（用户、角色、模型目录等）不在本文档内，需控制台会话。"
            ),
        },
        "servers": [{"url": "/api", "description": "控制面（与控制台同源，经 /api 代理）"}],
        "tags": [
            {"name": "模型网关", "description": "OpenAI 兼容的模型目录与对话补全"},
            {"name": "上下文服务", "description": "知识源检索代理与 MCP 工具目录 / 只读代理"},
            {"name": "预设与技能", "description": "调用方的生效预设与技能包"},
            {"name": "设备", "description": "桌面客户端设备面（设备令牌）"},
            {"name": "MCP 端点", "description": "平台对外暴露的 MCP Server（JSON-RPC 2.0 over HTTP）"},
        ],
        "security": [{"bearerAuth": []}],
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": _BEARER_DESCRIPTION,
                },
                "deviceToken": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "设备配对后获得的设备令牌（仅设备面使用）",
                },
            },
            "schemas": {
                "Error": {
                    "type": "object",
                    "required": ["detail"],
                    "properties": {"detail": {"type": "string"}},
                },
                "ChatMessage": {
                    "type": "object",
                    "required": ["role", "content"],
                    "properties": {
                        "role": {"type": "string", "enum": ["system", "user", "assistant", "tool"]},
                        "content": {"type": "string"},
                    },
                },
                "ChatCompletionRequest": {
                    "type": "object",
                    "required": ["model", "messages"],
                    "properties": {
                        "model": {"type": "string", "description": "GET /v1/models 返回的模型 id"},
                        "messages": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/ChatMessage"},
                        },
                        "stream": {"type": "boolean", "default": False, "description": "true 时以 text/event-stream 返回 SSE"},
                        "temperature": {"type": "number"},
                        "max_tokens": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                "RetrieveRequest": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "maxLength": 4000},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                    },
                },
                "Hit": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "score": {"type": ["number", "null"]},
                        "source": {"type": ["string", "null"]},
                    },
                },
                "McpCallRequest": {
                    "type": "object",
                    "required": ["tool"],
                    "properties": {
                        "tool": {"type": "string", "maxLength": 128},
                        "arguments": {"type": "object", "description": "工具参数对象，序列化后 ≤ 64 KiB"},
                    },
                },
                "HeartbeatRequest": {
                    "type": "object",
                    "required": ["version"],
                    "properties": {"version": {"type": "string", "description": "客户端版本，例 0.3.1"}},
                },
                "JsonRpcRequest": {
                    "type": "object",
                    "required": ["jsonrpc", "method"],
                    "properties": {
                        "jsonrpc": {"type": "string", "const": "2.0"},
                        "id": {"type": ["string", "integer", "null"], "description": "省略 id 为通知（返回 202）"},
                        "method": {"type": "string", "enum": ["initialize", "notifications/initialized", "ping", "tools/list", "tools/call"]},
                        "params": {"type": "object"},
                    },
                },
            },
        },
        "paths": {
            "/v1/models": {
                "get": {
                    "tags": ["模型网关"],
                    "summary": "列出可用模型",
                    "description": "按调用方角色可见性与模型状态过滤后的模型目录（OpenAI list 形状）。会话 / PAT / 服务令牌均可。",
                    "responses": {
                        "200": {"description": "模型列表", "content": {"application/json": {"schema": {"type": "object"}}}},
                        "401": _error_response("令牌缺失或失效"),
                        "403": _error_response("缺少 agent.use 权限"),
                    },
                }
            },
            "/v1/chat/completions": {
                "post": {
                    "tags": ["模型网关"],
                    "summary": "对话补全（OpenAI 兼容）",
                    "description": "经控制面企业模型网关路由到上游模型，执行配额、并发与凭证池管理并记账；stream=true 时以 SSE 流式返回。",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ChatCompletionRequest"}
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "补全结果（JSON；stream=true 时为 text/event-stream）",
                            "content": {
                                "application/json": {"schema": {"type": "object"}},
                                "text/event-stream": {"schema": {"type": "string"}},
                            },
                        },
                        "401": _error_response("令牌缺失或失效"),
                        "403": _error_response("缺少 agent.use 权限或模型不可见"),
                        "429": _error_response("配额或并发超限"),
                    },
                }
            },
            "/context/sources": {
                "get": {
                    "tags": ["上下文服务"],
                    "summary": "列出可见知识源",
                    "description": "仅返回启用且对调用方角色可见的知识源。",
                    "responses": {"200": {"description": "知识源列表", "content": {"application/json": {"schema": {"type": "object"}}}}},
                }
            },
            "/context/sources/{source_id}/retrieve": {
                "post": {
                    "tags": ["上下文服务"],
                    "summary": "检索知识源（控制面代理）",
                    "description": "按知识源类型改写上游载荷并注入上游密钥，响应归一化为 hits[{text,score,source}] 并附 raw。审计不记查询原文。",
                    "parameters": [
                        {"name": "source_id", "in": "path", "required": True, "schema": {"type": "string"}}
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/RetrieveRequest"}}
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "检索结果",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "source_id": {"type": "string"},
                                            "source_name": {"type": "string"},
                                            "kind": {"type": "string"},
                                            "count": {"type": "integer"},
                                            "hits": {"type": "array", "items": {"$ref": "#/components/schemas/Hit"}},
                                            "raw": {"description": "上游原始响应"},
                                        },
                                    }
                                }
                            },
                        },
                        "404": _error_response("知识源不存在、已停用或不可见"),
                        "502": _error_response("上游检索失败"),
                    },
                }
            },
            "/context/tools": {
                "get": {
                    "tags": ["上下文服务"],
                    "summary": "列出可见 MCP 工具服务器",
                    "description": "每项含 id / name / transport / endpoint / description / proxy_mode。",
                    "responses": {"200": {"description": "MCP 服务器列表", "content": {"application/json": {"schema": {"type": "object"}}}}},
                }
            },
            "/context/mcp/{server_id}/tools": {
                "get": {
                    "tags": ["上下文服务"],
                    "summary": "列出 MCP 只读工具",
                    "description": "只返回上游标注 readOnlyHint=true 或列在白名单的工具；readOnlyHint=false 的一律不转发。",
                    "parameters": [
                        {"name": "server_id", "in": "path", "required": True, "schema": {"type": "string"}}
                    ],
                    "responses": {
                        "200": {"description": "只读工具列表", "content": {"application/json": {"schema": {"type": "object"}}}},
                        "404": _error_response("MCP 服务器不存在或不可见"),
                        "409": _error_response("服务器未开启只读转发或传输不是 http"),
                        "502": _error_response("上游 MCP 服务器错误"),
                    },
                }
            },
            "/context/mcp/{server_id}/call": {
                "post": {
                    "tags": ["上下文服务"],
                    "summary": "调用 MCP 只读工具",
                    "description": "每次调用先重拉 tools/list 校验只读属性（未知 404、非只读 403），再转发 tools/call。",
                    "parameters": [
                        {"name": "server_id", "in": "path", "required": True, "schema": {"type": "string"}}
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/McpCallRequest"}}
                        },
                    },
                    "responses": {
                        "200": {"description": "工具结果 {tool,is_error,result}", "content": {"application/json": {"schema": {"type": "object"}}}},
                        "403": _error_response("工具不是只读或被拒绝"),
                        "404": _error_response("工具或服务器不存在"),
                        "502": _error_response("上游 MCP 服务器错误"),
                    },
                }
            },
            "/me/preset": {
                "get": {
                    "tags": ["预设与技能"],
                    "summary": "读取生效的 Agent 预设",
                    "description": "本人绑定优先，其次沿团队链向上；无生效预设时返回 {preset:null, resolved_from:null}。",
                    "responses": {"200": {"description": "预设", "content": {"application/json": {"schema": {"type": "object"}}}}},
                }
            },
            "/me/skills": {
                "get": {
                    "tags": ["预设与技能"],
                    "summary": "列出生效技能包",
                    "description": "生效预设引用的技能包 + 直绑技能包，含 version/sha256/size_bytes，供桌面端同步。",
                    "responses": {"200": {"description": "技能包列表", "content": {"application/json": {"schema": {"type": "object"}}}}},
                }
            },
            "/me/bootstrap": {
                "get": {
                    "tags": ["预设与技能"],
                    "summary": "客户端同步包（单次拉齐）",
                    "description": (
                        "会话、PAT 或服务令牌（需 agent.use）一次拉齐：subject（身份与角色）、生效预设与 "
                        "resolved_context_sources/resolved_mcp_servers、生效技能包、可见对话模型目录、客户端版本策略"
                        "（min_supported_version 及当前 stable/canary 发布）。"
                    ),
                    "responses": {
                        "200": {"description": "同步包", "content": {"application/json": {"schema": {"type": "object"}}}},
                        "401": _error_response("令牌缺失或失效"),
                        "403": _error_response("缺少 agent.use 权限"),
                    },
                }
            },
            "/devices/heartbeat": {
                "post": {
                    "tags": ["设备"],
                    "summary": "设备心跳（上报客户端版本）",
                    "description": "上报客户端版本并返回目标版本、灰度通道、是否低于最低支持版本等评估结果。",
                    "security": [{"deviceToken": []}],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/HeartbeatRequest"}}
                        },
                    },
                    "responses": {
                        "200": {"description": "版本评估结果", "content": {"application/json": {"schema": {"type": "object"}}}},
                        "401": _error_response("设备令牌缺失或失效"),
                    },
                }
            },
            "/mcp": {
                "post": {
                    "tags": ["MCP 端点"],
                    "summary": "平台 MCP Server（JSON-RPC 2.0 over HTTP）",
                    "description": (
                        "对外暴露平台能力给 MCP 客户端（Claude Desktop / IDE / Agent 框架）。"
                        "无状态：不发会话 ID、不提供 GET SSE 流。支持 initialize、notifications/initialized、ping、"
                        "tools/list、tools/call；内置工具 list_models、list_context_sources、retrieve_context、"
                        "get_my_preset、list_my_skills。"
                    ),
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/JsonRpcRequest"}}
                        },
                    },
                    "responses": {
                        "200": {"description": "JSON-RPC 响应（result 或 error）；通知请求返回 202", "content": {"application/json": {"schema": {"type": "object"}}}},
                        "401": _error_response("令牌缺失或失效"),
                        "403": _error_response("缺少 agent.use 权限"),
                    },
                }
            },
        },
    }


def register_public_api_routes(application: FastAPI) -> None:
    @application.get("/public-api/openapi.json")
    def public_api_openapi() -> dict:
        """The curated external API document (public; documentation only)."""

        return build_public_openapi(VERSION)


__all__ = ["build_public_openapi", "register_public_api_routes"]
