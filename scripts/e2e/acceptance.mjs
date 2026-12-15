/** LingGenAI 关键路径 E2E（任务 8.1）：真实控制面 + 管理台 + 厂商签发工具。 */
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const ROOT = "/Users/zhoujiarong/Documents/hermes/wspace-semiconductor/develop projects/EAP-enterprise agent platform/base-hermes";
const require = createRequire(`${ROOT}/package.json`);
const { chromium } = require(`${ROOT}/node_modules/.pnpm/playwright@1.65.0/node_modules/playwright`);

const results = [];
const errors = [];
const browser = await chromium.launch({ channel: "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on("pageerror", (error) => errors.push(String(error)));

const shot = (name) => page.screenshot({ path: `${ROOT}/.e2e/${name}.png` });
const step = (name, detail = {}) => results.push({ step: name, ...detail });

try {
  // 1. 登录
  await page.goto("http://localhost:5174/login", { waitUntil: "networkidle" });
  await page.fill('input[placeholder="组织名称，如 Acme"]', "Acme");
  await page.fill('input[autocomplete="username"]', "admin");
  await page.fill('input[type="password"]', "admin123");
  await page.click('button[type="submit"]');
  await page.waitForURL("**/orgs", { timeout: 15000 });
  step("login");

  // 2. 开通用户
  await page.goto("http://localhost:5174/users", { waitUntil: "networkidle" });
  await page.fill('input.input', "bob");
  await page.click('button[type="submit"]');
  await page.waitForSelector("td:text('bob')", { timeout: 10000 });
  step("provision-user bob");

  // 3. 配额策略（user 级，对象=bootstrap admin 用户 ID 由 API 取得）
  const adminId = await page.evaluate(async () => {
    const res = await fetch("http://127.0.0.1:8000/auth/me", {
      headers: { Authorization: `Bearer ${localStorage.getItem("eap-console-token")}` },
    });
    return (await res.json()).user_id;
  });
  await page.goto("http://localhost:5174/quota", { waitUntil: "networkidle" });
  await page.fill('input.input', adminId); // 对象 ID 字段
  await page.fill('input[type="number"] >> nth=0', "1000000");
  await page.click('button[type="submit"]');
  await page.waitForSelector("text=1000000", { timeout: 10000 });
  step("quota-policy", { adminId });

  // 4. 审批流 + 凭证签发（202 → 批准 → 执行）
  await page.goto("http://localhost:5174/approvals", { waitUntil: "networkidle" });
  await page.fill('input.input >> nth=0', "凭证签发");
  await page.selectOption("select >> nth=0", "credential.issue");
  await page.click('button[type="submit"]');
  step("define-flow");

  await page.goto("http://localhost:5174/credentials", { waitUntil: "networkidle" });
  await page.fill('input.input >> nth=1', "primary");
  await page.fill('input[type="password"]', "sk-e2e-demo-0001");
  await page.click('button[type="submit"]');
  await page.waitForSelector("text=已提交签发审批", { timeout: 10000 });
  step("credential-pending");

  await page.goto("http://localhost:5174/approvals", { waitUntil: "networkidle" });
  await page.click("button:text('批准')");
  await page.waitForSelector("text=approved", { timeout: 10000 });
  await page.click("button:text('我的申请')");
  await page.click("button:text('执行')");
  await page.waitForSelector("text=completed", { timeout: 10000 });
  step("credential-approved-executed");

  await page.goto("http://localhost:5174/credentials", { waitUntil: "networkidle" });
  await page.waitForSelector("text=primary", { timeout: 10000 });
  step("credential-in-pool");

  // 5. License 激活
  const licenseText = readFileSync(`${ROOT}/.e2e/demo-license.json`, "utf-8");
  await page.goto("http://localhost:5174/license", { waitUntil: "networkidle" });
  await page.fill("textarea", licenseText);
  await page.click('button[type="submit"]');
  await page.waitForSelector("text=已激活", { timeout: 10000 });
  step("license-activated");
  await shot("acceptance-license");

  // 6. 审计哈希链校验
  await page.goto("http://localhost:5174/audit", { waitUntil: "networkidle" });
  await page.click("button:text('校验哈希链')");
  await page.waitForSelector("text=哈希链完整", { timeout: 10000 });
  step("audit-integrity");

  // 7. 报表查询
  await page.goto("http://localhost:5174/reports", { waitUntil: "networkidle" });
  await page.waitForSelector("table.data", { timeout: 10000 });
  step("reports-render");
  await shot("acceptance-reports");
} catch (error) {
  step("FAILED", { error: String(error) });
  await shot("acceptance-failure").catch(() => {});
}

console.log(JSON.stringify({ results, errors }, null, 1));
await browser.close();
