// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import {
  changePassword,
  createContextSource,
  createPat,
  fetchMe,
  fetchNotifications,
  getToken,
  licenseStatus,
  listApprovals,
  listContextSources,
  listMcpServers,
  listModels,
  listPresets,
  listSkills,
  listUsers,
  type ApprovalItem,} from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  baseUrl: vi.fn(() => "https://cp.example.com"),
  getToken: vi.fn(() => "tok"),
  setToken: vi.fn(),
  clearToken: vi.fn(),
  loginLocal: vi.fn(),
  loginLdap: vi.fn(),
  fetchAuthMethods: vi.fn(async () => ({
    local_login_enabled: true,
    ldap: false,
    oidc: false,
    ldap_default_org: "",
  })),
  fetchMe: vi.fn(),
  logout: vi.fn(async () => ({})),
  changePassword: vi.fn(),
  licenseStatus: vi.fn(),
  listOrgs: vi.fn(async () => ({ organizations: [] })),
  createOrg: vi.fn(),
  setOrgStatus: vi.fn(),
  listUsers: vi.fn(async () => ({ users: [] })),
  createUser: vi.fn(),
  setUserStatus: vi.fn(),
  assignRole: vi.fn(),
  listRoles: vi.fn(async () => ({ roles: [] })),
  createRole: vi.fn(),
  listPolicies: vi.fn(async () => ({ policies: [] })),
  savePolicy: vi.fn(),
  usageReport: vi.fn(async () => ({ rows: [], unrated_models: [], estimated_tokens: 0, estimated_requests: 0, currency: "USD" })),
  searchAudit: vi.fn(async () => ({ events: [], count: 0 })),
  auditIntegrity: vi.fn(async () => ({ ok: true, checked: 0, broken_event_id: null })),
  exportAuditEvents: vi.fn(async () => 0),
  listApprovals: vi.fn(async () => ({ requests: [] })),
  decideApproval: vi.fn(),
  executeApproval: vi.fn(),
  cancelApproval: vi.fn(),
  defineFlow: vi.fn(),
  listCredentials: vi.fn(async () => ({ credentials: [] })),
  createCredential: vi.fn(),
  setCredentialStatus: vi.fn(),
  listAgents: vi.fn(async () => ({ agents: [] })),
  createAgent: vi.fn(),
  transitionAgent: vi.fn(),
  agentEvents: vi.fn(async () => ({ events: [] })),
  listCandidates: vi.fn(async () => ({ candidates: [] })),
  decideCandidate: vi.fn(),
  listRules: vi.fn(async () => ({ rules: [] })),
  createRule: vi.fn(),
  toggleRule: vi.fn(),
  deleteRule: vi.fn(),
  fetchManagedSettings: vi.fn(async () => ({
    agent_token_max_ttl: 3600,
    delegation_max_ttl: 3600,
    configured: false,
  })),
  fetchNotifications: vi.fn(async () => ({ notifications: [], unread: 0 })),
  markNotificationRead: vi.fn(),
  putManagedSettings: vi.fn(),
  listAgentTokens: vi.fn(async () => ({ tokens: [] })),
  issueAgentToken: vi.fn(),
  revokeAgentToken: vi.fn(),
  listDelegations: vi.fn(async () => ({ delegations: [] })),
  grantDelegation: vi.fn(),
  revokeDelegation: vi.fn(),  listModels: vi.fn(async () => ({ models: [] })),
  createModel: vi.fn(),
  updateModel: vi.fn(),
  setModelStatus: vi.fn(),
  listContextSources: vi.fn(async () => ({ sources: [] })),
  createContextSource: vi.fn(),
  updateContextSource: vi.fn(),
  setContextSourceStatus: vi.fn(),
  listKbDocuments: vi.fn(async () => ({ source_id: "", source_name: "", documents: [] })),
  addKbDocument: vi.fn(),
  deleteKbDocument: vi.fn(),
  reindexContextSource: vi.fn(),
  importKbDocument: vi.fn(),
  previewKbDocument: vi.fn(),
  reindexKbDocument: vi.fn(),
  importKbDocumentBatch: vi.fn(),
  listMcpServers: vi.fn(async () => ({ servers: [] })),
  createMcpServer: vi.fn(),
  updateMcpServer: vi.fn(),
  setMcpServerStatus: vi.fn(),
  listVisibleContextSources: vi.fn(async () => ({ sources: [] })),
  listContextTools: vi.fn(async () => ({ tools: [] })),
  listPresets: vi.fn(async () => ({ presets: [] })),
  createPreset: vi.fn(),
  updatePreset: vi.fn(),
  setPresetStatus: vi.fn(),
  assignPreset: vi.fn(),
  unassignPreset: vi.fn(),
  getMyPreset: vi.fn(async () => ({ preset: null, resolved_from: null })),
  listSkills: vi.fn(async () => ({ skills: [], pending: [] })),
  uploadSkill: vi.fn(),
  setSkillVersion: vi.fn(),
  setSkillStatus: vi.fn(),
  bindSkill: vi.fn(),
  unbindSkill: vi.fn(),
  getMySkills: vi.fn(async () => ({ skills: [] })),
  downloadMySkill: vi.fn(),
  listPats: vi.fn(async () => ({ tokens: [] })),
  createPat: vi.fn(),
  revokePat: vi.fn(),
  listMyCredentials: vi.fn(async () => ({ credentials: [] })),
  createMyCredential: vi.fn(),
  setMyCredentialStatus: vi.fn(),
  getTotpStatus: vi.fn(async () => ({ enabled: false, pending: false })),
  enrollTotp: vi.fn(),
  verifyTotp: vi.fn(),
  disableTotp: vi.fn(),
  getClientVersions: vi.fn(async () => ({
    releases: [],
    policy: { min_supported_version: "" },
    summary: { devices_total: 0, devices_below_min: 0, by_version: [] },
  })),
  createClientRelease: vi.fn(),
  updateClientRelease: vi.fn(),
  setClientReleaseStatus: vi.fn(),
  setClientVersionPolicy: vi.fn(),
  getServiceAccounts: vi.fn(async () => ({ accounts: [] })),
  createServiceAccount: vi.fn(),
  updateServiceAccount: vi.fn(),
  setServiceAccountStatus: vi.fn(),
  createServiceToken: vi.fn(),
  revokeServiceToken: vi.fn(),
  getPublicOpenApi: vi.fn(async () => ({
    openapi: "3.1.0",
    info: { title: "LingGenAI Enterprise Server — External API", version: "0.13.0" },
    paths: {},
  })),
  listResourceGrants: vi.fn(async () => ({ resource_type: "", resource_id: "", grants: [] })),
  createResourceGrant: vi.fn(),
  revokeResourceGrant: vi.fn(),}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

