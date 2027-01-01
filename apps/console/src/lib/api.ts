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
    return (localStorage.getItem(URL_KEY) ?? "").replace(/\/$/, "");
  } catch {
    return "";
  }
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

export interface SessionInfo {
  user_id: string;
  username: string;
  org_id: string;
  idp: string;
  roles: string[];
}

export const loginLocal = (org: string, username: string, password: string) =>
  api<{ token: string }>("POST", "/auth/local/login", { org, username, password });
export const fetchMe = () => api<SessionInfo>("GET", "/auth/me");
export const logout = () => api<{ revoked: boolean }>("POST", "/auth/logout", {});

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

export const licenseStatus = () => api<LicenseState>("GET", "/license/status");
export const activateLicense = (document: Record<string, unknown>) =>
  api<{ serial_no: string; seats: number }>("POST", "/license/activate", document);

export interface LicenseState {
  phase: string;
  seats: number;
  active_users: number;
  serial_no: string | null;
  customer: string | null;
  expires_at: string | null;
  grace_until: string | null;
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
