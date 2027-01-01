/** LingGenAI 关键路径 E2E（任务 8.1）：真实控制面 + 管理台 + 厂商签发工具。 */
import { createRequire } from "node:module";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const require = createRequire(`${ROOT}/package.json`);
const { chromium } = require(`${ROOT}/node_modules/.pnpm/playwright@1.65.0/node_modules/playwright`);

const results = [];
const errors = [];
// 浏览器通道：优先 playwright 自管 chromium（`playwright install chromium`
// 下载的 headless shell）；本机无 Chrome 时不再依赖 Hermes.app Electron
// 内核（其 createBrowserContext 协议不兼容），EAP_E2E_EXECUTABLE 仍可显式指定。
const hasSystemChrome = existsSync(
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
);
const executablePath = process.env.EAP_E2E_EXECUTABLE || undefined;
const browser = await chromium.launch({
  channel: executablePath || !hasSystemChrome ? undefined : process.env.EAP_E2E_CHANNEL || "chrome",
  executablePath,
  headless: true,
});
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

  // 2. 开通用户（bob 带密码：职责分离下的第二审批人）
  await page.goto("http://localhost:5174/users", { waitUntil: "networkidle" });
  await page.fill('input.input', "bob");
  await page.fill('input[type="password"]', "bob-pass-123");
  await page.click('button[type="submit"]');
  await page.waitForSelector("td:text('bob')", { timeout: 10000 });
  step("provision-user bob");

  // bob 升为 org_admin：A1-4 职责分离后申请人（admin）不能自批自己的请求
  await page.evaluate(async () => {
    const token = localStorage.getItem("eap-console-token");
    const users = await (await fetch("http://127.0.0.1:8000/users", {
      headers: { Authorization: `Bearer ${token}` },
    })).json();
    const bob = users.users.find((u) => u.username === "bob");
    const res = await fetch(`http://127.0.0.1:8000/users/${bob.id}/roles`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ role: "org_admin", action: "assign" }),
    });
    if (!res.ok) throw new Error(`role assign failed: ${res.status}`);
  });
  step("bob-becomes-approver");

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

  // 批准人必须是第二个人：bob（org_admin）通过 API 决策，申请人 admin 执行
  await page.evaluate(async () => {
    const adminToken = localStorage.getItem("eap-console-token");
    const login = await fetch("http://127.0.0.1:8000/auth/local/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ org: "Acme", username: "bob", password: "bob-pass-123" }),
    });
    if (!login.ok) throw new Error(`bob login failed: ${login.status}`);
    const bobToken = (await login.json()).token;
    const mine = await (await fetch(
      "http://127.0.0.1:8000/approvals?box=mine&status=pending",
      { headers: { Authorization: `Bearer ${adminToken}` } },
    )).json();
    const decision = await fetch(
      `http://127.0.0.1:8000/approvals/${mine.requests[0].id}/decision`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${bobToken}` },
        body: JSON.stringify({ approved: true }),
      },
    );
    if (!decision.ok) throw new Error(`decision failed: ${decision.status}`);
  });
  await page.goto("http://localhost:5174/approvals", { waitUntil: "networkidle" });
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
