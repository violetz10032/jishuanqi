# 执行款核算与分配工具 V1.0

供法院执行工作辅助使用的**完全离线**本地计算软件。录入多个执行案件的债权信息，自动核算本金、一般债务利息、迟延履行期间的加倍部分债务利息与剩余债权，在人工确认的法律规则下计算执行款分配结果，并输出 Word 分配方案、Excel 计算明细与 PDF。

> 本工具是**计算与文书辅助工具**，不作出任何法律结论。规则引擎只提示适用条件并要求逐项人工确认，最终分配结果由承办人审查决定。

## 主要特性

- 计算全程使用 `Decimal`，区间利息累加不舍入，仅在实际清偿（金额大于 0）与截止日四舍五入到分（尾差并入结算点前最后一段），可追溯每一段利息与每一笔抵充
- 法律规则以 JSON 配置，每条规则带法律依据、适用条件、排除条件、人工确认项与版本号，并带 SHA-256 指纹写入快照
- 数据库 SQLCipher 加密，备份 AES-256-GCM 加密，全程不联网
- Word / Excel / PDF 三种输出全部来自**同一份核算快照**，快照可校验是否被改动
- 复核模块自动检查超额分配、重复计算、优先权遗漏、未核实事项、合计一致性

## 快速开始

```bash
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

首次启动会要求设置数据库口令（至少 6 位，遗失无法找回）。

## 测试

```bash
python -m pytest -q                     # 全部用例
python tools/make_test_report.py        # 生成 docs/04_自动化测试报告.md
python tools/security_check.py          # 生成 docs/05_离线与数据安全验证报告.md
```

## 目录结构

```
app/
├── core/            计算引擎（金额、日期、模型、利息、核算、分配、复核）
├── rules/           规则引擎 + rules.json + lpr_seed.json
├── storage/         SQLCipher 数据库、仓储、加密、备份（PC）
├── mobile/          安卓端：加密存储、控制器、Kivy 界面
├── export/          快照构建、Word / Excel / PDF 输出（含 docx_lite 降级）
├── ui/              PySide6 界面（PC）
├── service.py       业务编排（核算→规则→分配→复核→快照）
└── main.py          程序入口
tests/               自动化测试（64 个用例）
docs/                交付文档
packaging/           Windows 打包脚本说明
android/             安卓打包说明
tools/               测试报告与安全自检生成器
execution_fund.spec  PyInstaller 配置
buildozer.spec       Buildozer（安卓）配置
run.py               PC 入口
main.py              安卓入口
```

## 安卓端

同一套引擎，两套界面：

| 部分 | 复用情况 |
| --- | --- |
| 计息、抵充、分配、复核、规则引擎 | **完全复用**（`app/core`、`app/rules`） |
| Excel / PDF 输出 | 完全复用 |
| Word 输出 | 优先用 python-docx，不可用时降级 `docx_lite`（纯标准库） |
| 存储 | 安卓改用 SQLite + 逐条记录 AES-256-GCM |
| 界面 | Kivy（`app/mobile/app.py`），竖屏五页流程 |

```bash
pip install "kivy[base]" buildozer cython
python main.py                      # 桌面预览安卓界面
buildozer -v android debug          # 打包 APK
```

详见 [android/README.md](android/README.md)。

> 安卓端数据库加密实现与 PC 端不同（SQLCipher → 记录级 AES-256-GCM），已在
> [05_离线与数据安全验证报告.md](docs/05_离线与数据安全验证报告.md) 中单列说明。

## 交付物索引

| 交付物 | 位置 |
| --- | --- |
| 完整源代码 | `app/`、`tests/`、`tools/`、`run.py` |
| Windows 独立安装包构建 | `execution_fund.spec`、`packaging/build_windows.ps1` |
| 本地数据库结构说明 | `docs/01_数据库结构说明.md` |
| 法律规则配置文件 | `app/rules/rules.json` |
| 法律规则与依据清单 | `docs/06_法律规则与依据清单.md` |
| 利息及分配算法说明 | `docs/02_利息及分配算法说明.md` |
| 自动化测试报告 | `docs/04_自动化测试报告.md` |
| Word / Excel / PDF 模板 | `app/export/` 三个生成器 + `templates/` |
| 安卓端（源码 + 打包配置） | `app/mobile/`、`main.py`、`buildozer.spec`、`android/` |
| 用户操作手册 | `docs/03_用户操作手册.md` |
| 离线与数据安全测试报告 | `docs/05_离线与数据安全验证报告.md` |

## 重要限制

1. **不联网、不接入云端 AI**，LPR 等外部参数必须人工录入并核对；
2. 法律规则中的优先权顺位仅为参考，不同优先权竞合须逐案判断；
3. 加倍部分债务利息的起算口径（届满之日 / 次日）、抵充顺序等存在实务分歧，已做成显式参数并写入快照；
4. 本工具不替代执行法院的审查职责，导出文书须经承办人核对后使用。
