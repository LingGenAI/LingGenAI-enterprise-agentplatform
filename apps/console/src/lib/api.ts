/** LingGenAI 管理台控制面客户端：统一鉴权、错误与端点类型。 */

const TOKEN_KEY = "eap-console-token";
const URL_KEY = "eap-control-plane-url";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function baseUrl(): string {
  const injected = (import.meta.env?.VITE_CONTROL_PLANE_URL ?? "") as string;
  if (injected) return injected.replace(/\/$/, "");
  try {
    const stored = localStorage.getItem(URL_KEY);
    if (stored) return stored.replace(/\/$/, "");
  } catch {
    /* localStorage 不可用时回落到同源 /api */
  }
  // 管理台由 Caddy 同源托管并把 /api/* 反向代理到控制面。
  return "/api";
}

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* localStorage 不可用时仅保内存会话由页面自行处理 */
  }
}

export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

type FetchLike = typeof fetch;

export async function api<T>(
  method: string,
  path: string,
  body?: unknown,
  fetchImpl?: FetchLike,
): Promise<T> {
  const doFetch = fetchImpl ?? fetch;
  const token = getToken();
  let response: Response;
  try {
    response = await doFetch(`${baseUrl()}${path}`, {
      method,
      headers: {
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    });
  } catch {
    throw new ApiError(0, "控制面服务不可达，请检查网络或联系管理员");
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      (typeof detail?.detail === "string" && detail.detail) || `请求失败（${response.status}）`,
    );
  }
  return (await response.json()) as T;
}

/** 上传原始字节体（技能包 ZIP），返回 JSON 响应。 */
export async function apiUpload<T>(path: string, body: Blob, contentType: string): Promise<T> {
  const token = getToken();
  let response: Response;
  try {
    response = await fetch(`${baseUrl()}${path}`, {
      method: "POST",
      headers: {
        "Content-Type": contentType,
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body,
    });
  } catch {
    throw new ApiError(0, "控制面服务不可达，请检查网络或联系管理员");
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      (typeof detail?.detail === "string" && detail.detail) || `请求失败（${response.status}）`,
    );
  }
  return (await response.json()) as T;
}

