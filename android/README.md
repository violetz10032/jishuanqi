# 安卓端（Kivy）打包与说明

## 与 PC 版的关系

| 部分 | 复用情况 |
| --- | --- |
| `app/core/` 计息、抵充、分配、复核 | **完全复用**，同一份代码 |
| `app/rules/` 规则引擎与 rules.json | **完全复用**，同一份规则与指纹 |
| `app/service.py` 编排 | 完全复用 |
| `app/export/` Excel、PDF | 完全复用 |
| `app/export/word_export.py` | 能用则用；安卓上通常降级到 `docx_lite.py` |
| `app/storage/`（SQLCipher） | 不复用，安卓用 `app/mobile/store.py` |
| `app/ui/`（PySide6） | 不复用，安卓用 `app/mobile/app.py`（Kivy） |

因此 PC 与安卓算出的金额、快照结构、规则版本完全一致，差别只在界面与存储实现。

## 环境准备

```bash
pip install buildozer cython
# Ubuntu 还需：sudo apt install -y git zip unzip openjdk-17-jdk \
#   python3-pip autoconf libtool pkg-config zlib1g-dev libncurses5-dev \
#   libncursesw5-dev libtinfo6 cmake libffi-dev libssl-dev
```

首次打包会下载 Android SDK/NDK，体积较大，需要较长等待。

## 打包

### 方式一：GitHub Actions 云端自动构建（推荐，无需本地 Linux/WSL 环境）

仓库已内置 [.github/workflows/android.yml](../.github/workflows/android.yml)，推送代码至 `main` 分支或在 GitHub 仓库 **Actions → Build Android APK** 页面点击 **Run workflow**，即可自动在 Ubuntu 环境中运行测试并打包生成 `.apk` 产物（在 Workflow 页面的 **Artifacts → execfund-android-apk** 下载）。

### 方式二：本地 Linux / WSL 环境打包

```bash
buildozer -v android debug      # 生成 apk
buildozer android release       # 生成 aab（上架用）
```

产物：`bin/execfund-1.1.0-arm64-v8a-debug.apk`

## 关键取舍（务必阅读）

1. **数据库加密方式不同**
   安卓上 SQLCipher 需要交叉编译原生库、在 python-for-android 链路上不稳定，因此改为
   「SQLite + 逐条记录 AES-256-GCM」，密钥由口令经 PBKDF2-HMAC-SHA256（20 万次）派生，
   AAD 绑定"命名空间:主键"，可防止记录被调换。库内不含任何明文（案号、当事人也在密文中）。
   安全强度与 SQLCipher 相当，但**实现路径不同**，验收时请按此口径核对。

2. **Word 输出可能降级**
   python-docx 依赖 lxml，交叉编译失败率高，因此 `buildozer.spec` 不打包它。
   此时自动使用 `app/export/docx_lite.py`（纯标准库拼 WordprocessingML），
   章节结构一致、样式更朴素，Word/WPS 可正常打开。

3. **不申请网络权限**
   `android.permissions` 留空，安装后系统层面即无联网能力，与"完全离线"要求一致。

4. **文件导出位置**
   导出到应用专属外部目录：`Android/data/cn.court.execfund/files/执行款分配输出/`，
   可通过文件管理器或 USB 访问。系统未授予存储权限，因此不写入公共 Download 目录。

## 界面结构

登录（口令）→ 案件列表 → 案件编辑（含债权列表）→ 债权编辑 → 工作台
（Tab：核算 / 规则 / 分配 / 导出 / 设置）。

工作台上的行为与 PC 版一致：核算后才可分配，复核存在"错误"级问题时导出被拦截。

## 在电脑上调试（无需安卓设备）

```bash
pip install "kivy[base]"
sudo apt install -y xvfb          # 无显示器环境
xvfb-run -a python main.py
```

或直接用桌面窗口运行 `python main.py`（需图形环境）。

## 已知限制

- 手机屏幕一次显示的信息有限，明细以"每行一条债权"的方式呈现，逐段利息明细请在 PC 版查看；
- 规则确认弹窗一次只列一条规则的确认项；
- LPR 参数在安卓端只读（由 PC 端维护后随 rules 一并发布，或在设置页核对标记）。