async function renderAt(path: string) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getToken).mockReturnValue("tok");
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console App authorization", () => {
  it("lets a platform admin review remaining seats and the actual grace deadline", async () => {
    vi.mocked(fetchMe).mockResolvedValue({user_id:"u4",username:"owner",org_id:"org-acme",idp:"local",must_change_password:false,roles:["platform_admin"]});
    vi.mocked(licenseStatus).mockResolvedValueOnce({
      phase:"grace",seats:10,active_users:7,serial_no:null,customer:null,edition:"professional",
      expires_at:"2026-11-01",valid_until:"2026-11-01",grace_until:"2026-11-08",usable:true,detail:"",
    });
    await renderAt("/");
    const main = container.querySelector("main");
    expect(main?.querySelector("h1")?.textContent).toBe("管理概览");
    expect(main?.textContent).toContain("剩余 3 席");
    expect(main?.textContent).toContain("2026-11-08");
    expect(main?.querySelector('a[href="/license"]')).not.toBeNull();
  });

  it("keeps overview links usable when one source fails and never requests a platform license as org admin", async () => {
    vi.mocked(fetchMe).mockResolvedValue({user_id:"u5",username:"manager",org_id:"org-acme",idp:"local",must_change_password:false,roles:["org_admin"]});
    vi.mocked(listUsers).mockRejectedValueOnce(new Error("用户查询失败"));
    await renderAt("/home");
    expect(licenseStatus).not.toHaveBeenCalled();
    expect(container.querySelector('[role="alert"]')?.textContent).toBe("用户查询失败");
    expect(container.querySelector('main a[href="/users"] b')?.textContent).toBe("—");
    expect(container.querySelector('main a[href="/orgs"] b')?.textContent).toBe("0");
    expect(container.querySelector('a[href="/license"]')).toBeNull();
  });

  it("lands auditors on the audit view without fetching management counts", async () => {
    vi.mocked(fetchMe).mockResolvedValue({user_id:"u6",username:"reviewer",org_id:"org-acme",idp:"local",must_change_password:false,roles:["auditor"]});
    await renderAt("/");
    expect(container.querySelector("h1")?.textContent).toBe("审计日志");
    expect(listUsers).not.toHaveBeenCalled();
    expect(licenseStatus).not.toHaveBeenCalled();
  });

  it("plain user sees no admin nav and gets a 403 page on /users", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u1",
      username: "alice",
      org_id: "org-acme",
      idp: "local",
      roles: ["user"],
      must_change_password: false,
    });
    await renderAt("/users");

    expect(container.textContent).toContain("无访问权限");
    expect(container.querySelector("nav")?.textContent ?? "").not.toContain("用户与团队");
    expect(container.textContent).toContain("alice");
  });

  it("lands a plain user on 个人接入 and shows a freshly issued PAT exactly once", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u1",
      username: "alice",
      org_id: "org-acme",
      idp: "local",
      roles: ["user"],
      must_change_password: false,
    });
    vi.mocked(createPat).mockResolvedValueOnce({
      id: "pat_1",
      token: "eap_pat_demo-value",
      name: "laptop-agent",
      scopes: ["agent.use"],
      expires_at: "2027-03-27T00:00:00+00:00",
    });
    await renderAt("/");

    expect(container.querySelector("h1")?.textContent).toBe("个人接入");
    expect(container.querySelector('a[href="/access"]')).not.toBeNull();

    const nameInput = container.querySelector<HTMLInputElement>("form input");
    expect(nameInput).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )?.set;
    await act(async () => {
      setter?.call(nameInput, "laptop-agent");
      nameInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      container
        .querySelector("form")
        ?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });

    expect(createPat).toHaveBeenCalledWith({ name: "laptop-agent", expires_in_days: 90 });
    expect(container.querySelector('[data-testid="issued-pat"]')?.textContent).toBe(
      "eap_pat_demo-value",
    );
  });

  it("org_admin sees management nav but not the platform-only License entry", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u2",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    await renderAt("/users");

    const nav = container.querySelector("nav")?.textContent ?? "";
    expect(nav).toContain("用户与团队");
    expect(nav).toContain("配额策略");
    expect(nav).not.toContain("软件许可");
    expect(container.textContent).not.toContain("无访问权限");
  });

  it("shows pending-approval and unread badges, hidden at zero (W34)", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u2",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      must_change_password: false,
      roles: ["org_admin"],
    });
    vi.mocked(listApprovals).mockResolvedValue({
      requests: [
        { id: "a1", status: "pending" },
        { id: "a2", status: "pending" },
        { id: "a3", status: "approved" },
      ] as ApprovalItem[],
    });
    vi.mocked(fetchNotifications).mockResolvedValue({ notifications: [], unread: 0 });
    await renderAt("/users");
    expect(
      container.querySelector('[data-testid="nav-approvals-badge"]')?.textContent,
    ).toBe("2");
    expect(container.querySelector('[data-testid="nav-notifications-badge"]')).toBeNull();
  });

  it("org_admin can open the agents roster and candidate review pages", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u4",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      must_change_password: false,
      roles: ["org_admin"],
    });
    await renderAt("/agents");
    const nav = container.querySelector("nav")?.textContent ?? "";
    expect(nav).toContain("智能体花名册");
    expect(nav).toContain("上下文候选");
    expect(container.textContent).not.toContain("无访问权限");
  });

  it("org_admin sees the notifications inbox; the auditor does not", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u7",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      must_change_password: false,
      roles: ["org_admin"],
    });
    await renderAt("/notifications");
    expect(container.querySelector("nav")?.textContent).toContain("治理通知");
    expect(container.textContent).not.toContain("无访问权限");

    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u8",
      username: "audit",
      org_id: "org-acme",
      idp: "local",
      must_change_password: false,
      roles: ["auditor"],
    });
    await renderAt("/notifications");
    expect(container.textContent).toContain("无访问权限");
  });

  it("org_admin sees the policy page; a plain user does not", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u5",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      must_change_password: false,
      roles: ["org_admin"],
    });
    await renderAt("/policy");
    const nav = container.querySelector("nav")?.textContent ?? "";
    expect(nav).toContain("策略规则");
    expect(container.textContent).toContain("策略规则");
    expect(container.textContent).not.toContain("无访问权限");

    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u6",
      username: "alice",
      org_id: "org-acme",
      idp: "local",
      must_change_password: false,
      roles: ["user"],
    });
    await renderAt("/policy");
    expect(container.textContent).toContain("无访问权限");
  });

  it("auditor visiting /users is refused even though /audit is available", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u3",
      username: "aud",
      org_id: "org-acme",
      idp: "local",
      roles: ["auditor"],
      must_change_password: false,
    });
    await renderAt("/users");
    expect(container.textContent).toContain("无访问权限");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("审计日志");
  });

  it("forces the initial password rotation before any console page renders", async () => {
    vi.mocked(fetchMe)
      .mockResolvedValueOnce({
        user_id: "u7",
        username: "admin",
        org_id: "org-acme",
        idp: "local",
        roles: ["platform_admin"],
        must_change_password: true,
      } as never)
      .mockResolvedValue({
        user_id: "u7",
        username: "admin",
        org_id: "org-acme",
        idp: "local",
        roles: ["platform_admin"],
        must_change_password: false,
      } as never);
    vi.mocked(changePassword).mockResolvedValueOnce({ changed: true } as never);

    await renderAt("/users");

    // The console shell is withheld: rotation gate instead of any nav or page.
    expect(container.querySelector("h1")?.textContent).toBe("修改初始密码");
    expect(container.textContent).toContain("admin");
    expect(container.querySelector("nav")).toBeNull();

    const setNativeValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>("form input"));
    setNativeValue(inputs[0], "boot-value");
    setNativeValue(inputs[1], "rotated-strong-value");
    setNativeValue(inputs[2], "rotated-strong-value");

    await act(async () => {
      container
        .querySelector("form")
        ?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });

    expect(changePassword).toHaveBeenCalledWith(
      "boot-value",
      "rotated-strong-value",
    );
    expect(container.querySelector("nav")).not.toBeNull();
    expect(container.querySelector("h1")?.textContent).toBe("用户与团队");
  });

  it("org_admin sees the model catalog nav entry and page from the control plane", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u8",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(listModels).mockResolvedValueOnce({
      models: [
        {
          id: "model_1",
          name: "deepseek-chat",
          display_name: "DeepSeek Chat",
          provider: "deepseek",
          upstream_url: "https://llm.example.com/v1/chat/completions",
          upstream_model: "deepseek-upstream",
          status: "active",
          kind: "chat",
          visible_roles: ["builtin:user"],
          input_price_per_1k: 0.002,
          output_price_per_1k: 0.008,
        },
      ],
    });
    await renderAt("/models");
    expect(container.querySelector("h1")?.textContent).toBe("模型目录");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("模型目录");
    expect(container.textContent).toContain("deepseek-chat");
    expect(container.textContent).toContain("deepseek-upstream");
    expect(container.textContent).toContain("builtin:user");
    expect(container.textContent).toContain("类型");
  });

  it("lets an org admin register a context source on the 上下文服务 page", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u9",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(listContextSources).mockResolvedValueOnce({
      sources: [
        {
          id: "src_1",
          name: "产品文档库",
          kind: "http",
          endpoint_url: "https://kb.example.com/retrieve",
          document_count: 0,
          has_secret: true,
          key_hint: "9876",
          options: {},
          visible_roles: [],
          status: "active",
          use_count: 2,
          last_used_at: null,
          created_at: "2026-12-27T00:00:00+00:00",
        },
      ],
    });
    await renderAt("/context");
    expect(container.querySelector("h1")?.textContent).toBe("上下文服务");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("上下文服务");
    expect(container.textContent).toContain("产品文档库");
    expect(container.textContent).toContain("https://kb.example.com/retrieve");
    expect(container.textContent).toContain("全组织");

    const setNativeValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };
    const form = container.querySelector("form");
    const inputs = Array.from(form?.querySelectorAll<HTMLInputElement>("input") ?? []);
    setNativeValue(inputs[0], "工艺知识库");
    setNativeValue(inputs[1], "https://kb2.example.com/retrieve");
    await act(async () => {
      form?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(createContextSource).toHaveBeenCalledWith({
      name: "工艺知识库",
      kind: "http",
      endpoint_url: "https://kb2.example.com/retrieve",
      secret: undefined,
      options: undefined,
      visible_roles: undefined,
    });
  });

  it("shows the preset library with assignments on the 预设模板 page", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u10",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(listPresets).mockResolvedValueOnce({
      presets: [
        {
          id: "preset_1",
          name: "产线助手",
          description: "面向产线员工的默认助理",
          system_prompt: "你是产线助手",
          model: "deepseek-chat",
          skills: ["mes-sop"],
          tools: ["terminal"],
          context_sources: ["src_9"],
          mcp_servers: ["mcp_7"],
          quota_policy_id: "quota_1",
          status: "active",
          created_at: "2026-12-27T00:00:00+00:00",
          updated_at: "2026-12-27T00:00:00+00:00",
          assignments: [
            {
              target_type: "team",
              target_id: "team_1",
              target_label: "plant",
              assigned_at: "2026-12-27T00:00:00+00:00",
            },
          ],
        },
      ],
    });
    await renderAt("/presets");
    expect(container.querySelector("h1")?.textContent).toBe("预设模板");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("预设模板");
    expect(container.textContent).toContain("产线助手");
    expect(container.textContent).toContain("deepseek-chat");
    expect(container.textContent).toContain("mes-sop");
    expect(container.textContent).toContain("src_9");
    expect(container.textContent).toContain("mcp_7");
    expect(container.textContent).toContain("plant");
    expect(container.textContent).toContain("解绑");
  });

  it("shows the skill library with versions and bindings on the 技能包 page", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u10",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(listSkills).mockResolvedValueOnce({
      skills: [
        {
          id: "skill_1",
          name: "mes-sop",
          description: "MES SOP 查询与报工指引。",
          status: "active",
          current_version: {
            id: "skillver_2",
            version: "2.0.0",
            sha256: "b".repeat(64),
            size_bytes: 4096,
            file_count: 3,
            created_at: "2026-12-27T00:00:00+00:00",
            is_current: true,
          },
          versions: [
            {
              id: "skillver_2",
              version: "2.0.0",
              sha256: "b".repeat(64),
              size_bytes: 4096,
              file_count: 3,
              created_at: "2026-12-27T00:00:00+00:00",
              is_current: true,
            },
            {
              id: "skillver_1",
              version: "1.0.0",
              sha256: "a".repeat(64),
              size_bytes: 3000,
              file_count: 2,
              created_at: "2026-12-26T00:00:00+00:00",
              is_current: false,
            },
          ],
          bindings: {
            presets: [{ id: "preset_1", name: "产线助手" }],
            users: [{ id: "user_9", username: "alice" }],
          },
          created_at: "2026-12-26T00:00:00+00:00",
          updated_at: "2026-12-27T00:00:00+00:00",
        },
      ],
      pending: ["ghost-skill"],
    });
    await renderAt("/skills");
    expect(container.querySelector("h1")?.textContent).toBe("技能包");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("技能包");
    expect(container.textContent).toContain("mes-sop");
    expect(container.textContent).toContain("2.0.0");
    expect(container.textContent).toContain("产线助手");
    expect(container.textContent).toContain("alice");
    expect(container.textContent).toContain("ghost-skill");
    expect(container.textContent).toContain("设为当前");
  });

  it("offers enterprise directory login and posts to the LDAP endpoint", async () => {
    vi.mocked(getToken).mockReturnValue("");
    const { fetchAuthMethods, loginLdap: ldapLogin } = await import("@/lib/api");
    vi.mocked(fetchAuthMethods).mockResolvedValueOnce({
      local_login_enabled: true,
      ldap: true,
      oidc: false,
      ldap_default_org: "Acme",
    });
    vi.mocked(ldapLogin).mockResolvedValueOnce({ token: "tok" });
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u1",
      username: "zhang",
      org_id: "org-acme",
      idp: "ldap",
      roles: ["user"],
      must_change_password: false,
    });
    await renderAt("/login");
    expect(container.querySelector("h1")?.textContent).toBe("登录管理台");
    const modes = Array.from(container.querySelectorAll("button")).filter((b) =>
      (b.textContent ?? "").includes("企业目录"),
    );
    expect(modes.length).toBe(1);
    await act(async () => {
      modes[0].dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(
      container.querySelector<HTMLInputElement>("form input")?.placeholder,
    ).toContain("留空使用默认组织：Acme");

    const setNativeValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>("form input"));
    setNativeValue(inputs[1], "zhang");
    setNativeValue(inputs[2], "zhang-pw");
    setNativeValue(inputs[3], "123456");
    await act(async () => {
      container
        .querySelector("form")
        ?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(ldapLogin).toHaveBeenCalledWith("", "zhang", "zhang-pw", "123456");
  });

  it("enrolls TOTP from the 个人接入 page and confirms with a code", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u2",
      username: "alice",
      org_id: "org-acme",
      idp: "local",
      roles: ["user"],
      must_change_password: false,
    });
    vi.mocked(api.enrollTotp).mockResolvedValueOnce({
      secret: "JBSWY3DPEHPK3PXP",
      otpauth_uri: "otpauth://totp/LingGen%3Aalice?secret=JBSWY3DPEHPK3PXP&issuer=LingGen",
      issuer: "LingGen",
      account: "alice",
    });
    vi.mocked(api.verifyTotp).mockResolvedValueOnce({ enabled: true });
    await renderAt("/access");
    expect(container.textContent).toContain("两步验证（TOTP）");
    const enrollBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      (b.textContent ?? "").includes("生成密钥"),
    );
    expect(enrollBtn).toBeTruthy();
    await act(async () => {
      enrollBtn?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.textContent).toContain("JBSWY3DPEHPK3PXP");
    expect(container.textContent).toContain("otpauth://totp/");

    const setNativeValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };
    const codeInput = Array.from(container.querySelectorAll<HTMLInputElement>("input")).find(
      (el) => (el.placeholder ?? "").includes("6 位动态码"),
    );
    expect(codeInput).toBeTruthy();
    if (codeInput) setNativeValue(codeInput, "654321");
    const confirmBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      (b.textContent ?? "").includes("确认启用"),
    );
    await act(async () => {
      confirmBtn?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.verifyTotp).toHaveBeenCalledWith("654321");
  });

  it("shows the client version dashboard and activates a drafted release", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u3",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(api.getClientVersions).mockResolvedValueOnce({
      releases: [
        {
          id: "rel_1",
          version: "0.3.1",
          status: "draft",
          canary_percent: 0,
          notes: "修复已知问题",
          download_url: "https://dl.example.com/0.3.1.dmg",
          sha256: "a".repeat(64),
          created_at: "2026-12-27T00:00:00+00:00",
          updated_at: "2026-12-27T00:00:00+00:00",
        },
      ],
      policy: { min_supported_version: "0.2.0" },
      summary: {
        devices_total: 3,
        devices_below_min: 1,
        by_version: [
          { version: "0.2.0", count: 1, below_min: true },
          { version: "0.3.0", count: 2, below_min: false },
        ],
      },
    });
    vi.mocked(api.setClientReleaseStatus).mockResolvedValueOnce({
      release: {
        id: "rel_1",
        version: "0.3.1",
        status: "active",
        canary_percent: 0,
        notes: "修复已知问题",
        download_url: "https://dl.example.com/0.3.1.dmg",
        sha256: "a".repeat(64),
        created_at: "2026-12-27T00:00:00+00:00",
        updated_at: "2026-12-27T00:00:00+00:00",
      },
      demoted: [],
    });
    await renderAt("/client-versions");
    expect(container.querySelector("h1")?.textContent).toBe("客户端版本");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("客户端版本");
    expect(container.textContent).toContain("低于最低支持版本 1 台");
    expect(container.textContent).toContain("0.3.1");
    expect(container.textContent).toContain("草稿");
    expect(container.textContent).toContain("0.2.0");

    const activate = Array.from(container.querySelectorAll("button")).find((b) =>
      (b.textContent ?? "").includes("设为正式版"),
    );
    expect(activate).toBeTruthy();
    await act(async () => {
      activate?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.setClientReleaseStatus).toHaveBeenCalledWith("rel_1", {
      status: "active",
      canary_percent: undefined,
    });
  });

  it("shows the service accounts page and reveals a freshly issued service token once", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u3",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(api.getServiceAccounts).mockResolvedValueOnce({
      accounts: [
        {
          id: "sa_1",
          name: "ci-bot",
          description: "CI 集成",
          status: "active",
          roles: [{ id: "builtin:user", name: "user" }],
          tokens: [
            {
              id: "stk_1",
              name: "ci",
              scopes: ["agent.use"],
              expires_at: "2027-03-27T00:00:00+00:00",
              last_used_at: null,
              created_at: "2026-12-27T00:00:00+00:00",
              status: "active",
            },
          ],
          last_used_at: null,
          created_at: "2026-12-27T00:00:00+00:00",
        },
      ],
    });
    vi.mocked(api.createServiceToken).mockResolvedValueOnce({
      token_id: "stk_2",
      token: "eap_svc_demo-token-once",
      name: "nightly",
      scopes: ["agent.use"],
      expires_at: "2027-03-27T00:00:00+00:00",
    });
    await renderAt("/service-accounts");
    expect(container.querySelector("h1")?.textContent).toBe("服务账号");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("服务账号");
    expect(container.textContent).toContain("ci-bot");
    expect(container.textContent).toContain("CI 集成");
    expect(container.textContent).toContain("有效");

    const tokenInput = container.querySelector<HTMLInputElement>('input[placeholder="如 sync-nightly"]');
    expect(tokenInput).toBeTruthy();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
    await act(async () => {
      setter?.call(tokenInput, "nightly");
      tokenInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      tokenInput?.closest("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.createServiceToken).toHaveBeenCalledWith("sa_1", {
      name: "nightly",
      expires_in_days: 90,
      scopes: ["agent.use"],
    });
    expect(container.textContent).toContain("只显示这一次");
    expect(container.textContent).toContain("eap_svc_demo-token-once");
  });

  it("renders the external API document on the 对外 API page", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u2",
      username: "alice",
      org_id: "org-acme",
      idp: "local",
      roles: ["user"],
      must_change_password: false,
    });
    vi.mocked(api.getPublicOpenApi).mockResolvedValueOnce({
      openapi: "3.1.0",
      info: { title: "LingGenAI Enterprise Server — External API", version: "0.13.0" },
      paths: {
        "/v1/models": { get: { summary: "列出可用模型", tags: ["模型网关"] } },
        "/mcp": { post: { summary: "平台 MCP Server（JSON-RPC 2.0 over HTTP）", tags: ["MCP 端点"] } },
      },
    });
    await renderAt("/developer");
    expect(container.querySelector("h1")?.textContent).toBe("对外 API");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("对外 API");
    expect(container.textContent).toContain("共 2 个端点");
    expect(container.textContent).toContain("/v1/models");
    expect(container.textContent).toContain("列出可用模型");
    expect(container.textContent).toContain("模型网关");
    expect(
      container.querySelector('a[href="https://cp.example.com/public-api/openapi.json"]'),
    ).toBeTruthy();
  });

  it("loads, grants and revokes resource-level authorization on the 资源授权 page", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u1",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    const grant = {
      id: "rg_1",
      principal_type: "user",
      principal_id: "u_2",
      principal_label: "alice",
      level: "access",
      granted_by: "u1",
      created_at: "2026-12-20T00:00:00+00:00",
      expires_at: null,
      expired: false,
    };
    vi.mocked(api.listResourceGrants).mockResolvedValueOnce({
      resource_type: "context_source",
      resource_id: "src_1",
      grants: [grant],
    });
    vi.mocked(api.listResourceGrants).mockResolvedValue({
      resource_type: "context_source",
      resource_id: "src_1",
      grants: [grant],
    });
    vi.mocked(api.createResourceGrant).mockResolvedValueOnce({ grant_id: "rg_2", grant: null });
    vi.mocked(api.revokeResourceGrant).mockResolvedValueOnce({
      resource_type: "context_source",
      resource_id: "src_1",
      revoked: true,
    });
    await renderAt("/resource-grants");
    expect(container.querySelector("h1")?.textContent).toBe("资源授权");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("资源授权");

    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
    const resourceInput = container.querySelector<HTMLInputElement>(
      'input[placeholder="如 src_… / model_… / preset id"]',
    );
    expect(resourceInput).toBeTruthy();
    await act(async () => {
      setter?.call(resourceInput, "src_1");
      resourceInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      resourceInput?.closest("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.listResourceGrants).toHaveBeenCalledWith("context_source", "src_1");
    expect(container.textContent).toContain("alice");
    expect(container.textContent).toContain("访问（access）");

    const principalInput = container.querySelector<HTMLInputElement>(
      'input[placeholder="用户 id 或团队 id"]',
    );
    expect(principalInput).toBeTruthy();
    await act(async () => {
      setter?.call(principalInput, "u_2");
      principalInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      principalInput?.closest("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.createResourceGrant).toHaveBeenCalledWith({
      resource_type: "context_source",
      resource_id: "src_1",
      principal_type: "user",
      principal_id: "u_2",
      level: "access",
    });

    const revoke = Array.from(container.querySelectorAll("button")).find((b) =>
      (b.textContent ?? "").includes("撤销"),
    );
    expect(revoke).toBeTruthy();
    await act(async () => {
      revoke?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.revokeResourceGrant).toHaveBeenCalledWith({
      resource_type: "context_source",
      resource_id: "src_1",
      principal_type: "user",
      principal_id: "u_2",
    });
  });

  it("grants a model inline with an expiry window from the 模型目录 page", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u12",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(listModels).mockResolvedValueOnce({
      models: [
        {
          id: "model_1",
          name: "deepseek-chat",
          display_name: "DeepSeek Chat",
          provider: "deepseek",
          upstream_url: "https://llm.example.com/v1/chat/completions",
          upstream_model: "deepseek-upstream",
          status: "active",
          kind: "chat",
          visible_roles: ["builtin:user"],
          input_price_per_1k: null,
          output_price_per_1k: null,
        },
      ],
    });
    vi.mocked(api.listResourceGrants).mockResolvedValue({
      resource_type: "model",
      resource_id: "model_1",
      grants: [
        {
          id: "rg_a",
          principal_type: "user",
          principal_id: "u_2",
          principal_label: "alice",
          level: "access",
          granted_by: "u12",
          created_at: "2026-12-20T00:00:00+00:00",
          expires_at: "2027-01-31T10:00:00Z",
          expired: false,
        },
        {
          id: "rg_b",
          principal_type: "team",
          principal_id: "team_1",
          principal_label: "plant",
          level: "manage",
          granted_by: "u12",
          created_at: "2026-12-20T00:00:00+00:00",
          expires_at: "2000-01-01T00:00:00Z",
          expired: true,
        },
      ],
    });
    vi.mocked(api.createResourceGrant).mockResolvedValueOnce({ grant_id: "rg_c", grant: null });
    await renderAt("/models");

    const grantButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "授权",
    );
    expect(grantButton).toBeTruthy();
    await act(async () => {
      grantButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });

    expect(api.listResourceGrants).toHaveBeenCalledWith("model", "model_1");
    expect(container.textContent).toContain("alice");
    expect(container.textContent).toContain("2027-01-31 10:00:00 UTC");
    expect(container.textContent).toContain("2000-01-01 00:00:00 UTC（已过期）");
    expect(container.textContent).toContain("管理（manage）");

    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
    const principalInput = container.querySelector<HTMLInputElement>(
      'input[placeholder="用户 id 或团队 id"]',
    );
    const expiryInput = container.querySelector<HTMLInputElement>(
      'input[placeholder="如 2027-06-30T18:00:00+08:00"]',
    );
    expect(principalInput).toBeTruthy();
    expect(expiryInput).toBeTruthy();
    await act(async () => {
      setter?.call(principalInput, "u_3");
      principalInput?.dispatchEvent(new Event("input", { bubbles: true }));
      setter?.call(expiryInput, "2027-06-30T18:00:00+08:00");
      expiryInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      expiryInput?.closest("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.createResourceGrant).toHaveBeenCalledWith({
      resource_type: "model",
      resource_id: "model_1",
      principal_type: "user",
      principal_id: "u_3",
      level: "access",
      expires_at: "2027-06-30T18:00:00+08:00",
    });
  });

  it("manages builtin knowledge base documents on the 上下文服务 page", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u11",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(api.listContextSources).mockResolvedValueOnce({
      sources: [
        {
          id: "src_kb",
          name: "工艺知识库",
          kind: "builtin",
          endpoint_url: "",
          document_count: 1,
          has_secret: false,
          key_hint: "",
          options: {},
          visible_roles: [],
          status: "active",
          use_count: 0,
          last_used_at: null,
          created_at: "2026-12-27T00:00:00+00:00",
        },
      ],
    });
    vi.mocked(api.listKbDocuments).mockResolvedValue({
      source_id: "src_kb",
      source_name: "工艺知识库",
      documents: [
        {
          id: "doc_1",
          source_id: "src_kb",
          title: "首件检验规程",
          char_count: 640,
          chunk_count: 2,
          created_by: "u1",
          created_at: "2026-12-27T00:00:00+00:00",
          updated_at: "2026-12-27T00:00:00+00:00",
          semantic_chunks: 2,
        },
      ],
    });
    vi.mocked(api.addKbDocument).mockResolvedValueOnce({
      document_id: "doc_2",
      title: "包装作业指导书",
      chunk_count: 1,
      replaced: false,
      semantic_chunks: 1,
      semantic_dim: 3,
      semantic_model: "emb-small",
      semantic_error: null,
    });
    vi.mocked(api.reindexContextSource).mockResolvedValueOnce({
      source_id: "src_kb",
      chunks: 2,
      semantic_chunks: 2,
      semantic_dim: 3,
      semantic_model: "emb-small",
    });
    vi.mocked(api.deleteKbDocument).mockResolvedValueOnce({
      source_id: "src_kb",
      document_id: "doc_1",
      deleted: true,
    });
    await renderAt("/context");
    expect(container.textContent).toContain("工艺知识库");
    expect(container.textContent).toContain("内置 · 1 篇文档");

    const docButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "文档",
    );
    await act(async () => {
      docButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.listKbDocuments).toHaveBeenCalledWith("src_kb");
    expect(container.textContent).toContain("内置知识库文档 · 工艺知识库");
    expect(container.textContent).toContain("首件检验规程");

    const titleInput = container.querySelector<HTMLInputElement>(
      'input[placeholder="如 首件检验规程"]',
    );
    const textArea = container.querySelector<HTMLTextAreaElement>(
      'textarea[placeholder="粘贴文档正文（最多 200000 字）"]',
    );
    const inputSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )?.set;
    const areaSetter = Object.getOwnPropertyDescriptor(
      window.HTMLTextAreaElement.prototype,
      "value",
    )?.set;
    await act(async () => {
      inputSetter?.call(titleInput, "包装作业指导书");
      titleInput?.dispatchEvent(new Event("input", { bubbles: true }));
      areaSetter?.call(textArea, "包装作业指导书：产品装入防静电袋。");
      textArea?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      textArea?.closest("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.addKbDocument).toHaveBeenCalledWith("src_kb", {
      title: "包装作业指导书",
      text: "包装作业指导书：产品装入防静电袋。",
    });
    expect(container.textContent).toContain("语义向量 1 条（emb-small，3 维）");
    expect(container.textContent).toContain("2/2");

    const reindexButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "重建语义索引",
    );
    await act(async () => {
      reindexButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.reindexContextSource).toHaveBeenCalledWith("src_kb");
    expect(container.textContent).toContain("语义索引已重建：2/2 个分块，模型 emb-small，3 维");

    vi.mocked(api.importKbDocument).mockResolvedValueOnce({
      document_id: "doc_3",
      title: "notes",
      filename: "notes.txt",
      format: "txt",
      char_count: 11,
      chunk_count: 1,
      replaced: false,
      semantic_chunks: 0,
      semantic_dim: 0,
      semantic_model: null,
      semantic_error: null,
    });
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const upload = new File(["hello world"], "notes.txt", { type: "text/plain" });
    Object.defineProperty(fileInput, "files", { value: [upload], configurable: true });
    await act(async () => {
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(api.importKbDocument).toHaveBeenCalledWith("src_kb", {
      filename: "notes.txt",
      content_base64: "aGVsbG8gd29ybGQ=",
    });
    expect(container.textContent).toContain("notes.txt（txt）已导入为「notes」：11 字 / 1 个分块");

    const deleteButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "删除",
    );
    await act(async () => {
      deleteButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.deleteKbDocument).toHaveBeenCalledWith("src_kb", "doc_1");
  });

  it("previews documents page by page, batch-imports files and reindexes one document", async () => {
    const api = await import("@/lib/api");
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u13",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
      must_change_password: false,
    });
    vi.mocked(api.listContextSources).mockResolvedValueOnce({
      sources: [
        {
          id: "src_kb",
          name: "工艺知识库",
          kind: "builtin",
          endpoint_url: "",
          document_count: 1,
          has_secret: false,
          key_hint: "",
          options: {},
          visible_roles: [],
          status: "active",
          use_count: 0,
          last_used_at: null,
          created_at: "2026-12-27T00:00:00+00:00",
        },
      ],
    });
    vi.mocked(api.listKbDocuments).mockResolvedValue({
      source_id: "src_kb",
      source_name: "工艺知识库",
      documents: [
        {
          id: "doc_1",
          source_id: "src_kb",
          title: "首件检验规程",
          char_count: 100,
          chunk_count: 1,
          created_by: "u1",
          created_at: "2026-12-27T00:00:00+00:00",
          updated_at: "2026-12-27T00:00:00+00:00",
          semantic_chunks: 0,
        },
      ],
    });
    const previewFixture = (offset: number, text: string, hasMore: boolean) => ({
      id: "doc_1",
      source_id: "src_kb",
      title: "首件检验规程",
      char_count: 100,
      chunk_count: 1,
      created_by: "u1",
      created_at: "2026-12-27T00:00:00+00:00",
      updated_at: "2026-12-27T00:00:00+00:00",
      semantic_chunks: 0,
      offset,
      limit: 50,
      total_chars: 100,
      text,
      has_more: hasMore,
      next_offset: hasMore ? offset + 50 : null,
    });
    vi.mocked(api.previewKbDocument)
      .mockResolvedValueOnce(previewFixture(0, "第一页正文", true))
      .mockResolvedValueOnce(previewFixture(50, "第二页正文", false));
    vi.mocked(api.reindexKbDocument).mockResolvedValueOnce({
      source_id: "src_kb",
      document_id: "doc_1",
      chunks: 1,
      semantic_chunks: 1,
      semantic_dim: 3,
      semantic_model: "emb-small",
    });
    vi.mocked(api.importKbDocumentBatch).mockResolvedValueOnce({
      source_id: "src_kb",
      total: 2,
      succeeded: 1,
      failed: 1,
      results: [
        {
          ok: true,
          filename: "a.txt",
          document_id: "doc_2",
          title: "a",
          format: "txt",
          char_count: 5,
          chunk_count: 1,
          replaced: false,
          semantic_chunks: 0,
          semantic_dim: 0,
          semantic_model: null,
          semantic_error: null,
        },
        {
          ok: false,
          filename: "b.pdf",
          error: "unsupported document format .pdf (supported: .docx, .md, .markdown, .txt)",
        },
      ],
    });

    await renderAt("/context");
    const docButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "文档",
    );
    await act(async () => {
      docButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });

    const previewButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "预览",
    );
    await act(async () => {
      previewButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.previewKbDocument).toHaveBeenCalledWith("src_kb", "doc_1", 0);
    expect(container.textContent).toContain("文档预览 · 首件检验规程");
    expect(container.textContent).toContain("第一页正文");

    const nextButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "下一页",
    );
    await act(async () => {
      nextButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.previewKbDocument).toHaveBeenLastCalledWith("src_kb", "doc_1", 50);
    expect(container.textContent).toContain("第二页正文");

    const reindexButton = Array.from(container.querySelectorAll("button")).find(
      (b) => (b.textContent ?? "").trim() === "重建语义",
    );
    await act(async () => {
      reindexButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(api.reindexKbDocument).toHaveBeenCalledWith("src_kb", "doc_1");
    expect(container.textContent).toContain(
      "「首件检验规程」语义向量已重建：1/1 个分块，模型 emb-small，3 维",
    );

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const first = new File(["hello"], "a.txt", { type: "text/plain" });
    const second = new File(["%PDF"], "b.pdf", { type: "application/pdf" });
    Object.defineProperty(fileInput, "files", { value: [first, second], configurable: true });
    await act(async () => {
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
    });
    expect(api.importKbDocumentBatch).toHaveBeenCalledWith("src_kb", [
      { filename: "a.txt", content_base64: "aGVsbG8=" },
      { filename: "b.pdf", content_base64: "JVBERg==" },
    ]);
    expect(container.textContent).toContain("批量导入：成功 1 / 2");
    expect(container.textContent).toContain(
      "b.pdf（unsupported document format .pdf (supported: .docx, .md, .markdown, .txt)）",
    );
  });
});
