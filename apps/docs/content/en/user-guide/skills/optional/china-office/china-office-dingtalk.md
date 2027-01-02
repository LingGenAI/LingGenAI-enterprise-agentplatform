---
title: "Dingtalk — 钉钉：工作通知、群机器人与新版开放接口接入。"
sidebar_label: "Dingtalk"
description: "钉钉：工作通知、群机器人与新版开放接口接入。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Dingtalk

钉钉：工作通知、群机器人与新版开放接口接入。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/china-office/dingtalk` |
| Path | `optional-skills/china-office/dingtalk` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `钉钉`, `dingtalk`, `工作通知`, `群机器人`, `开放平台` |
| Related skills | [`feishu`](../../optional/china-office/china-office-feishu.md), [`wecom`](../../optional/china-office/china-office-wecom.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 钉钉（DingTalk）接入

用企业内部应用的 AppKey / AppSecret 发工作通知，或用群自定义机器人 webhook 发通知。

## When to Use

- 需要给钉钉成员发工作通知（告警、审批提醒、日报）时。
- 需要往钉钉群推送一句话通知或 Markdown 卡片时。
- 需要调钉钉新版开放接口（`api.dingtalk.com`）时。

## Prerequisites

- 钉钉开放平台（https://open.dingtalk.com）→ 开发者后台 → 创建「企业内部应用」，拿到
  `AppKey` / `AppSecret`（旧称 appkey / appsecret）以及应用的 `AgentId`。
- 开通「发送工作通知」权限；应用的可见范围决定能发给谁。
- 环境变量：`DINGTALK_APP_KEY`、`DINGTALK_APP_SECRET`、`DINGTALK_AGENT_ID`。

## Quick Reference

| 场景 | 请求 |
|---|---|
| 新版取令牌 | `POST https://api.dingtalk.com/v1.0/oauth2/accessToken`，体 `{"appKey","appSecret"}`，返回 `accessToken` / `expireIn`（秒） |
| 旧版取令牌 | `GET https://oapi.dingtalk.com/gettoken?appkey=KEY&appsecret=SECRET` |
| 工作通知 | `POST https://oapi.dingtalk.com/topapi/message/corpconversation/asyncsend_v2?access_token=TOKEN` |
| 群机器人 | `POST https://oapi.dingtalk.com/robot/send?access_token=TOKEN` |
| 新版机器人发群消息 | `POST https://api.dingtalk.com/v1.0/robot/groupMessages/send`（头 `x-acs-dingtalk-access-token`，体含 `robotCode`、`openConversationId`、`msgKey`、`msgParam`） |

工作通知请求体：

```json
{"agent_id": 123456, "userid_list": "zhangsan,lisi",
 "msg": {"msgtype": "text", "text": {"content": "hello"}}}
```

- 调用新版接口时令牌放请求头 `x-acs-dingtalk-access-token`；旧版 `oapi.dingtalk.com` 令牌放 query。
- 群机器人加签：`timestamp` 为**毫秒**，`sign = base64(HMAC-SHA256(key = timestamp + "\n" + secret, msg = ""))`，
  请求体同时带 `timestamp` 与 `sign`。
- 自定义机器人有「关键词 / 加签 / IP 白名单」三种安全设置，至少启用一种。

## Procedure

1. 确认 `DINGTALK_APP_KEY` / `DINGTALK_APP_SECRET` / `DINGTALK_AGENT_ID` 已配置。
2. `python3 scripts/dingtalk_api.py token` 取令牌（缓存于 `~/.cache/dingtalk_token.json`）。
3. 发工作通知：`work-notice --users "zhangsan,lisi" --text "日报已生成"`。
4. 群通知：`webhook --token <机器人token> --secret <加签secret> --text "报警:..."`（无加签可省略 `--secret`）。
5. 返回 `errcode == 0` 成功；新版接口看 `code` 字段。

## Pitfalls

- 新版（`api.dingtalk.com`）与旧版（`oapi.dingtalk.com`）令牌不能混用。
- 工作通知的 `userid_list` 是逗号分隔字符串，不是数组。
- 群机器人加签 `timestamp` 用毫秒且与服务器时间差不能超过 1 小时。
- 用关键词安全设置时，消息内容必须包含关键词，否则被拒（`errcode 310000`）。

## Verification

- `token` 子命令返回令牌；`work-notice` 返回 `errcode: 0` 且有 `task_id`。
- 群机器人返回 `errcode: 0`。
