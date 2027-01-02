import { describe, expect, it } from "vitest";
import { canVisit, hasPermission, isPlatformAdmin, visibleNav } from "./permissions";

describe("console permission model", () => {
  it("unions permissions across roles", () => {
    expect(hasPermission(["user"], "agent.use")).toBe(true);
    expect(hasPermission(["user"], "users.manage")).toBe(false);
    expect(hasPermission(["user", "auditor"], "audit.view")).toBe(true);
    expect(hasPermission([], "agent.use")).toBe(false);
  });

  it("filters navigation by role and platform-only entries", () => {
    // user holds agent.use, so the notifications inbox is its one entry.
    const userNav = visibleNav(["user"]);
    expect(userNav.map((entry) => entry.path)).toEqual(["/access", "/developer", "/notifications"]);
    const auditorNav = visibleNav(["auditor"]);
    expect(auditorNav.map((entry) => entry.path)).toEqual(["/audit"]);

    const orgAdminNav = visibleNav(["org_admin"]);
    expect(orgAdminNav.map((entry) => entry.path)).not.toContain("/license");
    expect(orgAdminNav.map((entry) => entry.path)).toContain("/users");
    expect(canVisit(["org_admin"], "/devices")).toBe(true);
    expect(canVisit(["auditor"], "/devices")).toBe(false);
    expect(hasPermission(["org_admin"], "context.manage")).toBe(true);
    expect(hasPermission(["user"], "context.manage")).toBe(false);
    expect(canVisit(["org_admin"], "/context")).toBe(true);
    expect(hasPermission(["org_admin"], "presets.manage")).toBe(true);
    expect(hasPermission(["user"], "presets.manage")).toBe(false);
    expect(canVisit(["org_admin"], "/presets")).toBe(true);
    expect(hasPermission(["org_admin"], "skills.manage")).toBe(true);
    expect(hasPermission(["user"], "skills.manage")).toBe(false);
    expect(canVisit(["org_admin"], "/skills")).toBe(true);
    expect(hasPermission(["org_admin"], "service_accounts.manage")).toBe(true);
    expect(hasPermission(["user"], "service_accounts.manage")).toBe(false);
    expect(canVisit(["org_admin"], "/service-accounts")).toBe(true);
    expect(canVisit(["user"], "/service-accounts")).toBe(false);
    expect(canVisit(["org_admin"], "/resource-grants")).toBe(true);
    expect(canVisit(["user"], "/resource-grants")).toBe(false);

    const platformNav = visibleNav(["platform_admin"]);
    expect(platformNav.map((entry) => entry.path)).toContain("/license");
  });

  it("denies route visits without the required permission", () => {
    expect(canVisit(["user"], "/users")).toBe(false);
    expect(canVisit(["org_admin"], "/users")).toBe(true);
    expect(canVisit(["org_admin"], "/license")).toBe(false);
    expect(canVisit(["platform_admin"], "/license")).toBe(true);
    expect(canVisit(["user"], "/unknown")).toBe(true);
  });

  it("recognizes platform admins", () => {
    expect(isPlatformAdmin(["platform_admin"])).toBe(true);
    expect(isPlatformAdmin(["org_admin"])).toBe(false);
  });

  it("models the agent/context permissions granted to admins only", () => {
    for (const permission of ["agents.manage", "agents.approve", "context.review"] as const) {
      expect(hasPermission(["org_admin"], permission)).toBe(true);
      expect(hasPermission(["platform_admin"], permission)).toBe(true);
      expect(hasPermission(["user"], permission)).toBe(false);
      expect(hasPermission(["auditor"], permission)).toBe(false);
    }
  });

  it("shows and gates the agents roster and candidate review pages", () => {
    const orgAdminNav = visibleNav(["org_admin"]).map((entry) => entry.path);
    expect(orgAdminNav).toContain("/agents");
    expect(orgAdminNav).toContain("/candidates");
    expect(visibleNav(["auditor"]).map((entry) => entry.path)).not.toContain("/agents");
    expect(visibleNav(["user"]).map((entry) => entry.path)).not.toContain("/candidates");

    expect(canVisit(["org_admin"], "/agents")).toBe(true);
    expect(canVisit(["org_admin"], "/candidates")).toBe(true);
    expect(canVisit(["user"], "/agents")).toBe(false);
    expect(canVisit(["auditor"], "/candidates")).toBe(false);
  });

  it("models policy.manage and gates the policy rules page", () => {
    expect(hasPermission(["org_admin"], "policy.manage")).toBe(true);
    expect(hasPermission(["platform_admin"], "policy.manage")).toBe(true);
    expect(hasPermission(["user"], "policy.manage")).toBe(false);
    expect(hasPermission(["auditor"], "policy.manage")).toBe(false);

    expect(visibleNav(["org_admin"]).map((entry) => entry.path)).toContain("/policy");
    expect(visibleNav(["user"]).map((entry) => entry.path)).not.toContain("/policy");
    expect(canVisit(["org_admin"], "/policy")).toBe(true);
    expect(canVisit(["user"], "/policy")).toBe(false);
  });
});
