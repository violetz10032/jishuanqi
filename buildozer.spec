[app]

title = 执行款核算与分配工具
package.name = execfund
package.domain = cn.court.execfund

source.dir = .
source.include_exts = py,png,jpg,kv,atlas,json,ttf,ttc,otf
source.include_patterns = app/rules/*.json
source.exclude_dirs = tests,docs,tools,packaging,build,dist,.venv,.git,__pycache__
source.exclude_patterns = *.pyc,*.spec

version = 1.2.0

# 说明：
# - 不打包 python-docx（其依赖 lxml 需交叉编译，失败率高），
#   Word 输出自动降级为 app/export/docx_lite.py（纯标准库实现）
# - 不打包 sqlcipher3，安卓端改用「SQLite + 逐记录 AES-256-GCM」
# - 必须显式包含 sqlite3、pillow、et_xmlfile、pyjnius，避免 APK 启动或导出缺失原生/辅助库
# - 不打包 reportlab：其 python-for-android 配方从 hg.reportlab.com 下载，该源对 CI 返回 403；
#   改用纯 Python 的 fpdf2 + fonttools 生成 PDF（字体取手机系统中文字体），三种材料照样齐全
requirements = python3,kivy,pycryptodome,openpyxl,et_xmlfile,pillow,sqlite3,pyjnius,fpdf2,fonttools,defusedxml

# 使用经过验证的 p4a 2024 链路（NDK 25b）。2026 版 p4a 改用 pip 构建 wheel，
# 对没有 Android wheel 的依赖（charset-normalizer 等）在安装阶段直接失败。
p4a.branch = v2024.01.21

orientation = portrait
fullscreen = 0
android.presplash_color = #FFFFFF
android.archs = arm64-v8a

# 不申请任何网络权限
android.permissions =
android.accept_sdk_license = True
android.api = 34
android.minapi = 24
android.ndk = 25b

[buildozer]
log_level = 2
warn_on_root = 1