/** 下载二进制响应（技能包 ZIP）。 */
export async function apiDownload(path: string): Promise<Blob> {
  const token = getToken();
  let response: Response;
  try {
    response = await fetch(`${baseUrl()}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    throw new ApiError(0, "控制面服务不可达，请检查网络或联系管理员");
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      (typeof detail?.detail === "string" && detail.detail) || `请求失败（${response.status}）`,
    );
  }
  return await response.blob();
}

export interface SessionInfo {
  user_id: string;
  username: string;
  org_id: string;
  idp: string;
  roles: string[];
  must_change_password: boolean;
}

export interface AuthMethods {
  local_login_enabled: boolean;
  ldap: boolean;
  oidc: boolean;
  ldap_default_org: string;
}

export const fetchAuthMethods = () => api<AuthMethods>("GET", "/auth/methods");
export const loginLocal = (org: string, username: string, password: string, otp = "") =>
  api<{ token: string }>("POST", "/auth/local/login", { org, username, password, otp });
export const loginLdap = (org: string, username: string, password: string, otp = "") =>
  api<{ token: string }>("POST", "/auth/ldap/login", { org, username, password, otp });

export interface TotpStatus {
  enabled: boolean;
  pending: boolean;
}

export interface TotpEnrollment {
  secret: string;
  otpauth_uri: string;
  issuer: string;
  account: string;
}

export const getTotpStatus = () => api<TotpStatus>("GET", "/me/totp");
export const enrollTotp = () => api<TotpEnrollment>("POST", "/me/totp/enroll");
export const verifyTotp = (code: string) =>
  api<{ enabled: boolean }>("POST", "/me/totp/verify", { code });
export const disableTotp = (code: string) =>
  api<{ enabled: boolean }>("POST", "/me/totp/disable", { code });

export interface ClientRelease {
  id: string;
  version: string;
  status: string;
  canary_percent: number;
  notes: string;
  download_url: string;
  sha256: string;
  created_at: string;
  updated_at: string;
}

export interface ClientVersionPoint {
  version: string;
  count: number;
  below_min: boolean;
}

export interface ClientVersionSummary {
  devices_total: number;
  devices_below_min: number;
  by_version: ClientVersionPoint[];
  unknown_version?: number;
}

export interface ClientVersionGovernance {
  releases: ClientRelease[];
  policy: { min_supported_version: string };
  summary: ClientVersionSummary;
}

export const getClientVersions = () =>
  api<ClientVersionGovernance>("GET", "/client-releases");
export const createClientRelease = (input: {
  version: string;
  notes?: string;
  download_url?: string;
  sha256?: string;
}) => api<{ release: ClientRelease }>("POST", "/client-releases", input);
export const updateClientRelease = (
  id: string,
  input: { notes?: string; download_url?: string; sha256?: string },
) => api<{ release: ClientRelease }>("POST", `/client-releases/${id}`, input);
export const setClientReleaseStatus = (
  id: string,
  input: { status: string; canary_percent?: number },
) =>
  api<{ release: ClientRelease; demoted: string[] }>(
    "POST",
    `/client-releases/${id}/status`,
    input,
  );
export const setClientVersionPolicy = (minSupportedVersion: string) =>
  api<{ min_supported_version: string }>("POST", "/client-version-policy", {
    min_supported_version: minSupportedVersion,
  });
export const fetchMe = () => api<SessionInfo>("GET", "/auth/me");
export const logout = () => api<{ revoked: boolean }>("POST", "/auth/logout", {});
export const changePassword = (current: string, next: string) =>
  api<{ changed: boolean }>("POST", "/auth/password", {
    current_password: current,
    new_password: next,
  });

export interface Device {
  id: string;
  name: string;
  platform: string;
  status: string;
  paired_at: string;
  last_seen_at: string | null;
}

export const listDevices = () => api<{ devices: Device[] }>("GET", "/devices");
export const revokeDevice = (id: string) => api("POST", `/devices/${encodeURIComponent(id)}/revoke`, {});

export const listOrgs = () => api<{ organizations: Org[] }>("GET", "/orgs");
export const createOrg = (name: string) => api("POST", "/orgs", { name });
export const setOrgStatus = (id: string, status: string) =>
  api("POST", `/orgs/${id}/status`, { status });

export const listUsers = () => api<{ users: ConsoleUser[] }>("GET", "/users");
export const createUser = (input: { username: string; password?: string; team_id?: string }) =>
  api("POST", "/users", input);
export const setUserStatus = (id: string, status: string) =>
  api("POST", `/users/${id}/status`, { status });
export const resetUserPassword = (id: string, newPassword: string) =>
  api("POST", `/users/${id}/password-reset`, { new_password: newPassword });
export const assignRole = (userId: string, role: string, action: "assign" | "revoke") =>
  api("POST", `/users/${userId}/roles`, { role, action });

export const listRoles = () => api<{ roles: Role[] }>("GET", "/roles");
export const createRole = (name: string, permissions: string[]) =>
  api("POST", "/roles", { name, permissions });

export const listPolicies = () => api<{ policies: QuotaPolicy[] }>("GET", "/quota/policies");
export const savePolicy = (policy: QuotaPolicy) => api("POST", "/quota/policies", policy);

export const usageReport = (scope: string, start: string, end: string) =>
  api<UsageReport>("GET", `/usage/report?scope=${scope}&start=${start}&end=${end}`);

export const searchAudit = (params: Record<string, string>) =>
  api<{ events: AuditEvent[]; count: number }>(
    "GET",
    `/audit/search?${new URLSearchParams(params)}`,
  );
export const auditIntegrity = () =>
  api<{ ok: boolean; checked: number; broken_event_id: string | null }>("GET", "/audit/integrity");

/** 导出审计 NDJSON（V1.2 C5）：按哈希链顺序逐行下载，含 prev_hash / hash。 */
export async function exportAuditEvents(params: Record<string, string>): Promise<number> {
  const query = new URLSearchParams(params).toString();
  const token = getToken();
  const headers: Record<string, string> = token
    ? { Authorization: `Bearer ${token}` }
    : {};
  let response: Response;
  try {
    response = await fetch(`${baseUrl()}/audit/export${query ? `?${query}` : ""}`, { headers });
  } catch {
    throw new ApiError(0, "控制面服务不可达，请检查网络或联系管理员");
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      (typeof detail?.detail === "string" && detail.detail) || `请求失败（${response.status}）`,
    );
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "audit-events.ndjson";
  anchor.click();
  URL.revokeObjectURL(url);
  return Number(response.headers.get("X-Audit-Export-Count") ?? "0");
}

export const listApprovals = (box: "mine" | "inbox") =>
  api<{ requests: ApprovalItem[] }>("GET", `/approvals?box=${box}`);
export const decideApproval = (id: string, approved: boolean) =>
  api("POST", `/approvals/${id}/decision`, { approved });
export const executeApproval = (id: string) => api("POST", `/approvals/${id}/execute`, {});
export const cancelApproval = (id: string) => api("POST", `/approvals/${id}/cancel`, {});
export const defineFlow = (input: {
  name: string;
  trigger: string;
  approver_role: string;
  timeout_seconds?: number;
}) => api("POST", "/approvals/flows", input);

export const listCredentials = () => api<{ credentials: CredentialItem[] }>("GET", "/credentials");
export const createCredential = (input: { provider: string; label: string; secret: string }) =>
  api("POST", "/credentials", input);
export const setCredentialStatus = (id: string, status: string) =>
  api("POST", `/credentials/${id}/status`, { status });

export interface AgentItem {
  id: string;
  org_id: string;
  name: string;
  description: string;
  owner_id: string;
  owner_username: string | null;
  sponsor_id: string | null;
  sponsor_username: string | null;
  team_id: string | null;
  team_name: string | null;
  cost_center: string;
  risk_tier: string;
  version: string;
  lifecycle_state: string;
  blueprint: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  /** W12 heartbeat channel: runtime liveness + reported capabilities. */
  last_seen_at?: string | null;
  runtime_capabilities?: Record<string, unknown> | null;
}

export interface AgentLifecycleEvent {
  id: number;
  agent_id: string;
  from_state: string | null;
  to_state: string;
  actor_id: string;
  reason: string;
  created_at: string;
}

export interface AgentCreateBody {
  name: string;
  description?: string;
  cost_center?: string;
  risk_tier?: string;
  version?: string;
  sponsor_id?: string | null;
  team_id?: string | null;
  blueprint?: Record<string, unknown>;
}

export const listAgents = () => api<{ agents: AgentItem[] }>("GET", "/agents");
export const createAgent = (body: AgentCreateBody) => api<AgentItem>("POST", "/agents", body);
export const transitionAgent = (id: string, toState: string, reason = "") =>
  api<AgentItem>("POST", `/agents/${encodeURIComponent(id)}/transition`, {
    to_state: toState,
    reason,
  });
export const agentEvents = (id: string) =>
  api<{ events: AgentLifecycleEvent[] }>("GET", `/agents/${encodeURIComponent(id)}/events`);

export interface ContextCandidateItem {
  id: string;
  org_id: string;
  author_id: string;
  title: string;
  content: string;
  kind: string;
  scope: string;
  status: string;
  reviewer_id: string | null;
  created_at: string;
  decided_at: string | null;
}

export const listCandidates = (box: "mine" | "inbox", status?: string) => {
  const params = new URLSearchParams({ box });
  if (status) params.set("status", status);
  return api<{ candidates: ContextCandidateItem[] }>("GET", `/context/candidates?${params}`);
};
export const decideCandidate = (id: string, approved: boolean) =>
  api<ContextCandidateItem>("POST", `/context/candidates/${encodeURIComponent(id)}/decision`, {
    approved,
  });

export interface PolicyRuleItem {
  id: string;
  org_id: string;
  name: string;
  description: string;
  action: string;
  resource: string;
  effect: "allow" | "ask" | "block";
  enabled: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
  agent_id?: string | null;
}

export const listRules = () => api<{ rules: PolicyRuleItem[] }>("GET", "/policy/rules");
export const createRule = (input: {
  name: string;
  action: string;
  effect: string;
  resource?: string;
  description?: string;
  agent_id?: string;
}) => api<PolicyRuleItem>("POST", "/policy/rules", input);
export const toggleRule = (id: string, enabled: boolean) =>
  api<PolicyRuleItem>("PATCH", `/policy/rules/${encodeURIComponent(id)}`, { enabled });
export const deleteRule = (id: string) =>
  api<{ deleted: boolean }>("DELETE", `/policy/rules/${encodeURIComponent(id)}`);

export interface ManagedSettings {
  agent_token_max_ttl: number;
  delegation_max_ttl: number;
  locked_tools?: string[];
  max_runtime_mode?: string;
  configured: boolean;
  defaults?: { agent_token_max_ttl: number; delegation_max_ttl: number };
}

export const fetchManagedSettings = () =>
  api<ManagedSettings>("GET", "/managed-settings");
export const putManagedSettings = (input: {
  agent_token_max_ttl?: number;
  delegation_max_ttl?: number;
  locked_tools?: string[];
  max_runtime_mode?: string;
}) => api<ManagedSettings>("PUT", "/managed-settings", input);

export interface NotificationItem {
  id: string;
  org_id: string;
  recipient_id: string;
  kind: string;
  agent_id: string | null;
  title: string;
  detail: Record<string, unknown>;
  created_at: string;
  read_at: string | null;
}

export const fetchNotifications = () =>
  api<{ notifications: NotificationItem[]; unread: number }>("GET", "/notifications");
export const markNotificationRead = (id: string) =>
  api<{ read: boolean }>(
    "POST",
    `/notifications/${encodeURIComponent(id)}/read`,
    {},
  );

/** W26：管理台 org 维度用户密钥治理（users.manage）。 */
export interface AdminUserKeyItem {
  id: string;
  user_id: string;
  username: string;
  name: string;
  key_hint: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  use_count: number;
}

export const listOrgUserKeys = () =>
  api<{ keys: AdminUserKeyItem[] }>("GET", "/admin/user-keys");
export const revokeOrgUserKey = (keyId: string) =>
  api<{ revoked: boolean; owner_id: string }>(
    "POST",
    `/admin/user-keys/${encodeURIComponent(keyId)}/revoke`,
    {},
  );

/** W32：管理员发布全员公告。 */
export const sendAnnouncement = (input: { title: string; detail?: string }) =>
  api<{ sent: boolean; recipients: number }>("POST", "/admin/announcements", input);

export interface AgentTokenItem {
  id: string;
  agent_id: string;
  org_id: string;
  key_hint: string;
  device_id: string;
  issued_by: string;
  issued_at: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  use_count: number;
}

export interface IssuedToken {
  id: string;
  agent_id: string;
  org_id: string;
  /** 明文只在签发响应出现一次（后端不再回显）。 */
  token: string;
  expires_at: string;
}

export const issueAgentToken = (agentId: string, ttlSeconds = 3600) =>
  api<IssuedToken>("POST", `/agents/${encodeURIComponent(agentId)}/tokens`, {
    ttl_seconds: ttlSeconds,
  });
export const listAgentTokens = (agentId: string) =>
  api<{ tokens: AgentTokenItem[] }>("GET", `/agents/${encodeURIComponent(agentId)}/tokens`);
export const revokeAgentToken = (tokenId: string) =>
  api<{ revoked: boolean }>("POST", `/agents/tokens/${encodeURIComponent(tokenId)}/revoke`, {});

export interface DelegationItem {
  id: string;
  org_id: string;
  from_agent_id: string;
  to_agent_id: string;
  scope: string;
  key_hint: string;
  issued_by: string;
  issued_at: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  use_count: number;
  parent_delegation_id?: string | null;
  depth?: number;
}

export interface IssuedDelegation {
  id: string;
  from_agent_id: string;
  to_agent_id: string;
  org_id: string;
  scope: string;
  /** 明文只在签发响应出现一次（后端不再回显）。 */
  token: string;
  expires_at: string;
}

export const grantDelegation = (
  fromAgentId: string,
  input: { to_agent_id: string; scope: string; ttl_seconds?: number },
) =>
  api<IssuedDelegation>(
    "POST",
    `/agents/${encodeURIComponent(fromAgentId)}/delegations`,
    input,
  );
export const listDelegations = (agentId: string) =>
  api<{ delegations: DelegationItem[] }>(
    "GET",
    `/agents/${encodeURIComponent(agentId)}/delegations`,
  );
export const revokeDelegation = (delegationId: string) =>
  api<{ revoked: boolean }>(
    "POST",
    `/agents/delegations/${encodeURIComponent(delegationId)}/revoke`,
    {},
  );

export const listModels = () => api<{ models: ModelItem[] }>("GET", "/models");
export const createModel = (input: {
  name: string;
  display_name?: string;
  provider: string;
  upstream_url: string;
  upstream_model?: string;
  visible_roles?: string[];
  input_price_per_1k?: number | null;
  output_price_per_1k?: number | null;
  kind?: string;
}) => api<{ model_id: string; status: string }>("POST", "/models", input);
export const updateModel = (
  id: string,
  input: {
    display_name?: string;
    provider?: string;
    upstream_url?: string;
    upstream_model?: string;
    kind?: string;
    visible_roles?: string[] | null;
    input_price_per_1k?: number | null;
    output_price_per_1k?: number | null;
  },
) => api<{ model_id: string; updated: boolean }>("POST", `/models/${id}`, input);
export const setModelStatus = (id: string, status: string) =>
  api<{ model_id: string; status: string }>("POST", `/models/${id}/status`, { status });

export const listContextSources = () =>
  api<{ sources: ContextSourceItem[] }>("GET", "/context-sources");
export const createContextSource = (input: {
  name: string;
  kind: string;
  endpoint_url?: string;
  secret?: string | null;
  options?: Record<string, unknown> | null;
  visible_roles?: string[];
}) => api<{ source_id: string; status: string }>("POST", "/context-sources", input);
export const updateContextSource = (
  id: string,
  input: {
    name?: string;
    kind?: string;
    endpoint_url?: string;
    secret?: string | null;
    options?: Record<string, unknown> | null;
    visible_roles?: string[] | null;
  },
) => api<{ source_id: string; updated: boolean }>("POST", `/context-sources/${encodeURIComponent(id)}`, input);
export const setContextSourceStatus = (id: string, status: string) =>
  api<{ source_id: string; status: string }>(
    "POST",
    `/context-sources/${encodeURIComponent(id)}/status`,
    { status },
  );

/** 内置知识库文档（V1.1 B9：builtin 知识源的文档入库与删除）。 */
export interface KbDocumentItem {
  id: string;
  source_id: string;
  title: string;
  char_count: number;
  chunk_count: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  semantic_chunks: number;
}
export const listKbDocuments = (sourceId: string) =>
  api<{ source_id: string; source_name: string; documents: KbDocumentItem[] }>(
    "GET",
    `/context-sources/${encodeURIComponent(sourceId)}/documents`,
  );
export const addKbDocument = (sourceId: string, input: { title: string; text: string }) =>
  api<{
    document_id: string;
    title: string;
    chunk_count: number;
    replaced: boolean;
    semantic_chunks: number;
    semantic_dim: number;
    semantic_model: string | null;
    semantic_error: string | null;
  }>("POST", `/context-sources/${encodeURIComponent(sourceId)}/documents`, input);
export const reindexContextSource = (sourceId: string) =>
  api<{
    source_id: string;
    chunks: number;
    semantic_chunks: number;
    semantic_dim: number;
    semantic_model: string;
  }>("POST", `/context-sources/${encodeURIComponent(sourceId)}/reindex`);
export const importKbDocument = (
  sourceId: string,
  input: { filename: string; content_base64: string; title?: string },
) =>
  api<{
    document_id: string;
    title: string;
    filename: string;
    format: string;
    char_count: number;
    chunk_count: number;
    replaced: boolean;
    semantic_chunks: number;
    semantic_dim: number;
    semantic_model: string | null;
    semantic_error: string | null;
  }>("POST", `/context-sources/${encodeURIComponent(sourceId)}/documents/import`, input);
export const deleteKbDocument = (sourceId: string, documentId: string) =>
  api<{ source_id: string; document_id: string; deleted: boolean }>(
    "POST",
    `/context-sources/${encodeURIComponent(sourceId)}/documents/${encodeURIComponent(documentId)}/delete`,
  );

/** 文档预览（V1.2 C6）：按 offset/limit 分页返回正文窗口。 */
export interface KbDocumentPreview extends KbDocumentItem {
  offset: number;
  limit: number;
  total_chars: number;
  text: string;
  has_more: boolean;
  next_offset: number | null;
}
export const previewKbDocument = (sourceId: string, documentId: string, offset = 0, limit = 2000) =>
  api<KbDocumentPreview>(
    "GET",
    `/context-sources/${encodeURIComponent(sourceId)}/documents/${encodeURIComponent(documentId)}/preview?${new URLSearchParams({ offset: String(offset), limit: String(limit) })}`,
  );
export const reindexKbDocument = (sourceId: string, documentId: string) =>
  api<{
    source_id: string;
    document_id: string;
    chunks: number;
    semantic_chunks: number;
    semantic_dim: number;
    semantic_model: string;
  }>(
    "POST",
    `/context-sources/${encodeURIComponent(sourceId)}/documents/${encodeURIComponent(documentId)}/reindex`,
  );
export interface KbBatchImportItem {
  ok: boolean;
  filename: string;
  document_id?: string;
  title?: string;
  format?: string;
  char_count?: number;
  chunk_count?: number;
  replaced?: boolean;
  semantic_chunks?: number;
  semantic_dim?: number;
  semantic_model?: string | null;
  semantic_error?: string | null;
  error?: string;
}
export const importKbDocumentBatch = (
  sourceId: string,
  files: { filename: string; content_base64: string; title?: string }[],
) =>
  api<{
    source_id: string;
    total: number;
    succeeded: number;
    failed: number;
    results: KbBatchImportItem[];
  }>("POST", `/context-sources/${encodeURIComponent(sourceId)}/documents/import-batch`, { files });

export const listMcpServers = () => api<{ servers: McpServerItem[] }>("GET", "/mcp-servers");
export const createMcpServer = (input: {
  name: string;
  transport: string;
  endpoint: string;
  description?: string;
  visible_roles?: string[];
  secret?: string;
  proxy_mode?: string;
  read_only_tools?: string[];
}) => api<{ server_id: string; status: string }>("POST", "/mcp-servers", input);
export const updateMcpServer = (
  id: string,
  input: {
    name?: string;
    transport?: string;
    endpoint?: string;
    description?: string;
    visible_roles?: string[] | null;
    secret?: string | null;
    proxy_mode?: string;
    read_only_tools?: string[] | null;
  },
) => api<{ server_id: string; updated: boolean }>("POST", `/mcp-servers/${encodeURIComponent(id)}`, input);
export const setMcpServerStatus = (id: string, status: string) =>
  api<{ server_id: string; status: string }>("POST", `/mcp-servers/${encodeURIComponent(id)}/status`, {
    status,
  });

export const listPresets = () => api<{ presets: AgentPresetItem[] }>("GET", "/presets");
export const createPreset = (input: {
  name: string;
  description?: string;
  system_prompt?: string;
  model?: string;
  skills?: string[];
  tools?: string[];
  context_sources?: string[];
  mcp_servers?: string[];
  quota_policy_id?: string;
}) => api<{ preset_id: string; status: string }>("POST", "/presets", input);
export const updatePreset = (
  id: string,
  input: {
    name?: string;
    description?: string;
    system_prompt?: string;
    model?: string;
    skills?: string[];
    tools?: string[];
    context_sources?: string[];
    mcp_servers?: string[];
    quota_policy_id?: string;
  },
) => api<{ preset_id: string; updated: boolean }>("POST", `/presets/${encodeURIComponent(id)}`, input);
export const setPresetStatus = (id: string, status: string) =>
  api<{ preset_id: string; status: string }>("POST", `/presets/${encodeURIComponent(id)}/status`, {
    status,
  });
export const assignPreset = (id: string, input: { target_type: string; target_id: string }) =>
  api<{ preset_id: string; target_type: string; target_id: string; assigned: boolean }>(
    "POST",
    `/presets/${encodeURIComponent(id)}/assignments`,
    input,
  );
export const unassignPreset = (id: string, input: { target_type: string; target_id: string }) =>
  api<{ preset_id: string; target_type: string; target_id: string; removed: boolean }>(
    "POST",
    `/presets/${encodeURIComponent(id)}/assignments/remove`,
    input,
  );
export const getMyPreset = () =>
  api<{
    preset: PresetContent | null;
    resolved_context_sources?: ResolvedContextSource[];
    resolved_mcp_servers?: ResolvedMcpServer[];
    resolved_from: PresetSource | null;
  }>("GET", "/me/preset");

export const listSkills = () =>
  api<{ skills: SkillPackageItem[]; pending: string[] }>("GET", "/skills");
export const uploadSkill = (file: File) =>
  apiUpload<{
    skill_id: string;
    name: string;
    version: string;
    version_id: string;
    sha256: string;
    size_bytes: number;
    file_count: number;
    created: boolean;
  }>("/skills", file, "application/zip");
export const setSkillVersion = (id: string, versionId: string) =>
  api<{ skill_id: string; version_id: string; switched: boolean }>(
    "POST",
    `/skills/${encodeURIComponent(id)}/version`,
    { version_id: versionId },
  );
export const setSkillStatus = (id: string, status: string) =>
  api<{ skill_id: string; status: string }>("POST", `/skills/${encodeURIComponent(id)}/status`, {
    status,
  });
export const bindSkill = (id: string, input: { target_type: string; target_id: string }) =>
  api<{ skill_id: string; name: string; target_type: string; target_id: string; bound: boolean }>(
    "POST",
    `/skills/${encodeURIComponent(id)}/bindings`,
    input,
  );
export const unbindSkill = (id: string, input: { target_type: string; target_id: string }) =>
  api<{
    skill_id: string;
    name: string;
    target_type: string;
    target_id: string;
    removed: boolean;
  }>("POST", `/skills/${encodeURIComponent(id)}/bindings/remove`, input);
export const getMySkills = () => api<{ skills: MySkill[] }>("GET", "/me/skills");
export const downloadMySkill = (name: string) =>
  apiDownload(`/me/skills/${encodeURIComponent(name)}/download`);

export const listVisibleContextSources = () =>
  api<{ sources: VisibleContextSource[] }>("GET", "/context/sources");
export const listContextTools = () => api<{ tools: ContextTool[] }>("GET", "/context/tools");

export const listPats = () => api<{ tokens: PersonalToken[] }>("GET", "/pats");
export const createPat = (input: { name: string; expires_in_days: number }) =>
  api<{ id: string; token: string; name: string; scopes: string[]; expires_at: string }>(
    "POST",
    "/pats",
    input,
  );
export const revokePat = (id: string) =>
  api<{ token_id: string; status: string }>("POST", `/pats/${encodeURIComponent(id)}/revoke`, {});

export const listMyCredentials = () =>
  api<{ credentials: CredentialItem[] }>("GET", "/me/credentials");
export const createMyCredential = (input: { provider: string; label: string; secret: string }) =>
  api<{ credential_id: string; status: string }>("POST", "/me/credentials", input);
export const setMyCredentialStatus = (id: string, status: string) =>
  api<{ credential_id: string; status: string }>(
    "POST",
    `/me/credentials/${encodeURIComponent(id)}/status`,
    { status },  );

export const licenseStatus = () => api<LicenseState>("GET", "/license/status");
export const activateLicense = (document: Record<string, unknown>) =>
  api<{ serial_no: string; seats: number }>("POST", "/license/activate", document);

export interface LicenseState {
  phase: string;
  seats: number;
  active_users: number;
  serial_no: string | null;
  customer: string | null;
  edition: string | null;
  expires_at: string | null;
  grace_until: string | null;
  valid_until: string | null;
  usable: boolean;
  detail: string;
}

export interface Org {
  id: string;
  name: string;
  status: string;
}

export interface ConsoleUser {
  id: string;
  username: string;
  status: string;
  team_id: string | null;
  profile_id: string | null;
  roles: string[];
}

export interface Role {
  id: string;
  name: string;
  builtin: boolean;
  org_id: string | null;
  permissions: string[];
}

export interface QuotaPolicy {
  scope: string;
  scope_id: string;
  period: string;
  token_limit: number | null;
  request_limit: number | null;
  concurrency_limit: number | null;
  overflow_action: string;
  degrade_model: string | null;
}

export interface UsageRow {
  key: string;
  label: string;
  input_tokens: number;
  output_tokens: number;
  requests: number;
  tool_calls: number;
  cost: number | null;
}

export interface UsageReport {
  rows: UsageRow[];
  unrated_models: string[];
  estimated_tokens: number;
  estimated_requests: number;
  currency: string;
}

export interface AuditEvent {
  id: string;
  ts: string;
  actor_id: string | null;
  org_id: string | null;
  action: string;
  target: string | null;
  detail: Record<string, unknown>;
  hash: string;
}

export interface ApprovalItem {
  id: string;
  flow_id: string;
  org_id: string;
  requester_id: string;
  /** W6：`agent` 表示由智能体发起（requester_id 是其 owner，人类责任人）。 */
  requester_type?: "user" | "agent";
  requester_agent_id?: string | null;
  payload: Record<string, unknown>;
  status: string;
  expires_at: string;
}

export interface CredentialItem {
  id: string;
  label: string;
  provider: string;
  key_hint: string;
  status: string;
  use_count: number;
  last_used_at: string | null;
}

export interface PersonalToken {
  id: string;
  name: string;
  scopes: string[];
  expires_at: string;
  last_used_at: string | null;
  created_at: string;
  status: string;
}

export interface ModelItem {
  id: string;
  name: string;
  display_name: string;
  provider: string;
  upstream_url: string;
  upstream_model: string;
  status: string;
  kind: string;
  visible_roles: string[];
  input_price_per_1k: number | null;
  output_price_per_1k: number | null;
}

export interface ContextSourceItem {
  id: string;
  name: string;
  kind: string;
  endpoint_url: string;
  document_count: number;
  has_secret: boolean;
  key_hint: string;
  options: Record<string, unknown>;
  visible_roles: string[];
  status: string;
  use_count: number;
  last_used_at: string | null;
  created_at: string;
}

export interface McpServerItem {
  id: string;
  name: string;
  transport: string;
  endpoint: string;
  description: string;
  visible_roles: string[];
  status: string;
  proxy_mode: string;
  has_secret: boolean;
  key_hint: string;
  read_only_tools: string[];
  use_count: number;
  last_used_at: string | null;
  created_at: string;
}

export interface VisibleContextSource {
  id: string;
  name: string;
  kind: string;
}

export interface ContextTool {
  id: string;
  name: string;
  transport: string;
  endpoint: string;
  description: string;
}

export interface PresetAssignment {
  target_type: string;
  target_id: string;
  target_label: string;
  assigned_at: string;
}

export interface AgentPresetItem {
  id: string;
  name: string;
  description: string;
  system_prompt: string;
  model: string;
  skills: string[];
  tools: string[];
  context_sources: string[];
  mcp_servers: string[];
  quota_policy_id: string;
  status: string;
  created_at: string;
  updated_at: string;
  assignments: PresetAssignment[];
}

export interface ResolvedContextSource {
  id: string;
  name: string;
  kind: string;
}

export interface PresetContent {
  id: string;
  name: string;
  description: string;
  system_prompt: string;
  model: string;
  skills: string[];
  tools: string[];
  context_sources: string[];
  mcp_servers: string[];
  quota_policy_id: string;
}

export interface ResolvedMcpServer {
  id: string;
  name: string;
  transport: string;
  endpoint: string;
  proxy_mode: string;
}

export interface PresetSource {
  target_type: string;
  target_id: string;
  target_label: string;
}

export interface SkillVersionInfo {
  id: string;
  version: string;
  sha256: string;
  size_bytes: number;
  file_count: number;
  created_at: string;
  is_current: boolean;
}

export interface SkillBindings {
  presets: { id: string; name: string }[];
  users: { id: string; username: string }[];
}

export interface SkillPackageItem {
  id: string;
  name: string;
  description: string;
  status: string;
  current_version: SkillVersionInfo | null;
  versions: SkillVersionInfo[];
  bindings: SkillBindings;
  created_at: string;
  updated_at: string;
}

export interface MySkill {
  name: string;
  description: string;
  version: string;
  sha256: string;
  size_bytes: number;
  source: string;
}


/** ---- 服务账号与服务令牌（V1.1 B7） ---- */

export interface ServiceAccountRole {
  id: string;
  name: string;
}

export interface ServiceTokenItem {
  id: string;
  name: string;
  scopes: string[];
  expires_at: string;
  last_used_at: string | null;
  created_at: string;
  status: string;
}

export interface ServiceAccountItem {
  id: string;
  name: string;
  description: string;
  status: string;
  roles: ServiceAccountRole[];
  tokens: ServiceTokenItem[];
  last_used_at: string | null;
  created_at: string;
}

export interface IssuedServiceToken {
  token_id: string;
  token: string;
  name: string;
  scopes: string[];
  expires_at: string;
}

export const getServiceAccounts = () =>
  api<{ accounts: ServiceAccountItem[] }>("GET", "/service-accounts");

export const createServiceAccount = (input: {
  name: string;
  description?: string;
  roles?: string[];
}) => api<{ service_account_id: string; status: string }>("POST", "/service-accounts", input);

export const updateServiceAccount = (
  id: string,
  input: { name?: string; description?: string; roles?: string[] | null },
) =>
  api<{ service_account_id: string; updated: boolean }>(
    "POST",
    `/service-accounts/${encodeURIComponent(id)}`,
    input,
  );

export const setServiceAccountStatus = (id: string, status: string) =>
  api<{ service_account_id: string; status: string }>(
    "POST",
    `/service-accounts/${encodeURIComponent(id)}/status`,
    { status },
  );

export const createServiceToken = (
  id: string,
  input: { name: string; expires_in_days?: number; scopes?: string[] },
) =>
  api<IssuedServiceToken>(
    "POST",
    `/service-accounts/${encodeURIComponent(id)}/tokens`,
    input,
  );

export const revokeServiceToken = (id: string, tokenId: string) =>
  api<{ token_id: string; status: string }>(
    "POST",
    `/service-accounts/${encodeURIComponent(id)}/tokens/${encodeURIComponent(tokenId)}/revoke`,
  );

/** ---- 对外 OpenAPI 文档（V1.1 B7） ---- */

export interface OpenApiOperation {
  summary?: string;
  description?: string;
  tags?: string[];
  security?: Record<string, unknown>[];
}

export interface OpenApiDocument {
  openapi: string;
  info: { title: string; version: string; description?: string };
  servers?: { url: string; description?: string }[];
  security?: Record<string, unknown>[];
  paths: Record<string, Record<string, OpenApiOperation>>;
}

export const getPublicOpenApi = () =>
  api<OpenApiDocument>("GET", "/public-api/openapi.json");


/** ---- 资源级授权（V1.1 B8） ---- */

export interface ResourceGrantItem {
  id: string;
  principal_type: string;
  principal_id: string;
  principal_label: string;
  level: string;
  granted_by: string | null;
  created_at: string;
  expires_at: string | null;
  expired: boolean;
}

export interface ResourceGrantList {
  resource_type: string;
  resource_id: string;
  grants: ResourceGrantItem[];
}

export interface ResourceGrantInput {
  resource_type: string;
  resource_id: string;
  principal_type: string;
  principal_id: string;
}

export const listResourceGrants = (resourceType: string, resourceId: string) =>
  api<ResourceGrantList>(
    "GET",
    `/resource-grants?resource_type=${encodeURIComponent(resourceType)}&resource_id=${encodeURIComponent(resourceId)}`,
  );

export const createResourceGrant = (
  input: ResourceGrantInput & { level: string; expires_at?: string | null },
) => api<{ grant_id: string; grant: ResourceGrantItem | null }>("POST", "/resource-grants", input);

export const revokeResourceGrant = (input: ResourceGrantInput) =>
  api<{ resource_type: string; resource_id: string; revoked: boolean }>(
    "POST",
    "/resource-grants/revoke",
    input,
  );
