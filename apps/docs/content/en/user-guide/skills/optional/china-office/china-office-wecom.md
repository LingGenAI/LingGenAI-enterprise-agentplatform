---
title: "Wecom — 企业微信：应用消息、通讯录查询与群机器人通知。"
sidebar_label: "Wecom"
description: "企业微信：应用消息、通讯录查询与群机器人通知。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Wecom

企业微信：应用消息、通讯录查询与群机器人通知。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/china-office/wecom` |
| Path | `optional-skills/china-office/wecom` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `企业微信`, `wecom`, `应用消息`, `群机器人`, `通讯录` |
| Related skills | [`feishu`](../../optional/china-office/china-office-feishu.md), [`dingtalk`](../../optional/china-office/china-office-dingtalk.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 企业微信（WeCom）接入

用企业自建应用的 `access_token` 发应用消息、查通讯录；或用群机器人 webhook 做轻量通知。

## When to Use

- 需要给企业微信成员发应用消息（告警、日报、待办提醒）时。
- 需要读取部门与成员列表做汇总、点名或权限核对时。
- 只需要往群里发一句话的轻量通知（群机器人）。

## Prerequisites

- 企业微信管理后台 → 应用管理 → 创建自建应用，拿到 `corpid`（我的企业 → 企业 ID）、应用 `agentid`、
  应用 `secret`。
- 应用「企业可信 IP」里配置本机出口 IP，否则接口返回 `errcode 60020`。
- 应用的「可见范围」决定 `touser` 能用哪些成员。
- 环境变量：`WECOM_CORP_ID`、`WECOM_CORP_SECRET`、`WECOM_AGENT_ID`。

## Quick Reference

| 场景 | 请求 |
|---|---|
| 取 access_token | `GET https://qyapi.weixin.qq.com/cgi-bin/gettoken?corpid=ID&corpsecret=SECRET`（7200 秒） |
| 发应用消息 | `POST https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token=TOKEN` |
| 部门列表 | `GET /cgi-bin/department/list?access_token=TOKEN` |
| 部门成员 | `GET /cgi-bin/user/list?access_token=TOKEN&department_id=1` |
| 群机器人 | `POST https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=KEY` |

发应用消息的请求体：

```json
{"touser": "zhangsan|lisi", "msgtype": "text", "agentid": 1000002, "text": {"content": "hello"}}
```

- `touser` 用 `|` 分隔多个 UserID，`@all` 表示应用可见范围内全员。
- 群机器人支持 `text` 与 `markdown` 两种 msgtype；`key` 来自群设置 → 群机器人 → 添加机器人时的
  webhook 地址（`.../webhook/send?key=xxx`）。
- 返回 `errcode == 0` 才算成功；失败时同时看 `errmsg`。

## Procedure

1. 确认 `WECOM_CORP_ID` / `WECOM_CORP_SECRET` / `WECOM_AGENT_ID` 已配置。
2. `python3 scripts/wecom_api.py token` 取令牌（缓存于 `~/.cache/wecom_token.json`）。
3. 发消息：`send-text --to "zhangsan|lisi" --text "周报已生成"`（`--all` 等价于 `@all`）。
4. 查通讯录：`departments`、`users --department-id 1`。
5. 群通知：`webhook --key <key或完整webhook地址> --text "..."`，或加 `--markdown`。

## Pitfalls

- `errcode 60020`：本机出口 IP 不在「企业可信 IP」列表，先加白名单。
- `errcode 81013`：`touser` 不在应用可见范围，或 UserID 拼写不对。
- `errcode 40014` / `42001`：token 无效或过期，重新获取。
- 应用消息有频率限制（每个应用每天每成员有限额），批量通知请合并发送。
- 群机器人没有 token 概念，`key` 泄露等于任何人都能往群里发消息，只放 `.env`。

## Verification

- `token` 子命令返回 `errcode: 0` 并拿到令牌。
- 发消息返回 `errcode: 0`；`departments` 返回至少 1 个部门。
