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
compose 中再加一个服务（`command` 指向该应用的 uvicorn 工厂）。

## 升级与回滚

- 升级：更换镜像 tag 后 `docker compose up -d`；控制面 SQLite 迁移自动按版本执行（幂等）。
- 回滚：恢复旧镜像 tag 并重启；若涉及 schema 迁移，先备份数据卷
  （`docker run --rm -v linggenai-eap_eap-data:/data -v "$PWD":/backup alpine tar czf /backup/eap-data.tgz -C /data .`）。
