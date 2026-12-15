# IM 渠道移动入口（任务 9.2）

移动端入口复用上游已有 IM 渠道与治理面，不新建聊天实现：私聊与群聊 @ 由平台插件提供，
命令白名单、工具审批和 Profile 路由沿用同一套企业控制面语义。

## 能力复用对照

| 能力 | 复用点 | 企业配置 |
|---|---|---|
| 私聊 / 群聊 @ | 上游 25+ 平台插件（微信、Telegram、Slack 等） | 按插件文档配置渠道凭证 |
| 命令白名单 | 上游 gateway 命令注册表与平台命令白名单 | 仅开放只读/安全命令，高危命令走审批 |
| 工具审批（高危命令） | `plugins/enterprise-approval` transport | `security.approval.transport: enterprise-control-plane` |
| 审批决策落库与审计 | 控制面 `tool.high_risk` 审批流 + 审计链 | `enterprise.control_plane.url/token` |
| Profile 路由 | 上游 multiplex（`gateway.multiplex_profiles`） | 每个 IM 身份映射到独立 Profile |

## 启用企业审批（移动入口同样生效）

`/opt/data/config.yaml`（Docker 部署共享卷）或对应 Profile 的 `config.yaml`：

```yaml
enterprise:
  control_plane:
    url: http://control-plane:8000
    token: <该 Profile 用户的控制面会话 token>
    poll_interval: 2
    timeout_seconds: 3600
security:
  approval:
    transport: enterprise-control-plane
```

之后在 IM 里触发的高危命令会在控制面生成 `tool.high_risk` 审批单，审批人在管理台
「审批中心」批准后命令才执行；拒绝、超时或控制面不可达一律拒绝执行（fail-closed）。

## 集成验证

`tests/plugins/test_enterprise_approval_gateway.py` 走上游真实审批路径
（`approval.prompt._present_with_selected_transport`）：选中企业 transport 后，
批准映射为 once、拒绝/控制面故障/未注册均为 deny，且不回落内置提示。

## 移动入口验收清单

- [ ] 私聊与群聊 @ 消息能进入对应 Profile 的会话。
- [ ] 白名单外命令不被执行。
- [ ] 高危命令在控制面生成审批单，批准/驳回/超时行为符合预期。
- [ ] 审计检索可按 `approval.*` 与操作人还原完整链路。
