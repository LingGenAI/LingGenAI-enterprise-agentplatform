import { readFileSync, existsSync } from "node:fs";
import { describe, expect, it } from "vitest";

/** PWA manifest 契约：可安装性所需字段与图标资源必须真实存在。 */
describe("PWA manifest", () => {
  const manifestPath = "public/manifest.webmanifest";
  const manifest = JSON.parse(readFileSync(manifestPath, "utf-8"));

  it("declares the branded installable surface in Chinese", () => {
    expect(manifest.name).toContain("LingGenAI");
    expect(manifest.lang).toBe("zh-CN");
    expect(manifest.display).toBe("standalone");
    expect(manifest.start_url).toBeTruthy();
    expect(manifest.theme_color).toMatch(/^#/);
  });

  it("references icon files that actually exist", () => {
    for (const icon of manifest.icons) {
      expect(existsSync(`public/${icon.src}`)).toBe(true);
      expect(icon.sizes).toMatch(/^\d+x\d+$/);
    }
    expect(manifest.icons.length).toBeGreaterThanOrEqual(2);
  });
});
