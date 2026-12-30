# LingGenAI 企业智能体平台 · 部署

> **企业服务器/云端部署**：生产形态的 `LingGenAI-enterprise-server`（TLS 单入口、slim 镜像、备份与监控）见 **`deploy/server/`**，含独立 README。本目录是本机单管理员演示形态。

## 组成与端口

| 服务 | 默认端口 | 作用 |
|---|---|---|
| `control-plane` | 8000 | 控制面 FastAPI：租户、用户/RBAC、配额、设备、审批、审计、License |
| `console` | 18080 | 管理台：Caddy 托管 `apps/console/dist`，并把 `/api/*` 反向代理到控制面 |
| `web` | 9119 | 用户台（Hermes dashboard） |

`control-plane` 与 `web` 共享 `eap-data` 卷（Hermes 用户状态 + 控制面 SQLite + 厂商公钥）。
`console` 是独立的 React + Vite 应用（`apps/console`），构建产物 `dist/` 不入库，需先构建再挂载给 Caddy。

## 快速开始（Docker Compose）

```bash
# 1. 构建管理台静态资源（Node + pnpm）
pnpm install --frozen-lockfile
pnpm --dir apps/console run build        # 生成 apps/console/dist

# 2. 启动控制面、管理台与用户台
cd deploy
cp .env.example .env                     # 填入凭证加密密钥等
docker compose up -d --build
docker compose ps                        # control-plane 应为 healthy
```

- 管理台：`http://127.0.0.1:18080/login`（`deploy/docker-compose.yml` 默认只绑定本机回环；
  需对外提供时放在反向代理之后，或调整 `console.ports`）
- 控制面健康检查：`curl http://127.0.0.1:8000/health`
- 用户台：`http://<主机>:9119`（Hermes dashboard 会在日志中给出带 token 的启动链接）
- 管理台默认同源调用 `/api/*`，由 `deploy/Caddyfile` 代理到 `control-plane:8000`；
  若把前端单独托管到其他域名，可在构建时设置 `VITE_CONTROL_PLANE_URL` 指向控制面地址。
- 启用用户台企业登录门（品牌化登录页 + 用量页，`web/src/components/EnterpriseGate.tsx`）：
  构建镜像时传 `--build-arg VITE_CONTROL_PLANE_URL=<浏览器可达的控制面地址>`（如
  `http://127.0.0.1:8000`），并在 `.env` 设置 `EAP_ALLOWED_ORIGINS=http://<用户台地址>`
  放行跨源调用。不传该 build-arg 时用户台保持上游 dashboard 原生行为。

## 本地运行（不使用 Docker）

```bash
export STATE="$HOME/.linggen-control"
mkdir -p "$STATE" && chmod 700 "$STATE"

# 终端 1：控制面（serve_local.py 会清掉宿主 HERMES_* 变量，并隔离 HOME/HERMES_HOME）
HOME="$STATE" python3 -I -B deploy/serve_local.py "$STATE"

# 终端 2：管理台 + /api 反向代理（Caddy 状态也写入隔离目录，不写入仓库）
HOME="$STATE" CONSOLE_BIND=127.0.0.1 CONSOLE_PORT=18080 \
  CONSOLE_ROOT="$PWD/apps/console/dist" \
  CONTROL_UPSTREAM="unix//$STATE/api.sock" \
  caddy run --config deploy/Caddyfile --adapter caddyfile
```

首次启动会在 `$STATE` 生成 `control_plane.db`、`pool.key` 和 `initial-admin.txt`（一次性管理员密码，
权限 600）。登录完成后请妥善保管并限制该目录访问；本地管理台地址为 `http://127.0.0.1:18080/login`。
管理台前端校验命令：`pnpm --dir apps/console run typecheck && pnpm --dir apps/console run test && pnpm --dir apps/console run build`。

## 桌面端登录（企业控制面账号）

LingGen Agent 桌面端参照 Nous Hermes 的登录方式：登录入口位于左下角侧栏底部的「登录」行（未登录时显示「登录」，登录后显示当前用户名），点击打开企业控制面登录弹窗，使用控制面中已创建的组织 / 用户名 / 密码（与管理台同一套账号）：

- 默认控制面地址：`http://127.0.0.1:18080/api`（本地管理台 Caddy 的 `/api` 入口）；可在登录弹窗展开「控制面服务器」修改并记住。
- 远程部署时也可以在启动桌面前设置环境变量 `LINGGEN_CONTROL_PLANE_URL`（例如 `https://eap.example.com/api`）。
- 登录成功后会话保存在 `<HERMES_HOME>/enterprise-auth.json`（桌面包默认 `~/.linggen-agent/enterprise-auth.json`，权限 `0600`），由 Electron 主进程持有 token，渲染进程拿不到 token；默认会话 8 小时，临近过期自动调用 `/auth/refresh` 续期；退出登录后该行回到「登录」，会话过期时会重新打开登录弹窗。
- 已登录时点击该行可查看企业账号信息并退出登录；「设置 → 关于 → 企业账号」同样提供账号信息、登录与退出入口。
- 未登录时仍可进入本地工作区（与 Nous Hermes 的免费层/登录模式一致）；控制面不可用时登录弹窗显示错误并可重试。

