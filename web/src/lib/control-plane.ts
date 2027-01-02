/**
 * LingGenAI 企业控制面客户端（用户台）。
 *
 * 控制面地址来自 `VITE_CONTROL_PLANE_URL`（部署期注入）或 localStorage 覆盖；
 * 未配置时用户台保持上游 dashboard 原生行为。会话 token 仅用于控制面 API，
 * 与 Hermes dashboard 自身的 session token 是两套独立凭证。
 *
 * 单次登录：dashboard 以企业账号（eap-local provider）签入后，`adoptEnterpriseSession`
 * 从 `/api/auth/me` 领受控制面 token 存入本地，无需再过用户台自己的登录页。
 */

import { fetchJSON, HERMES_BASE_PATH } from "@/lib/api";

const TOKEN_KEY = "eap-control-plane-token";
const URL_KEY = "eap-control-plane-url";

declare global {
  interface Window {
    __LINGGEN_CONTROL_PLANE_URL__?: string;
  }
}

export interface SessionInfo {
  user_id: string;
  username: string;
  org_id: string;
  idp: string;
  roles: string[];
  /** Effective permission codes (`/auth/me`); absent on older control planes. */
  permissions?: string[];
  /** The caller's session id (`/auth/me`) — marks the current row (W33). */
  session_id?: string;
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
  scope: string;
  start: string;
  end: string;
  rows: UsageRow[];
  unrated_models: string[];
  estimated_tokens: number;
  estimated_requests: number;
  currency: string;
}

export interface QuotaPolicyView {
  scope: string;
  scope_id: string;
  period: string;
  token_limit: number | null;
  request_limit: number | null;
  concurrency_limit: number | null;
  overflow_action: string;
  degrade_model: string | null;
  current_tokens?: number;
  current_requests?: number;
  current_concurrency?: number;
}

export interface QuotaStatus {
  policies: QuotaPolicyView[];
  today: { tokens: number; requests: number };
  month: { tokens: number; requests: number };
}

export function controlPlaneUrl(): string {
  const injected = (import.meta.env?.VITE_CONTROL_PLANE_URL ?? "") as string;
  if (injected) return injected.replace(/\/$/, "");
  const runtime = typeof window !== "undefined" ? window.__LINGGEN_CONTROL_PLANE_URL__ ?? "" : "";
  if (runtime) return runtime.replace(/\/$/, "");
  try {
    return (localStorage.getItem(URL_KEY) ?? "").replace(/\/$/, "");
  } catch {
    return "";
  }
}

export function isControlPlaneConfigured(): boolean {
  return controlPlaneUrl().length > 0;
}

export function controlPlaneToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setControlPlaneSession(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* 隐私模式下 localStorage 不可写：退化为内存态由调用方处理 */
  }
}

/**
 * dashboard 以企业账号（eap-local）签入后领受控制面会话：`/api/auth/me` 会携带
 * provider 附加的 `eap_control_plane_token`。每次应用启动都调用（顺带刷新本地旧
 * token）；返回是否领受到了企业会话。
 */
export async function adoptEnterpriseSession(): Promise<boolean> {
  if (!isControlPlaneConfigured()) return false;
  try {
    const me = await fetchJSON<Record<string, unknown>>("/api/auth/me", undefined, {
      allowUnauthorized: true,
    });
    if (me?.provider !== "eap-local") return false;
    const token = typeof me.eap_control_plane_token === "string" ? me.eap_control_plane_token : "";
    if (!token) return false;
    setControlPlaneSession(token);
    return true;
  } catch {
    return false;
  }
}

