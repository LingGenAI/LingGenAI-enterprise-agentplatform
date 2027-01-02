---
title: "Feishu — 飞书开放平台：发消息、读云文档、查多维表格记录。"
sidebar_label: "Feishu"
description: "飞书开放平台：发消息、读云文档、查多维表格记录。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Feishu

飞书开放平台：发消息、读云文档、查多维表格记录。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/china-office/feishu` |
| Path | `optional-skills/china-office/feishu` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `飞书`, `feishu`, `lark`, `协作`, `消息`, `文档`, `多维表格` |
| Related skills | [`wecom`](../../optional/china-office/china-office-wecom.md), [`dingtalk`](../../optional/china-office/china-office-dingtalk.md), [`microsoft-office`](../../bundled/productivity/productivity-microsoft-office.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 飞书（Feishu / Lark）开放平台接入

通过飞书企业自建应用的 `tenant_access_token` 调用消息、云文档（docx）、多维表格（bitable）
API；轻量通知也可以用群自定义机器人 webhook。

## When to Use

- 需要向飞书群或员工推送告警、日报、审批提醒时。
- 需要读取飞书云文档或多维表格记录并做汇总、分析时。
- 需要把其他系统的数据写回飞书群或文档时。

## Prerequisites

- 在飞书开放平台（https://open.feishu.cn）创建「企业自建应用」，拿到 App ID 与 App Secret。
- 在「权限管理」中开通权限并**发布版本**（未发布不生效）：
  - 发消息 `im:message:send_as_bot`，读群列表 `im:chat:readonly`
  - 读云文档 `docx:document:readonly`
  - 读多维表格 `bitable:app:readonly`
- 环境变量 `FEISHU_APP_ID`、`FEISHU_APP_SECRET` 写入 `.env`，不要写进技能文件或对话。

## Quick Reference

| 场景 | 请求 |
|---|---|
| 取 tenant_access_token | `POST https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal`，体 `{"app_id","app_secret"}`，有效期 7200 秒 |
| 发文本消息 | `POST /open-apis/im/v1/messages?receive_id_type=chat_id`，体 `{"receive_id","msg_type":"text","content":"{\"text\":\"...\"}"}` |
| 群列表 | `GET /open-apis/im/v1/chats?page_size=20` |
| 云文档纯文本 | `GET /open-apis/docx/v1/documents/{document_id}/raw_content` |
| 多维表格记录 | `GET /open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records?page_size=100` |
| 群机器人 webhook | `POST https://open.feishu.cn/open-apis/bot/v2/hook/{hook_token}` |

- 业务接口统一带 `Authorization: Bearer <tenant_access_token>`。
- `receive_id_type` 可选 `open_id` / `user_id` / `union_id` / `email` / `chat_id`。
- 消息的 `content` 必须是 **JSON 字符串**（不是对象）。
- 群机器人 webhook 在「群设置 → 群机器人 → 添加自定义机器人」获得；开启签名校验时，
  请求体加 `timestamp`（秒）与 `sign`：`base64(HMAC-SHA256(key = timestamp + "\n" + secret, msg = ""))`。

## Procedure

1. 确认 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 已配置：`env | grep FEISHU_`。
2. `python3 scripts/feishu_api.py token` 取令牌（缓存于 `~/.cache/feishu_token.json`）。
3. 按目标调用：
   - `send-text --type chat_id --receive oc_xxx --text "..."`
   - `doc-raw --url https://xxx.feishu.cn/docx/doxcnxxxx`（`/wiki/` 链接会先解析节点）
   - `bitable-records --url "https://xxx.feishu.cn/base/appxxx?table=tblxxx"`
   - `webhook --hook https://open.feishu.cn/open-apis/bot/v2/hook/xxx --text "..."`（可加 `--secret`）
4. 返回 `code != 0` 时按错误码处理并重试一次；不要盲目循环重试。

## Pitfalls

- 消息 `content` 传对象会报 230001，必须 `json.dumps({"text": "..."})`。
- `code` 99991663 / 99991664 是 token 失效，重新取令牌即可。
- 自建应用改了权限必须**发布新版本**，权限才进 `tenant_access_token`。
- 云文档 `/wiki/` 链接的是知识库节点，不是 document_id，需要先 `GET /open-apis/wiki/v2/spaces/get_node?token=` 拿 `obj_token`。
- 机器人只有被拉进群才能发群消息；`receive_id_type=email` 需要用户在本企业内。

## Verification

- `token` 子命令返回 `code: 0` 且拿到 `t-` 开头令牌。
- 发消息返回非空 `data.message_id`；读文档返回非空 `data.content`。
