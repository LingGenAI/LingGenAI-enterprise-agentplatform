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
    const userNav = visibleNav(["user"]);
    expect(userNav.map((entry) => entry.path)).toEqual(["/access", "/developer"]);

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
});
