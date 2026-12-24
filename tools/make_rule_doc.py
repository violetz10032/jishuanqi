"""由 rules.json 生成 docs/06_法律规则与依据清单.md，保证文档与配置一致。"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.rules.engine import RuleSet  # noqa: E402


def main() -> int:
    rs = RuleSet.load()
    out = ROOT / "docs" / "06_法律规则与依据清单.md"
    lines = [
        "# 法律规则与依据清单",
        "",
        f"- 规则版本：{rs.version}　更新日期：{rs.updated_at}",
        f"- 规则文件：`app/rules/rules.json`　SHA-256：`{rs.fingerprint}`",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        "",
        "> 本清单由 `tools/make_rule_doc.py` 从配置直接生成，与程序运行时使用的规则完全一致。",
        "> 所有规则的 `auto_conclusion` 均为 false：程序只提示适用条件，不作出法律结论。",
        "",
        "## 一、规则总览",
        "",
        "| 编号 | 名称 | 类别 | 版本 | 生效日 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in rs.rules:
        lines.append(f"| {r.id} | {r.title} | {r.category} | {r.version} | {r.effective_date} |")

    lines += ["", "## 二、逐条规则", ""]
    for r in rs.rules:
        lines += [
            f"### {r.id} {r.title}",
            "",
            f"- **版本**：{r.version}　**生效日期**：{r.effective_date}　**类别**：{r.category}",
            f"- **复核等级**：{r.review_level}　**条文核验日期**：{r.source_verified_date or '待法律核验'}",
            f"- **必需事实**：{'、'.join(r.required_facts) if r.required_facts else '无'}",
            f"- **摘要**：{r.summary}",
            "",
            "**法律依据**",
            "",
        ]
        for b in r.legal_basis:
            lines.append(f"- {b.source}{b.article}")
            if b.text:
                lines.append(f"  > {b.text}")
        lines += ["", "**适用条件（人工审读口径）**", ""]
        lines += [f"- {item}" for item in r.applicable_conditions] or ["- 未声明"]
        lines += ["", "**排除 / 不适用情形**", ""]
        lines += [f"- {item}" for item in r.excluded_conditions] or ["- 未声明"]
        lines += ["", "**适用条件（机器求值）**", "", "```json"]
        lines.append(json.dumps(r.applies_when, ensure_ascii=False, indent=2))
        lines += ["```", "", "**排除条件**", "", "```json"]
        lines.append(json.dumps(r.excludes_when, ensure_ascii=False, indent=2))
        lines += ["```", "", "**人工确认项**", ""]
        for i, item in enumerate(r.manual_confirm, 1):
            lines.append(f"{i}. {item}")
        lines += [
            "",
            f"**提示结论模板**：{r.conclusion_template}",
            "",
            f"**注意事项**：{r.notes}",
            "",
        ]

    lines += ["## 三、默认优先权顺位（仅供参考，须人工确认）", "", "| 顺位 | 类型 | 法律依据 | 说明 |", "| --- | --- | --- | --- |"]
    for item in rs.priority_chain():
        lines.append(
            f"| {item.get('rank')} | {item.get('label')} | {item.get('basis')} | {item.get('note', '')} |"
        )
    lines += [
        "",
        "> 顺位表是本工具给出的**参考排列**，不同优先权之间的竞合（尤其是建设工程价款、抵押权、商品房消费者、税收）在实务中存在争议，必须逐案判断。",
        "",
        "## 四、免责声明",
        "",
        rs.disclaimer,
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"已生成 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
