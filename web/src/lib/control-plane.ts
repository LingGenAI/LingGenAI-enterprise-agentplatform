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