export function clearControlPlaneSession(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

export class ControlPlaneError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

type FetchLike = typeof fetch;

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  fetchImpl?: FetchLike,
): Promise<T> {
  const doFetch = fetchImpl ?? fetch;
  const token = controlPlaneToken();
  let response: Response;
  try {
    response = await doFetch(`${controlPlaneUrl()}${path}`, {
      method,
      headers: {
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    });
  } catch {
    throw new ControlPlaneError(0, "控制面服务不可达，请检查网络或联系管理员");
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    const message =
      (detail?.detail && typeof detail.detail === "string" && detail.detail) ||
      `请求失败（${response.status}）`;
    throw new ControlPlaneError(response.status, message);
  }
  return (await response.json()) as T;
}

export function localLogin(
  org: string,
  username: string,
  password: string,
  fetchImpl?: FetchLike,
): Promise<{ token: string; expires_at: string; user_id: string }> {
  return request("POST", "/auth/local/login", { org, username, password }, fetchImpl);
}

/**
 * Sign in through the dashboard's eap-local provider. This is the one-door path: the
 * dashboard sets its HttpOnly session cookies and returns the control-plane token for the
 * user console to adopt. The direct control-plane login above remains for standalone/dev use.
 */
export async function dashboardLocalLogin(
  org: string,
  username: string,
  password: string,
  fetchImpl?: FetchLike,
): Promise<{ eap_control_plane_token: string }> {
  const doFetch = fetchImpl ?? fetch;
  let response: Response;
  try {
    response = await doFetch(`${HERMES_BASE_PATH}/auth/password-login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ provider: "eap-local", org, username, password, next: "/" }),
    });
  } catch {
    throw new ControlPlaneError(0, "用户台服务不可达，请检查网络或联系管理员");
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    const message =
      (detail?.detail && typeof detail.detail === "string" && detail.detail) ||
      `登录失败（${response.status}）`;
    throw new ControlPlaneError(response.status, message);
  }
  const body = (await response.json()) as { eap_control_plane_token?: unknown };
  const token = typeof body.eap_control_plane_token === "string" ? body.eap_control_plane_token : "";
  if (!token) throw new ControlPlaneError(502, "用户台未返回企业会话，请联系管理员");
  return { eap_control_plane_token: token };
}

export function oidcLoginUrl(fetchImpl?: FetchLike): Promise<{ authorization_url: string }> {
  return request("GET", "/auth/oidc/login", undefined, fetchImpl);
}

export function logout(fetchImpl?: FetchLike): Promise<{ revoked: boolean }> {
  return request("POST", "/auth/logout", {}, fetchImpl);
}

export function fetchMe(fetchImpl?: FetchLike): Promise<SessionInfo> {
  return request("GET", "/auth/me", undefined, fetchImpl);
}

/** W31: self-service password change (old proof + new secret). */
export function changePassword(
  input: { current_password: string; new_password: string },
  fetchImpl?: FetchLike,
): Promise<{ changed: boolean }> {
  return request("POST", "/auth/password", input, fetchImpl);
}

/** W33: the caller's own live sessions (ids only, never tokens). */
export interface SessionItem {
  id: string;
  idp: string;
  created_at: string;
  expires_at: string;
}

export function listMySessions(
  fetchImpl?: FetchLike,
): Promise<{ sessions: SessionItem[] }> {
  return request("GET", "/auth/sessions", undefined, fetchImpl);
}

export function revokeMySession(
  sessionId: string,
  fetchImpl?: FetchLike,
): Promise<{ revoked: boolean }> {
  return request(
    "POST",
    `/auth/sessions/${encodeURIComponent(sessionId)}/revoke`,
    {},
    fetchImpl,
  );
}

/** W25: self-service API keys — the plaintext appears only at issue. */
export interface UserKeyItem {
  id: string;
  name: string;
  key_hint: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  use_count: number;
}

export interface IssuedUserKeyView {
  id: string;
  name: string;
  token: string;
  expires_at: string;
}

export function listUserKeys(fetchImpl?: FetchLike): Promise<{ keys: UserKeyItem[] }> {
  return request("GET", "/auth/keys", undefined, fetchImpl);
}

export function issueUserKey(
  input: { name: string; ttl_seconds?: number },
  fetchImpl?: FetchLike,
): Promise<IssuedUserKeyView> {
  return request("POST", "/auth/keys", input, fetchImpl);
}

export function revokeUserKey(
  keyId: string,
  fetchImpl?: FetchLike,
): Promise<{ revoked: boolean }> {
  return request("POST", `/auth/keys/${encodeURIComponent(keyId)}/revoke`, {}, fetchImpl);
}

export function fetchMyUsage(
  start?: string,
  end?: string,
  fetchImpl?: FetchLike,
): Promise<UsageReport> {
  const params = new URLSearchParams();
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  const suffix = params.size ? `?${params}` : "";
  return request("GET", `/usage/me${suffix}`, undefined, fetchImpl);
}

export function fetchMyQuota(fetchImpl?: FetchLike): Promise<QuotaStatus> {
  return request("GET", "/quota/me", undefined, fetchImpl);
}

/** 提额申请的完整 payload（W24）：执行器是全列 upsert——漏填即清空，必须全字段提交。 */
export interface QuotaRaisePayload {
  scope: "user" | "org";
  scope_id: string;
  period: "day" | "month" | "concurrent";
  token_limit: number | null;
  request_limit: number | null;
  concurrency_limit: number | null;
  overflow_action: "block" | "degrade";
  degrade_model: string | null;
}

export function requestQuotaRaise(
  payload: QuotaRaisePayload,
  fetchImpl?: FetchLike,
): Promise<{ id: string; status: string }> {
  return request(
    "POST",
    "/approvals",
    { trigger: "quota.overflow", payload },
    fetchImpl,
  );
}

/** 触发浏览器下载个人用量 CSV（鉴权走 Authorization，不走 URL 参数）。 */
export async function downloadMyUsageCsv(
  start?: string,
  end?: string,
  fetchImpl?: FetchLike,
): Promise<void> {
  const doFetch = fetchImpl ?? fetch;
  const params = new URLSearchParams({ format: "csv" });
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  const response = await doFetch(`${controlPlaneUrl()}/usage/me?${params}`, {
    headers: { Authorization: `Bearer ${controlPlaneToken()}` },
  });
  if (!response.ok) throw new ControlPlaneError(response.status, "CSV 导出失败");
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "my-usage.csv";
  anchor.click();
  URL.revokeObjectURL(url);
}

// ── Approvals inbox (Track W) ────────────────────────────────────────────

export interface ApprovalRequestView {
  id: string;
  flow_id: string;
  org_id: string;
  requester_id: string;
  payload: Record<string, unknown>;
  status: string;
  expires_at: string;
}

export interface ApprovalListResponse {
  requests: ApprovalRequestView[];
}

/** `box=mine` = my requests; `box=inbox` requires `approvals.handle` (403 otherwise). */
export function fetchApprovals(
  box: "mine" | "inbox",
  fetchImpl?: FetchLike,
): Promise<ApprovalListResponse> {
  return request("GET", `/approvals?box=${box}`, undefined, fetchImpl);
}

export function decideApproval(
  requestId: string,
  approved: boolean,
  fetchImpl?: FetchLike,
): Promise<{ status: string }> {
  return request(
    "POST",
    `/approvals/${encodeURIComponent(requestId)}/decision`,
    { approved },
    fetchImpl,
  );
}

/** True when a control-plane session token is present (not validated). */
export function hasControlPlaneSession(): boolean {
  return controlPlaneToken().length > 0;
}

// ── Agent registry (Track A A0 / Track W W2) ────────────────────────────

export interface AgentView {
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

export interface AgentCreateInput {
  name: string;
  description?: string;
  sponsor_id?: string | null;
  team_id?: string | null;
  cost_center?: string;
  risk_tier?: string;
  version?: string;
  blueprint?: Record<string, unknown>;
}

export function fetchAgents(fetchImpl?: FetchLike): Promise<{ agents: AgentView[] }> {
  return request("GET", "/agents", undefined, fetchImpl);
}

export function createAgent(
  input: AgentCreateInput,
  fetchImpl?: FetchLike,
): Promise<AgentView> {
  return request("POST", "/agents", input, fetchImpl);
}

export function transitionAgent(
  agentId: string,
  toState: string,
  reason = "",
  fetchImpl?: FetchLike,
): Promise<AgentView> {
  return request(
    "POST",
    `/agents/${encodeURIComponent(agentId)}/transition`,
    { to_state: toState, reason },
    fetchImpl,
  );
}

export function fetchAgentEvents(
  agentId: string,
  fetchImpl?: FetchLike,
): Promise<{ events: AgentLifecycleEvent[] }> {
  return request("GET", `/agents/${encodeURIComponent(agentId)}/events`, undefined, fetchImpl);
}

// ── Policy self-check (W10): a member-side read-only "may I do this?" ────

export interface PolicyDecisionView {
  effect: "allow" | "ask" | "block";
  rule_id: string | null;
  rule_name: string | null;
  agent_id: string | null;
  action: string;
}

export function evaluatePolicy(
  input: { agent_id: string; action: string; resource?: string },
  fetchImpl?: FetchLike,
): Promise<PolicyDecisionView> {
  return request(
    "POST",
    "/policy/evaluate",
    {
      agent_id: input.agent_id,
      action: input.action,
      ...(input.resource ? { resource: input.resource } : {}),
    },
    fetchImpl,
  );
}

// ── Governance notifications (W13) ──────────────────────────────────────

export interface NotificationView {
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

export function fetchNotifications(
  fetchImpl?: FetchLike,
): Promise<{ notifications: NotificationView[]; unread: number }> {
  return request("GET", "/notifications", undefined, fetchImpl);
}

export function markNotificationRead(
  notificationId: string,
  fetchImpl?: FetchLike,
): Promise<{ read: boolean }> {
  return request(
    "POST",
    `/notifications/${encodeURIComponent(notificationId)}/read`,
    {},
    fetchImpl,
  );
}

// ── Context candidates (W2) ─────────────────────────────────────────────

export interface ContextCandidateView {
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

export function fetchContextCandidates(
  box: "mine" | "inbox",
  fetchImpl?: FetchLike,
): Promise<{ candidates: ContextCandidateView[] }> {
  return request("GET", `/context/candidates?box=${box}`, undefined, fetchImpl);
}

export function decideContextCandidate(
  candidateId: string,
  approved: boolean,
  fetchImpl?: FetchLike,
): Promise<ContextCandidateView> {
  return request(
    "POST",
    `/context/candidates/${encodeURIComponent(candidateId)}/decision`,
    { approved },
    fetchImpl,
  );
}