环境变量（桌面端）：

| 变量 | 说明 |
|---|---|
| `LINGGEN_CONTROL_PLANE_URL` | 默认控制面 API 根地址（含 `/api` 前缀），未设置时为 `http://127.0.0.1:18080/api`；也可在登录页「控制面服务器」中修改 |

## 首次登录（bootstrap）

首次启动且目录为空时自动创建平台超管：

- 组织：`EAP_BOOTSTRAP_ORG`（默认「默认组织」）
- 用户名：`EAP_BOOTSTRAP_ADMIN_USERNAME`（默认 `admin`）
- 密码：设置 `EAP_BOOTSTRAP_ADMIN_PASSWORD`；未设置时**仅在首次启动日志打印一次性密码**：

```bash
docker compose logs control-plane | grep 一次性密码
```

请立即登录并妥善保管；后续启动不会再打印，也不会重复创建。

## 环境变量（deploy/.env）

| 变量 | 必需 | 说明 |
|---|---|---|
| `EAP_CREDENTIAL_ENCRYPTION_KEY` | 是（用凭证池时） | Fernet 密钥，可用 `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` 生成 |
| `EAP_LICENSE_PUBLIC_KEY_PATH` | 否 | 厂商公钥路径，默认 `/opt/data/vendor-public.pem`（把 `issuer-public.pem` 拷入数据卷即可激活 License） |
| `EAP_LOCAL_LOGIN_ENABLED` | 否 | 本地账号密码兜底开关，默认 `true` |
| `EAP_SESSION_TTL_SECONDS` | 否 | 会话有效期，默认 28800（8 小时） |
| `EAP_OIDC_*` | 否 | `ISSUER/CLIENT_ID/CLIENT_SECRET/REDIRECT_URI/AUTHORIZATION_ENDPOINT/TOKEN_ENDPOINT/JWKS_URI`，配置后启用 SSO |
| `EAP_OIDC_ROLE_MAP` | 否 | JSON，如 `{"eng-admins":"org_admin"}`，IdP group → 平台角色 |

## Hermes 侧企业集成

共享卷中的 `/opt/data/config.yaml` 即 Hermes 配置，启用控制面审批（高危命令/插件安装）时写入：

```yaml
enterprise:
  control_plane:
    url: http://control-plane:8000
    token: <用户的控制面会话 token>
security:
  approval:
    transport: enterprise-control-plane   # 启用企业审批 transport（plugins/enterprise-approval）
```

配额代理：`control_plane.quota_proxy.create_proxy_app` 提供独立 quota-proxy 应用，可按需在
compose 中再加一个服务（`command` 指向该应用的 uvicorn 工厂）。代理在转发到上游模型前校验会话与软件许可，
许可 `expired` 时返回 403「许可不可用」。

## 许可执行点

- 控制面：`/auth/refresh` 与所有带会话 token 的业务 API 在许可 `expired` 时返回 403；`/health`、`/auth/*`（登录与身份）、
  `/license/status`、`/license/summary`、`/license/activate` 保留，便于排障与续期。`/auth/me` 与 `/license/summary`
  返回 `{phase, usable, valid_until, grace_until, seats, active_users, ...}`，前端不自行计算是否可用。
- 桌面端：主进程把控制面返回的许可快照与会话 token 一起保存在 `HERMES_HOME/enterprise-auth.json`（0600），渲染进程只拿状态对象。
  未登录、无法连接控制面、许可过期或未知时，对话工作区显示许可提示页（含登录 / 重试 / 打开设置），设置、关于与企业账号弹窗仍可打开。
  这是体验层门禁，真正的安全边界在控制面与配额代理。
- 网关：桌面启动时设置 `LINGGEN_ENTERPRISE_AUTH_FILE` 指向上述会话文件；`plugins/enterprise-approval` 在未显式配置
  `enterprise.control_plane.token` 时按次读取该文件（token 轮换无需改配置），缓存许可已过期时直接拒绝（fail-closed）。
- 本地 `deploy/serve_local.py` 若在状态目录发现 `vendor-public.pem` 会自动设置为 `EAP_LICENSE_PUBLIC_KEY_PATH`。

## 升级与回滚

- 升级：更换镜像 tag 后 `docker compose up -d`；控制面 SQLite 迁移自动按版本执行（幂等）。
- 回滚：恢复旧镜像 tag 并重启；若涉及 schema 迁移，先备份数据卷
  （`docker run --rm -v linggenai-eap_eap-data:/data -v "$PWD":/backup alpine tar czf /backup/eap-data.tgz -C /data .`）。
