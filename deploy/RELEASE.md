# 发布、校验与回滚指引

适用：`LingGenAI-enterprise-agent-platform` 的 GitHub / Gitee Releases（开发期均为私有，
公开需验收完成并由项目负责人明确批准）。

## 发布流程

1. 在 GitHub Actions 手动触发 **Enterprise Release** 工作流，输入标签 `vX.Y.Z`：
   - macOS DMG/zip（arm64，未签名未公证）
   - Windows x64 **zip**（免签名、解压即用；NSIS 安装器待修，见下节）
   - Web Docker 镜像（GHCR，`ghcr.io/<owner>/<repo>:<tag>` 与 `:latest`）
   - publish 作业汇总附件、生成 `SHA256SUMS` 并创建 GitHub Release。
2. 校验附件清单后，将同一目录同步到 Gitee Releases（保持双远端一致）：

   ```bash
   GITEE_TOKEN=<私人令牌> python3 scripts/sync-gitee-release.py --tag vX.Y.Z --dir dist/
   ```

   同步前会强制校验 `SHA256SUMS`，不一致即中止。
3. 匿名下载验证（**仅公开后**）：退出登录/无痕窗口下载 Release 附件，并用
   `python3 -m scripts.release_tools` 之外的任意 SHA256 工具核对；也可用
   `scripts/verify-release-download` 流程在 CI 复验。公开动作本身是发布门禁的一部分。

## macOS runner 不可用时的本机补件

GitHub 托管 macOS arm64 池容量紧张：`macos-14` 在本仓库直接不可用（check-run 标注
`The configuration 'macos-14-arm64-us-default' is not supported`），`macos-15` 排队
15 分钟后也可能以 `The job was not acquired by Runner of type hosted` 取消。
此时 Windows 与镜像已随工作流发布，Release 缺 macOS 附件，由本机（Apple Silicon）补：

```bash
RELEASE_CLAIM_TAG=rc.1-vX.Y.Z \
RELEASE_CLAIM_OBJECT="$(git rev-parse refs/tags/rc.1-vX.Y.Z)" \
CSC_IDENTITY_AUTO_DISCOVERY=false \
python3 -m scripts.bundles.desktop --variant bundled --tag vX.Y.Z -- --mac dmg zip --publish never
```

产物在 `apps/desktop/release/`（`LingGen-Agent-<ver>-mac-arm64.{dmg,zip}` 与 `.blockmap`）。
`latest-mac.yml` / `stable-mac.yml` 按工作流 publish 作业同一算法生成（zip 与 dmg 的
sha512-base64 与 size），和 `SHA256SUMS` 一起 `gh release upload vX.Y.Z <file> --repo
"LingGenAI/LingGenAI-enterprise-agentplatform" --clobber`。

## 完整性校验（用户侧）

macOS / Linux：

```bash
shasum -a 256 -c SHA256SUMS
```

Windows（PowerShell，无需 coreutils）：

```powershell
Get-FileHash -Algorithm SHA256 .\LingGenAI-enterprise-agent-platform-*-win-x64-setup.exe
# 与 SHA256SUMS 中对应行的十六进制值逐字比对
```

## Windows SmartScreen 指引（未购买代码签名证书）

V1 Windows 以 **zip** 分发：下载解压后运行其中的可执行文件即可，无需安装向导。

NSIS 安装器（`--win nsis`）当前在 makensis 阶段报 `unterminated string parsing line at
<command line>:44`（命令行定义字符串解析失败），根因需在 Windows 环境逐参数定位；
修复后 NSIS 安装包会恢复提供。届时若出现 SmartScreen「Windows 已保护你的电脑」：

1. 先按上节核对安装包的 SHA256 与 Release 附件一致。
2. 点击「更多信息」→「仍要运行」。
3. 安装程序支持选择安装目录，按向导完成即可。

这是 V1 的成本决策（不采购证书），属预期行为而非故障；如后续采购证书，签名后提示即消失。

## macOS 未公证说明

未使用 Apple 开发者证书签名与公证。首次打开 DMG 中的应用如被 Gatekeeper 拦截：
右键应用 →「打开」→ 在对话框中确认；或核对 SHA256 后于「系统设置 → 隐私与安全性」允许运行。

## 升级与回滚

- 桌面端：使用同一 Release 通道的新版本覆盖安装；配置与用户数据保留在应用数据目录。
- Web：更新镜像 tag 后 `docker compose up -d`；控制面 SQLite 迁移按版本幂等执行。
- 回滚：装回旧版本安装包 / 镜像 tag。涉及 schema 变更的回滚前先备份数据卷：

  ```bash
  docker run --rm -v linggenai-eap_eap-data:/data -v "$PWD":/backup alpine \
    tar czf /backup/eap-data-$(date +%Y%m%d).tgz -C /data .
  ```

- 双远端一致性：发布标签的 commit/tag 对象与全部附件 SHA256 必须在 GitHub 与 Gitee 一致；
  校验脚本与流程见任务 8.4 的验收记录。
