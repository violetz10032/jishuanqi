# 打包与交付说明

## 环境要求

- Windows 10 / 11 64 位
- Python 3.12（通过 `py -3.12` 可调用）
- 无需联网运行，但**打包阶段**需要联网安装依赖

## 一键打包

在项目根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

脚本依次执行：检查 Python → 建虚拟环境 → 装依赖 → **跑测试（失败即中止）** → PyInstaller 打包。

## 产物结构

```
dist/执行款核算与分配工具/
├── 执行款核算与分配工具.exe
├── _internal/            # Python 运行时、Qt 库、SQLCipher 扩展
└── ...
```

采用单目录模式（非 --onefile），原因：

1. SQLCipher 的 DLL 与 Qt 插件在单文件模式下首次启动需要解压，速度慢且易被杀软误报；
2. 单目录便于运维人员核对文件清单与哈希。

## 部署后首次运行

1. 双击 exe，弹出口令设置对话框，设置至少 6 位口令；
2. 数据库默认位于 `%USERPROFILE%\执行款核算与分配工具\data.db`，可用环境变量覆盖：
   - `EXECFUND_DB`：数据库文件路径
   - `EXECFUND_PASS`：口令（仅建议在自动化测试中使用，不建议在生产机器上设置）
3. 进入「设置与安全」页，核对 LPR 参数并勾选「已核对」。

## 交付前检查清单

- [ ] 在**断网**环境下启动并完成一次完整流程（录入 → 核算 → 分配 → 复核 → 导出）
- [ ] 确认数据库目录下生成 `data.db` 与 `data.db.salt`，且 `data.db` 无 `SQLite format 3` 明文头
- [ ] 执行一次备份与恢复，确认可还原
- [ ] 确认 `docs/05_离线与数据安全验证报告.md` 与本次构建版本一致
- [ ] 确认 `docs/04_自动化测试报告.md` 为最新且全部通过

## 关于代码签名

本仓库不包含证书。正式交付前应使用单位代码签名证书对 exe 签名，否则 Windows SmartScreen 会提示"未知发布者"：

```powershell
signtool sign /fd SHA256 /a /f 证书.pfx /p 口令 "dist\执行款核算与分配工具\执行款核算与分配工具.exe"
```
