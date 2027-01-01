# LingGenAI 企业智能体平台 · Docker Compose 部署

一条命令启动**控制面（FastAPI，8000 端口）**与**用户台（Hermes dashboard，9119 端口）**，
共享 `eap-data` 卷（Hermes 用户状态 + 控制面 SQLite + 厂商公钥）。

## 快速开始

```bash
cd deploy
cp .env.example .env        # 填入凭证加密密钥等
# 将厂商公钥放到挂载卷：先启动一次创建卷后，或直接使用命名卷初始化（见下）
docker compose up -d --build
docker compose ps           # control-plane 应为 healthy
```

- 控制面健康检查：`curl http://127.0.0.1:8000/health`
- 用户台/管理台：浏览器打开 `http://<主机>:9119`（Hermes dashboard 会给出带 token 的启动链接，
  见服务日志）；管理台前端为 `apps/console`（独立 Vite 应用，`VITE_CONTROL_PLANE_URL` 指向控制面）。

## 本机快速部署（复用已有镜像）

完整镜像构建需要下载 Debian/Python/前端依赖，网络较慢时可用覆盖层
`deploy/docker-compose.local.yml` 直接复用本机已有镜像，只覆盖本次改动的模块：

```bash
docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.local.yml \
  --env-file deploy/.env up -d
```

- `control-plane` 挂载 `control_plane/`（两个新 feature）与 `tools/license_issuer/`（镜像可能尚未包含）。
- 覆盖层为两个服务设置 `HERMES_DISABLE_LAZY_INSTALLS=1`：跳过默认插件的联网安装，
  注册与启动不再被 GitHub 下载阻塞（本机试用注册约 1 秒）。
- `web` 浏览器登录使用账号密码（`dashboard.basic_auth`），在容器里执行一次即可：
  ```bash
  docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.local.yml \
    --env-file deploy/.env exec -T --user hermes web \
    /opt/hermes/.venv/bin/python -m hermes_cli.main webapp password \
    --username admin --password-stdin   # 密码从 stdin 读入
  ```
  dashboard 绑定 `0.0.0.0` 时强制要求认证提供者，未配置会拒绝启动并不断重启。
  **不要**用 `HERMES_DASHBOARD_SESSION_TOKEN` 代替：部署令牌模式只支持 `Authorization: Bearer`
  与 `/api/ws ?token=`，登录页会显示 "Token-gated dashboard"，没有浏览器登录表单。
  登录页为 `http://127.0.0.1:9119/login`（`Sign in — LingGen`），密码存 scrypt 哈希于 `config.yaml`。
- 需要重新构建完整镜像时，可用构建参数加速：
  `docker compose build --build-arg DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn --build-arg UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`
  （`DEBIAN_MIRROR` 在 ca-certificates 安装前生效，请使用 `http://`；`UV_INDEX_URL` 只用于同步已提交的 `uv.lock`。）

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
| `EAP_TRIAL_REGISTRATION_ENABLED` | 否 | 是否开放邀请制自助注册，默认 `true`；关闭后 `/auth/trial/register` 返回 403 |
| `EAP_TRIAL_DAYS` | 否 | 邀请未指定试用天数时的默认值，默认 14 |
| `EAP_TRIAL_SWEEP_INTERVAL_SECONDS` | 否 | 到期试用回收周期，默认 3600（启动时立即执行一次） |

## 试用生命周期（邀请 → 注册 → 到期回收 → 转正）

```bash
# 1. 组织管理员签发邀请（需 users.manage；明文邀请码只在创建响应里返回一次）
curl -X POST $CP/invites -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"role":"user","trial_days":14,"max_uses":1}'

# 2. 客户凭邀请码自助注册（无需登录；注册即创建独立 Hermes Profile）
curl -X POST $CP/auth/trial/register -H 'Content-Type: application/json' \
  -d '{"code":"<邀请码>","username":"alice","password":"至少8位"}'

# 3. 到期后账号自动冻结（Profile 停用、会话撤销）；也可手动延期或转正
curl -X POST $CP/users/<user_id>/trial -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' -d '{"action":"extend","days":14}'
curl -X POST $CP/users/<user_id>/trial -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' -d '{"action":"convert"}'
```

- 邀请管理：`GET /invites`、`POST /invites/{id}/revoke`；邀请码只存 SHA-256 摘要，一次性/限次使用。
- 到期强制执行两处一致：后台周期回收 + 登录时惰性回收（回收任务未跑到也无法登录）。

## 多租户运行隔离

```bash
# 组织默认：所有租户强制 docker 沙箱 + 出网走凭证防火墙（需先 hermes egress setup）
curl -X PUT $CP/runtime/policies -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"scope":"org","scope_id":"<org_id>","network_mode":"egress","memory_mb":2048}'

# 单租户覆盖（写入该租户自己 Profile 的 config.yaml，立即生效于下一次沙箱启动）
curl -X PUT $CP/runtime/policies -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"scope":"user","scope_id":"<user_id>","network_mode":"airgap","cpu":1,"memory_mb":4096}'

# 组织默认值变更后重新下发；租户可自查隔离状态
curl -X POST $CP/runtime/policies/apply -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' -d '{"user_id":"<user_id>"}'
curl $CP/runtime/me -H "Authorization: Bearer $USER_TOKEN"
```

- `network_mode=egress`：容器出网经 iron-proxy 凭证防火墙（`proxy.enabled` + `enforce_on_docker`）。
- `network_mode=airgap`：`terminal.docker_network: false`，容器完全断网，无需配置代理。
- 下发始终将 `terminal.docker_shared_container_key` 固定为 `""`，禁止跨租户共享容器。
- quota-proxy 已支持流式（SSE）转发：`stream=true` 时逐块转发，流结束计量；未上报 usage 的流记为 `estimated`。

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
compose 中再加一个服务（`command` 指向该应用的 uvicorn 工厂）。

### 本机 Agent 登记（`hermes agents`，Track A A0）

在员工/管理员机器上发现本机 Agent 并登记到控制面（token 需持有 `agents.manage`）：

```bash
export EAP_CONTROL_PLANE_URL=http://control-plane:8000
export EAP_CONTROL_PLANE_TOKEN=<org_admin 会话 token>
hermes agents discover            # 列出本机发现的 Hermes profiles / Claude Code / Codex / OpenCode / WorkBuddy
hermes agents register --dry-run  # 只看将登记项
hermes agents register --cost-center ENG-1 --risk-tier medium
```

`register` 按 agent 名称幂等（已存在跳过）；新建为 `draft`，随后在管理台「智能体花名册」
或用户台 `/agents` 走 `registered → approved → active` 生命周期（审批人 ≠ 负责人）。

## 升级与回滚

- 升级：更换镜像 tag 后 `docker compose up -d`；控制面 SQLite 迁移自动按版本执行（幂等）。
- 回滚：恢复旧镜像 tag 并重启；若涉及 schema 迁移，先备份数据卷
  （`docker run --rm -v linggenai-eap_eap-data:/data -v "$PWD":/backup alpine tar czf /backup/eap-data.tgz -C /data .`）。
