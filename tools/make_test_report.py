"""运行全部自动化测试并生成 docs/04_自动化测试报告.md。"""

from __future__ import annotations

import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_tests(xml_path: Path) -> int:
    cmd = [sys.executable, "-m", "pytest", "-q", f"--junitxml={xml_path}"]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    print(proc.stdout[-4000:])
    if proc.returncode not in (0, 1):
        print(proc.stderr[-4000:])
    return proc.returncode


def parse(xml_path: Path) -> tuple[list[dict], dict]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    suites = root.findall("testsuite") or [root]
    cases: list[dict] = []
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "time": 0.0}
    for suite in suites:
        for case in suite.findall("testcase"):
            name = case.get("name", "")
            cls = case.get("classname", "")
            time_s = float(case.get("time", "0") or 0)
            status = "通过"
            detail = ""
            if case.find("failure") is not None:
                status = "失败"
                detail = (case.find("failure").get("message") or "").strip().splitlines()[0][:160]
            elif case.find("error") is not None:
                status = "错误"
                detail = (case.find("error").get("message") or "").strip().splitlines()[0][:160]
            elif case.find("skipped") is not None:
                status = "跳过"
                detail = (case.find("skipped").get("message") or "")[:120]
            cases.append({"class": cls, "name": name, "status": status, "detail": detail, "time": time_s})
            totals["time"] += time_s
    totals["tests"] = len(cases)
    totals["failures"] = sum(1 for c in cases if c["status"] == "失败")
    totals["errors"] = sum(1 for c in cases if c["status"] == "错误")
    totals["skipped"] = sum(1 for c in cases if c["status"] == "跳过")
    return cases, totals


def write_report(cases: list[dict], totals: dict, out: Path) -> None:
    grouped: dict[str, list[dict]] = {}
    for c in cases:
        grouped.setdefault(c["class"], []).append(c)

    lines = [
        "# 自动化测试报告",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 运行环境：Python {sys.version.split()[0]}",
        f"- 用例总数：{totals['tests']}，通过 {totals['tests'] - totals['failures'] - totals['errors'] - totals['skipped']}，"
        f"失败 {totals['failures']}，错误 {totals['errors']}，跳过 {totals['skipped']}",
        f"- 总耗时：{totals['time']:.2f} 秒",
        "",
        "## 一、测试范围",
        "",
        "| 测试文件 | 覆盖内容 |",
        "| --- | --- |",
        "| tests/test_settlement.py | 一般债务利息（固定利率、分段、LPR 倍数、LPR 变动切段）、加倍部分债务利息（起算口径、基数）、清偿抵充与重新计息、分次扣划、截止日处理 |",
        "| tests/test_distribution.py | 比例分配、执行措施顺序、优先权多顺位、同顺位按比例、自定义比例、尾差、费用扣减、剩余债权 |",
        "| tests/test_rules.py | 规则加载与版本、法律依据完整性、禁止自动结论、自然人/企业法人规则命中、破产排除、人工确认 |",
        "| tests/test_review.py | 勾稽校验、重复债权、优先权遗漏、费用超限、未分配余额、遗漏案件 |",
        "| tests/test_storage.py | 落盘加密、错误口令拒绝、案件读写、快照校验、备份恢复 |",
        "| tests/test_export.py | 端到端流程、三格式导出、快照一致性、分配金额闭合 |",
        "",
        "## 二、逐项结果",
        "",
    ]
    for cls, items in grouped.items():
        lines.append(f"### {cls}")
        lines.append("")
        lines.append("| 用例 | 结果 | 耗时(s) | 备注 |")
        lines.append("| --- | --- | --- | --- |")
        for c in items:
            lines.append(f"| {c['name']} | {c['status']} | {c['time']:.3f} | {c['detail']} |")
        lines.append("")
    lines += [
        "## 三、说明",
        "",
        "1. 本报告由 `tools/make_test_report.py` 运行 pytest 后自动生成，结果可复现；",
        "2. 金额类用例的期望值均由“本金 × 年利率 ÷ 365 × 天数”手工复算，算式写在用例注释中；",
        "3. 测试通过不代表可以跳过人工审查：法律规则适用与最终分配结果仍须承办人确认。",
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    xml_path = build / "pytest-report.xml"
    code = run_tests(xml_path)
    if not xml_path.exists():
        print("未生成 junit 报告，测试可能无法收集")
        return 1
    cases, totals = parse(xml_path)
    out = ROOT / "docs" / "04_自动化测试报告.md"
    write_report(cases, totals, out)
    print(f"报告已生成：{out}")
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
