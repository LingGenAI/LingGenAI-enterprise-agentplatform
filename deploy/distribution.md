# 移动端分发与安装验收（任务 9.6）

V1 移动端分发形态为 **PWA**（9.1）；TestFlight / 企业签名 / MDM 属 V2 原生分发（未发布，
见 `mobile-v2-roadmap.md`）。本文档只描述当前真实可分发的能力。

## 分发文案（可直接使用）

> **LingGenAI 企业智能体平台 · 移动工作台**
> 扫码或打开链接，将工作台添加到主屏幕：企业登录、个人会话、工具审批、用量与配额。
> 无需应用商店，数据不出企业控制面。

## 安装指引

**Android / Chrome / Edge**：
1. 打开用户台地址（如 `https://eap.example.com/chat`）。
2. 浏览器触发安装提示时点「安装到主屏幕」；或菜单 →「安装应用 / 添加到主屏幕」。

**iOS / Safari**（PWA 无 beforeinstallprompt，需手动一步）：
1. Safari 打开用户台地址。
2. 「分享」→「添加到主屏幕」。
3. 主屏幕图标以独立窗口运行（standalone，安全区已适配）。

## 安装二维码

```bash
python3 scripts/make_install_qr.py --url https://eap.example.com/chat --out install-qr.svg
```

生成 SVG 二维码，可放入内网公告/邮件；二维码内容仅为安装地址，不含任何凭证。

## TestFlight / 企业签名 / MDM

V2 原生客户端未发布，当前不提供上述分发；规划与所需账号/证书见
`mobile-v2-roadmap.md` 与 `mobile-acceptance.md`。

## 安装验收清单

- [ ] manifest 可访问（`/manifest.webmanifest` 返回 200 且字段完整）。
- [ ] Service Worker 仅在生产构建注册；`/api/` 与跨域请求不进入缓存。
- [ ] Android 出现安装提示并可安装；iOS 可「添加到主屏幕」并独立窗口运行。
- [ ] 安装后进入企业登录页，登录后 Profile 会话与审批可用。
- [ ] 离线打开显示缓存壳，不泄露任何鉴权数据。
