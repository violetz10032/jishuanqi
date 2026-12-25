"""手机端批量导入：把从 Excel/WPS 里复制的多行文字解析成案件草稿。

手机上没有稳定的文件选择与表格解析链路，因此批量导入做成「复制 → 粘贴」：
每行一条债权，先用 parse_rows 解析出可导入行与错误行，界面预览确认后再
由 apply_rows 写入，避免脏数据直接落库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from ..core.models import Case, Claim, RateSegment, new_entity_id

# 复制自表格时列之间可能是制表符、英文逗号或中文逗号；
# 必须逐字符切分，不能合并连续分隔符，否则空单元格会被吞掉导致整列左移。
SPLIT_PATTERN = re.compile(r"[\t,，;；|]")

SAMPLE_TEXT = (
    "（2024）执101号,张三,甲银行,100000,2024-01-01,6\n"
    "（2024）执101号,张三,乙公司,50000,2024-03-15,3.45\n"
    "（2024）执102号,李四,丙小贷,20000,2024-05-01,LPR1.5"
)


@dataclass
class ImportRow:
    """一行导入数据：解析成功或带错误原因。"""

    line_no: int
    raw: str
    ok: bool = True
    error: str = ""
    case_no: str = ""
    debtor: str = ""
    creditor: str = ""
    principal: Decimal = Decimal("0")
    interest_start: date | None = None
    interest_end: date | None = None
    annual_rate: Decimal | None = None
    lpr_multiple: Decimal | None = None
    lpr_term: str = "1y"

    def summary(self) -> str:
        if not self.ok:
            return f"第 {self.line_no} 行：{self.error}"
        rate = ""
        if self.annual_rate is not None:
            rate = f"　年利率 {self.annual_rate * 100:g}%"
        elif self.lpr_multiple is not None:
            rate = f"　LPR×{self.lpr_multiple}"
        return (
            f"第 {self.line_no} 行：{self.case_no} / {self.debtor} / {self.creditor}"
            f"　本金 {self.principal}{rate}"
        )


@dataclass
class ImportResult:
    rows: list[ImportRow] = field(default_factory=list)

    @property
    def ok_rows(self) -> list[ImportRow]:
        return [r for r in self.rows if r.ok]

    @property
    def bad_rows(self) -> list[ImportRow]:
        return [r for r in self.rows if not r.ok]

    def preview_text(self, limit: int = 30) -> str:
        if not self.rows:
            return "没有可解析的内容：请每行填一条债权。"
        lines = [f"可导入 {len(self.ok_rows)} 行，有问题 {len(self.bad_rows)} 行"]
        for row in self.rows[:limit]:
            lines.append(("✔ " if row.ok else "✘ ") + row.summary())
        if len(self.rows) > limit:
            lines.append(f"……还有 {len(self.rows) - limit} 行未显示")
        return "\n".join(lines)


def _parse_money(text: str) -> Decimal:
    raw = (text or "").strip().replace("元", "").replace(",", "").replace("，", "")
    if not raw:
        raise ValueError("本金为空")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"本金「{text}」不是数字") from exc
    if value <= 0:
        raise ValueError("本金必须大于 0")
    return value


def _parse_date(text: str, field_name: str) -> date | None:
    raw = (text or "").strip().replace("/", "-").replace(".", "-")
    if not raw:
        return None
    parts = raw.split("-")
    if len(parts) != 3:
        raise ValueError(f"{field_name}「{text}」格式应为 YYYY-MM-DD")
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError as exc:
        raise ValueError(f"{field_name}「{text}」不是有效日期") from exc


def _parse_rate(text: str) -> tuple[Decimal | None, Decimal | None, str]:
    """支持 6、6%、LPR1.5、LPR1.5倍、LPR5Y1.5 等常见写法。"""
    raw = (text or "").strip().replace("％", "%").replace(" ", "")
    if not raw:
        return None, None, "1y"
    upper = raw.upper()
    term = "5y" if ("5Y" in upper or "5年" in raw) else "1y"
    cleaned = (
        upper.replace("LPR", "")
        .replace("5Y", "")
        .replace("1Y", "")
        .replace("倍", "")
        .replace("%", "")
        .replace("5年", "")
        .replace("1年", "")
    )
    try:
        value = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"利率「{text}」无法识别") from exc
    if "LPR" in upper:
        if value <= 0:
            raise ValueError("LPR 倍数必须大于 0")
        return None, value, term
    if value <= 0:
        raise ValueError("年利率必须大于 0")
    # 写成 0.06 的按小数处理，写成 6 的按百分数处理
    return (value if value < 1 else value / Decimal("100")), None, "1y"


def parse_rows(text: str) -> ImportResult:
    """按行解析，表头行自动跳过，格式不对的行保留错误原因供预览。"""
    result = ImportResult()
    for line_no, raw_line in enumerate((text or "").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # 保留空字段的位置：从表格复制时空单元格不能直接丢弃，否则后面的列会整体左移
        parts = [p.strip() for p in SPLIT_PATTERN.split(line)]
        while parts and parts[-1] == "":
            parts.pop()
        if "案号" in line and ("被执行人" in line or "本金" in line):
            # 表头（如「案号,被执行人,债权人,本金,起算日,年利率」）直接跳过
            continue
        row = ImportRow(line_no=line_no, raw=line)
        try:
            if len(parts) < 4:
                raise ValueError("至少要有 4 列：案号,被执行人,债权人,本金（空列也要保留逗号）")
            if not parts[0]:
                raise ValueError("案号为空：请保留该列位置，或在表格中补填案号")
            if not parts[2]:
                raise ValueError("债权人为空：请保留该列位置，或在表格中补填债权人")
            row.case_no = parts[0]
            row.debtor = parts[1]
            row.creditor = parts[2]
            row.principal = _parse_money(parts[3])
            row.interest_start = _parse_date(parts[4], "起算日") if len(parts) > 4 else None
            if len(parts) > 5:
                row.annual_rate, row.lpr_multiple, row.lpr_term = _parse_rate(parts[5])
            row.interest_end = _parse_date(parts[6], "止算日") if len(parts) > 6 else None
            if row.interest_end and row.interest_start and row.interest_end < row.interest_start:
                raise ValueError("止算日不能早于起算日")
        except ValueError as exc:
            row.ok = False
            row.error = str(exc)
        result.rows.append(row)
    return result


def apply_rows(controller, rows: list[ImportRow]) -> tuple[int, int]:
    """把解析成功的行写入存储：同一「案号+被执行人」自动合并为一个案件。

    返回 (新增案件数, 新增债权数)。失败的行走 Preview，不会被传进来。
    """
    existing: dict[tuple[str, str], Case] = {
        ((c.case_no or "").strip(), (c.debtor or "").strip()): c for c in controller.repo.list_cases()
    }
    new_cases = 0
    new_claims = 0
    touched: dict[str, Case] = {}
    for row in rows:
        if not row.ok:
            continue
        key = (row.case_no.strip(), row.debtor.strip())
        case = existing.get(key)
        if case is None:
            case = Case(id=new_entity_id("CASE"), case_no=row.case_no.strip() or "新案件", debtor=row.debtor.strip())
            controller.repo.save_case(case)
            existing[key] = case
            new_cases += 1
        segments: list[RateSegment] = []
        if row.interest_start and (row.annual_rate is not None or row.lpr_multiple is not None):
            segments.append(
                RateSegment(
                    start=row.interest_start,
                    end=row.interest_end,
                    annual_rate=row.annual_rate,
                    lpr_multiple=row.lpr_multiple,
                    lpr_term=row.lpr_term,
                )
            )
        case.claims.append(
            Claim(
                id=new_entity_id("CL"),
                creditor=row.creditor.strip() or "未命名债权人",
                principal=row.principal,
                rate_segments=segments,
                interest_start=row.interest_start,
                interest_end=row.interest_end,
            )
        )
        new_claims += 1
        touched[case.id] = case
    for case in touched.values():
        controller.repo.save_case(case)
    controller.repo.log("批量导入", "粘贴导入", f"案件 {new_cases} 个，债权 {new_claims} 条")
    controller.refresh()
    return new_cases, new_claims
