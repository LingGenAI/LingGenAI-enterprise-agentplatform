# iOS 专项验收记录（任务 9.7）

日期：2026-12-15。验收原则：只记录真实验证过的能力，缺失项与阻塞原因如实登记。

## 验收环境

- 本机：macOS（M4 Pro），系统 Chrome 用于 PWA/管理台验证。
- **无 iOS 真机、无 Apple 开发者账号、未配置 Xcode 签名**——原生与真机项本轮无法执行。

## 已验证（PWA / 控制面，非真机）

| 项目 | 结果 | 证据 |
|---|---|---|
| PWA manifest 与图标 | 通过 | `pwa-manifest.test.ts`（字段、图标文件存在） |
| Service Worker 语法与缓存边界 | 通过 | `node --check sw.js`；`/api/` 与跨域不缓存 |
| 安装提示组件 | 通过 | `InstallPrompt.test.tsx`（beforeinstallprompt/appinstalled） |
| 中文界面与品牌 | 通过 | 登录/用量页组件测试 + 管理台 Playwright 截图 |
| Device Access 配对/取回/撤销 | 通过 | `test_devices.py` 4 项（一次性配对码、过期、撤销即失效） |
| 审批移动通知（push relay） | 通过 | `test_push_relay.py`（载荷白名单、fail-open） |
| iOS Safari 添加主屏幕 | 文档指引 | `distribution.md`（iOS 无 beforeinstallprompt，需手动） |

## 缺失能力与阻塞原因

| 项目 | 状态 | 阻塞原因 | 后续动作 |
|---|---|---|---|
| iOS 真机 PWA 安装与 standalone 运行 | 未验证 | 无 iOS 真机 | 用一台 iPhone 按 `distribution.md` 验收清单执行并回填 |
| 六类 Device Access 的真机表现（通知、后台唤醒限制等） | 部分未验证 | 真机 + APNs 证书缺失 | 配对/取回已验证；APNs 需 Apple 开发者账号 |
| TestFlight / 企业签名 / MDM 分发 | 未交付 | V2 原生客户端未实现 + 无签名账号 | 见 `mobile-v2-roadmap.md` |
| Xcode 构建与签名 | 阻塞 | 无 Apple 开发者账号与证书 | 申请账号后排期 V2 |

## 前台/后台行为说明

V1 明确**不宣称后台常驻执行**：移动端采用推送唤醒 + 任务取回；iOS 的后台限制属于平台约束，
不作为缺陷。推送通道未配置时退化为 PWA/IM 拉取，功能语义不变。
