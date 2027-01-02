"""新手引导：产品说明、流程步骤、逐项填写说明、示例数据。

设计原则：
- 只读取/写入既有的 cases 表（通过 repo.save_case），不新增表结构。
- 示例数据以普通案件形式写入，案号带「示例」字样，可像其他案件一样编辑或删除。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core.models import (
    DEBTOR_NATURAL,
    Claim,
    Payment,
    Priority,
    RateSegment,
    Case,
    new_entity_id,
)
from ..storage import repo

INTRO_HTML = """
<h2 style="margin:0 0 4px 0;">这个工具是做什么的</h2>
<p style="line-height:1.6;">
执行案件的执行款核算与分配辅助工具：<b>算清楚</b>（本金、一般债务利息、加倍部分债务利息、
已清偿与剩余债权）、<b>分得清</b>（按规则把到位执行款分配给各债权人）、
<b>出得来</b>（一键生成分配方案 Word、明细 Excel、PDF 与评议笔录）。全程离线，数据只存在本机加密数据库中。
</p>
<p style="line-height:1.6;color:#B45309;">
它不做法律判断：规则只提示「是否可能适用」，每条都要你逐项人工确认，最终结果由承办人审查决定。
</p>
<h3 style="margin:10px 0 4px 0;">第一次使用，按这六步走</h3>
<ol style="line-height:1.55;margin:0;padding-left:18px;">
  <li><b>① 案件与债权</b>：新增案件，填被执行人、主体类型；再「新增债权」填本金、起算日、利率。</li>
  <li><b>② 债权核算</b>：确认核算截止日，点「开始核算」，得到利息与剩余债权。</li>
  <li><b>③ 规则审查</b>：逐条把「人工确认项」勾选完（这一步不能跳）。</li>
  <li><b>④ 执行款分配</b>：填到位款项金额，选分配基数与方式，点「执行分配」。</li>
  <li><b>⑤ 结果复核</b>：确认结论为「通过」；有错误项先处理。</li>
  <li><b>⑥ 文件输出</b>：选输出目录，一键生成方案、笔录、Excel、PDF。</li>
