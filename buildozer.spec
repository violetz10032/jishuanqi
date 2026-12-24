[app]

title = 执行款核算与分配工具
package.name = execfund
package.domain = cn.court.execfund

source.dir = .
source.include_exts = py,png,jpg,kv,atlas,json,ttf,ttc,otf
source.include_patterns = app/rules/*.json
source.exclude_dirs = tests,docs,tools,packaging,build,dist,.venv,.git,__pycache__
source.exclude_patterns = *.pyc,*.spec

version = 1.1.0

# 说明：
# - 不打包 python-docx（其依赖 lxml 需交叉编译，失败率高），
#   Word 输出自动降级为 app/export/docx_lite.py（纯标准库实现）
# - 不打包 sqlcipher3，安卓端改用「SQLite + 逐记录 AES-256-GCM」
# - 必须显式包含 sqlite3、pillow、et_xmlfile、pyjnius，避免 APK 启动或导出缺失原生/辅助库
# 不打包 reportlab：其 python-for-android 配方从 hg.reportlab.com 下载，该源对 CI 返回 403，
# 因此安卓端不产出 PDF（Word/Excel 正常），PDF 由桌面端按同一快照导出
requirements = python3,kivy,pycryptodome,openpyxl,et_xmlfile,pillow,sqlite3,pyjnius
# 本地配方：charset-normalizer（纯 Python 安装，规避 p4a 平台 wheel 安装失败）
p4a.local_recipes = ./p4a-recipes

# 使用 2026 版 p4a：NDK 28 默认按 16 KB 页对齐原生库；
# 旧版 p4a/NDK 25 产出的 so 为 4 KB 对齐，在 16 KB 页大小的新机型
# （Android 15+ / 澎湃 OS 4）上无法加载，表现为启动即闪退。
p4a.branch = v2026.05.09

orientation = portrait
fullscreen = 0
android.presplash_color = #FFFFFF
android.archs = arm64-v8a

# 不申请任何网络权限
android.permissions =
android.accept_sdk_license = True
android.api = 35
android.minapi = 24
android.ndk = 28c

[buildozer]
log_level = 2
warn_on_root = 1
