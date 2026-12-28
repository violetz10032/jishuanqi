"""手机端新手引导内容与示例数据（纯 Python，不依赖 Kivy）。

为什么单独成模块：
1. 引导文案与示例数据可以脱离图形界面测试，避免"引导打不开/示例数据算不出来"；
2. 与桌面端 app/ui/guide.py 保持同一套说明口径，但手机屏幕窄，文案按短句重排；
3. 示例数据以普通案件形式写入既有 cases 记录，不改动存储结构，可随时编辑或删除。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from ..core.models import (
    DEBTOR_NATURAL,
    PAY_AUCTION,
    PAY_SEIZURE,
    PAY_VOLUNTARY,
    Case,
    Claim,
    Payment,
    Priority,
    RateSegment,
    new_entity_id,
)

# 清偿方式：中文标签 <-> 模型值（手机端录入用中文，模型仍存英文代码）
PAYMENT_KINDS: list[tuple[str, str]] = [
    ("主动履行", PAY_VOLUNTARY),
    ("扣划", PAY_SEIZURE),
    ("拍卖变卖", PAY_AUCTION),
]
PAYMENT_KIND_TO_CODE = {label: code for label, code in PAYMENT_KINDS}
PAYMENT_CODE_TO_LABEL = {code: label for label, code in PAYMENT_KINDS}


def payment_kind_code(text: str) -> str:
    """把用户输入的方式转成模型代码：支持中文标签、英文代码，空值按主动履行。"""
    raw = (text or "").strip()
    if not raw:
        return PAY_VOLUNTARY
    if raw in PAYMENT_KIND_TO_CODE:
        return PAYMENT_KIND_TO_CODE[raw]
    lowered = raw.lower()
    for _label, code in PAYMENT_KINDS:
        if lowered == code:
            return code
    return PAY_VOLUNTARY


def payment_kind_label(code: str) -> str:
    return PAYMENT_CODE_TO_LABEL.get((code or "").strip(), "主动履行")


# 引导分页：(标题, 正文)
GUIDE_PAGES: list[tuple[str, str]] = [
    (
        "这个工具能帮你做什么",
        "执行款核算与分配辅助工具，三件事：\n\n"
        "① 算清楚：本金、一般利息、加倍部分利息、已清偿、剩余债权。\n"
        "② 分得清：按规则把到位的执行款分给各债权人。\n"
        "③ 出得来：一次生成分配方案（Word）、计算明细（Excel）、评议笔录与 PDF 分配材料。\n\n"
        "全程离线，数据只存在本机加密数据库，退出后重新打开需要口令。",
    ),
    (
        "它不做什么",
        "本工具不作出法律结论，也不代替承办人判断。\n\n"
        "规则引擎只提示「是否可能适用」并列出依据，关键法律事实（如是否已受理破产、"
        "是否涉及刑事裁判涉财产执行）必须由你选择「是 / 否」，未核实前只能出草稿／待复核材料。\n\n"
        "换句话说：算数和排版交给它，定性和把关仍然是你。",
    ),
    (
        "第一次使用，按这六步走",
        "① 新建核算：填名称、被执行人、到位执行款与截止日。\n"
        "② 添加案件与债权：可手动添加、批量粘贴，或从历史任务复制。\n"
        "③ 输入执行款：执行费用与其他扣除有默认值，特殊规则在「高级设置」里。\n"
        "④ 自动核算：点一次「开始核算」，利息、抵充与分配一次算完。\n"
        "⑤ 人工复核：按「必须处理 / 法律事实 / 金额核对」逐项勾选确认，通过后保存快照。\n"
        "⑥ 导出材料：一次生成 Word / Excel / PDF，可系统分享或另存。\n\n"
        "每一步底部都有「上一步 / 下一步」，状态会自动保存，退出后再进可接着做。",
    ),
    (
        "每个空该怎么填",
        "案号：照判决/立案信息抄全，会出现在文书里。\n"
        "被执行人：姓名或单位全称；同一人的多个案件可分别录入后一起勾选核算。\n"
        "主体类型：自然人 / 其他组织 / 企业法人，影响分配规则，别选错。\n"
        "生效日 + 履行天数：判决写「生效之日起十日内履行」就填 10 天，届满日自动推算。\n"
        "债权金额：判决本金、诉讼费等费用、固定利息分开填，不要合并。\n"
        "计息起算日：一般填生效日或届满次日；止算日不填表示算到核算截止日。\n"
        "利率：点「＋ 添加利率段」逐段填，年利率（%）与 LPR 倍数只填一个，例如 6 或 1.5；"
        "利率调整过就再加一段，起算日接上一段即可。\n"
        "清偿记录：一行一笔，格式「日期,金额,方式」，例如 2024-08-01,20000,扣划。\n"
        "优先权：只有抵押、工程款、消费者购房等情形才选，其余保持「无优先权」。",
    ),
]

# 字段速查表：(位置, 输入项, 怎么填, 示例)
FIELD_ROWS: list[tuple[str, str, str, str]] = [
    ("案件", "执行案号", "必填，照判决/立案信息抄全", "（2025）京0105执1234号"),
    ("案件", "被执行人", "姓名或单位全称", "张三"),
    ("案件", "执行法院", "文书抬头用，填法院全称", "北京市朝阳区人民法院"),
    ("案件", "主体类型", "影响适用规则：自然人/其他组织可审查参与分配；企业法人原则上不适用参与分配", "自然人"),
    ("案件", "生效日/履行天数", "判决写「十日内履行」就填 10", "2024-05-01 / 10"),
    ("案件", "届满日", "判决写明具体日期的直接填，优先于推算", "2024-05-11"),
    ("案件", "执行措施日期", "查封、扣押、冻结采取日期，审查先后顺位时须核对", "2024-06-01"),
    ("案件", "执行费用", "评估、拍卖、保管等实际支出", "500"),
    ("债权", "债权人", "申请执行人名称", "某银行北京分行"),
    ("债权", "本金/费用/固定利息", "分开填，不要合计", "100000 / 2300 / 0"),
    ("债权", "计息起算日", "一般填生效日或届满次日", "2024-05-12"),
    ("债权", "一般利息止算日", "判决约定了利息截止日才填，留空算到核算截止日", "2025-06-30"),
    ("债权", "年利率或 LPR 倍数", "两者只填一个", "6 或 1.5"),
    ("债权", "利率分段", "利率变过就再加一段，起算日接上一段", "2024-05-12 起 6%；2025-01-01 起 LPR×1.5"),
    ("债权", "清偿记录", "一行一笔：日期,金额,方式", "2024-08-01,20000,扣划"),
    ("债权", "优先权", "只有抵押等情形才选", "抵押权 / 限额 80000"),
    ("案件", "批量导入", "从 Excel/WPS 复制多行，先预览再导入", "案号,被执行人,债权人,本金,起算日,年利率"),
    ("核算", "核算截止日", "第 1 步填，一般填执行款到账日或评议日", "2025-03-31"),
    ("执行款", "到位款项", "本次可供分配的执行款总额（第 3 步填）", "60000"),
    ("执行款", "执行费用/其他扣除", "先从到位款中扣除；没有就填 0", "500 / 2300"),
    ("复核", "关键法律事实", "破产受理、刑民交叉必须选「是/否」，未核实只能出草稿", "未核实 → 否"),
    ("复核", "复核人/说明", "通过复核时留痕，写进快照与操作日志", "张三 / 已核对判决主文"),
    ("导出", "输出位置", "自动存到手机「下载/ExecFund」", "—"),
    ("导出", "快照对比", "选两份快照看合计与分配的变化", "12-31 截止 vs 03-31 截止"),
    ("设置", "操作人", "写进快照与操作日志，便于追溯", "张三"),
    ("设置", "备份导入导出", "可另存到手机文件，或从外部 .mbak 恢复", "execfund-20260331.mbak"),
]


def guide_pages() -> list[tuple[str, str]]:
    """引导分页内容：静态说明 + 由字段速查表拼出的「每个空怎么填」页。"""
    rows = ["每个空怎么填（速查，随时可以回来翻）：", ""]
    for where, field, how, sample in FIELD_ROWS:
        rows.append(f"〔{where}〕{field}\n　　{how}　例：{sample}")
    return list(GUIDE_PAGES) + [("每个空怎么填（速查）", "\n".join(rows))]


def build_sample_case() -> Case:
    """构造一条可直接核算的示例案件（用固定年利率，不依赖 LPR 参数）。"""
    claim1 = Claim(
        id=new_entity_id("CL"),
        creditor="示例银行北京分行",
        principal=Decimal("100000"),
        court_costs=Decimal("2300"),
        interest_start=date(2024, 5, 12),
        rate_segments=[RateSegment(start=date(2024, 5, 12), annual_rate=Decimal("0.06"), label="判决利率")],
        payments=[Payment(date=date(2024, 8, 1), amount=Decimal("20000"), kind=PAY_SEIZURE, note="示例：扣划")],
        priority=Priority(),
        note="示例数据：可编辑或删除",
    )
    claim2 = Claim(
        id=new_entity_id("CL"),
        creditor="示例李某",
        principal=Decimal("50000"),
        court_costs=Decimal("0"),
        interest_start=date(2024, 5, 12),
        rate_segments=[RateSegment(start=date(2024, 5, 12), annual_rate=Decimal("0.0435"), label="判决利率")],
        priority=Priority(),
        note="示例数据：可编辑或删除",
    )
    return Case(
        id=new_entity_id("CASE"),
        case_no="（2025）示例执字第001号",
        debtor="示例被执行人张三",
        debtor_type=DEBTOR_NATURAL,
        court="示例市示例区人民法院",
        judgment_no="（2024）示例民初字第888号",
        effective_date=date(2024, 5, 1),
        perform_days=10,
        expiry_date=date(2024, 5, 11),
        measure_date=date(2024, 6, 1),
        execution_fee=Decimal("500"),
        claims=[claim1, claim2],
        note="由「新手引导」生成的示例案件，可随时删除。",
    )