</ol>
"""

FIELD_ROWS: list[tuple[str, str, str]] = [
    ("① 案件", "执行案号", "必填。照判决/立案信息填完整案号，会出现在文书中。", "（2025）京0105执1234号"),
    ("① 案件", "被执行人", "姓名或单位全称；同一被执行人多个案件可分别录入后一起勾选。", "张三"),
    ("① 案件", "主体类型", "自然人、其他组织：可申请参与分配，普通债权原则上按比例；企业法人（未进入破产）：按查封、扣押、冻结先后受偿。", "自然人"),
    ("① 案件", "执行法院、执行依据", "用于文书抬头，填法院全称与执行依据文号。", "北京市朝阳区人民法院"),
    ("① 案件", "生效日 + 履行天数", "按判决主文「生效之日起十日内履行」填写，程序自动推算届满日。", "2024-05-01 / 10"),
    ("① 案件", "履行期限届满日", "判决直接写明具体日期的，勾选后直接录，优先于推算值。", "2024-05-11"),
    ("① 案件", "执行措施日期", "查封、扣押、冻结日期；按顺序受偿时据此排序，建议必填。", "2024-06-01"),
    ("① 案件", "执行费用", "评估、拍卖、保管等实际支出，分配时先行扣除。", "500"),
    ("① 债权", "债权人", "申请执行人名称，一案多债权人就新增多条债权。", "某银行北京分行"),
    ("① 债权", "金额构成", "判决本金、诉讼费等费用、判决确定的固定利息，分别填，不要合计。", "100000 / 2300 / 0"),
    ("① 债权", "计息期间", "一般利息起算日必填（通常为生效日或届满次日）；止算日留空表示算到核算截止日。", "2024-05-12"),
    ("① 债权", "利率分段", "每行只填一种写法：年利率% / LPR倍数 / LPR加点%，三者互斥；多行表示分段计息。", "2024-05-12 起，年利率 6"),
    ("① 债权", "历史清偿", "每笔一行：日期、金额、方式（voluntary 主动履行 / seizure 扣划 / auction 拍卖）。", "2024-08-01, 20000, seizure"),
    ("① 债权", "优先权", "有抵押、工程款、消费者购房等优先权的才选，其余保持「无优先权」。", "抵押权 / 限额 80000"),
    ("② 核算", "核算截止日", "一般是执行款到账日或评议日；算到这一天为止。", "2025-03-31"),
    ("② 核算", "破产 / 刑事勾选", "命中会改变规则提示与受偿顺序，按案件事实勾选。", "—"),
    ("④ 分配", "到位款项", "本次可供分配的执行款总额（已扣除非本次分配部分）。", "60000"),
    ("④ 分配", "执行费、诉讼费（先扣除）", "从到位款项中先行扣除的款项，填 0 表示不扣。", "500 / 2300"),
    ("④ 分配", "分配基数", "默认「按判决确定的金钱债务（分段清偿加倍利息）」；仅在当事人另有约定时选用旧基数。", "按判决确定的金钱债务（分段清偿加倍利息）"),
    ("④ 分配", "分配方式", "默认按债权比例；按查封先后受偿时选「按顺序」。", "按债权比例"),
    ("⑥ 输出", "输出目录", "生成的 Word/Excel/PDF 存放位置，建议单独建目录便于归档。", "D:/执行款分配输出"),
]


def build_sample_case() -> Case:
    """构造一条可直接核算的示例案件（数据自洽，利率用固定年利率，不依赖 LPR）。"""
    claim1 = Claim(
        id=new_entity_id("CL"),
        creditor="示例银行北京分行",
        principal=Decimal("100000"),
        court_costs=Decimal("2300"),
        fixed_interest=Decimal("0"),
        interest_start=date(2024, 5, 12),
        rate_segments=[RateSegment(start=date(2024, 5, 12), annual_rate=Decimal("0.06"), label="判决利率")],
        payments=[Payment(date=date(2024, 8, 1), amount=Decimal("20000"), kind="seizure", note="示例：扣划")],
        priority=Priority(),
        note="示例数据：可编辑或删除",
    )
    claim2 = Claim(
        id=new_entity_id("CL"),
        creditor="示例李某",
        principal=Decimal("50000"),
        court_costs=Decimal("0"),
        fixed_interest=Decimal("0"),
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


def insert_sample_case(db) -> Case:
    case = build_sample_case()
    repo.save_case(db, case)
    return case


class GuideDialog(QDialog):
    """新手引导窗口：说明 + 填写速查 + 示例数据。"""

    def __init__(self, parent: QWidget | None = None, *, allow_sample: bool = True) -> None:
        super().__init__(parent)
        self.sample_inserted = False
        self._db = None
        self.setWindowTitle("新手引导 · 执行款核算与分配工具")
        self.resize(980, 860)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        title = QLabel("3 分钟上手")
        title.setStyleSheet("font-size:20px;font-weight:700;")
        layout.addWidget(title)

        self.browser = QTextBrowser()
        self.browser.setHtml(INTRO_HTML)
        self.browser.setOpenExternalLinks(False)
        self.browser.setMinimumHeight(340)
        layout.addWidget(self.browser, 2)

        layout.addWidget(QLabel("每个输入项怎么填（点开对应页签对照填写）"))
        self.table = QTableWidget(len(FIELD_ROWS), 4)
        self.table.setHorizontalHeaderLabels(["位置", "输入项", "怎么填", "示例"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        for row, (where, field, how, sample) in enumerate(FIELD_ROWS):
            for col, text in enumerate((where, field, how, sample)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, col, item)
        self.table.resizeRowsToContents()
        layout.addWidget(self.table, 4)

        buttons = QHBoxLayout()
        self.btn_sample = QPushButton("填入示例数据，带我走一遍")
        self.btn_sample.setProperty("primary", True)
        self.btn_sample.setVisible(allow_sample)
        self.btn_sample.clicked.connect(self._on_sample)
        buttons.addWidget(self.btn_sample)
        buttons.addStretch(1)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.button(QDialogButtonBox.Close).setText("我知道怎么用了")
        box.rejected.connect(self.reject)
        buttons.addWidget(box)
        layout.addLayout(buttons)

    def _on_sample(self) -> None:
        if self._db is not None:
            insert_sample_case(self._db)
            self.sample_inserted = True
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        """列宽确定后再按内容撑开行高，避免说明文字被截断。"""
        super().showEvent(event)
        self.table.resizeRowsToContents()

    def attach_db(self, db) -> "GuideDialog":
        self._db = db
        return self
