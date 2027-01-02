"""对话框：债权编辑、口令、确认。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.models import (
    LENDING_TYPE_LABELS,
    PRIORITY_LABELS,
    Claim,
    ExclusionPeriod,
    Payment,
    Priority,
    RateSegment,
    new_entity_id,
)


def parse_money(text: str, field: str = "金额") -> Decimal:
    raw = (text or "").strip().replace(",", "").replace("，", "")
    if raw == "":
        return Decimal("0")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{field}不是有效数字：{text}") from exc
    if value < 0:
        raise ValueError(f"{field}不能为负数")
    return value


def parse_rate_percent(text: str, field: str = "年利率") -> Decimal | None:
    raw = (text or "").strip().replace("%", "")
    if raw == "":
        return None
    try:
        value = Decimal(raw) / Decimal("100")
    except InvalidOperation as exc:
        raise ValueError(f"{field}不是有效数字：{text}") from exc
    return value


def parse_decimal(text: str, field: str) -> Decimal | None:
    raw = (text or "").strip()
    if raw == "":
        return None
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{field}不是有效数字：{text}") from exc


def parse_date(text: str, field: str = "日期") -> date | None:
    raw = (text or "").strip().replace("/", "-").replace(".", "-")
    if raw == "":
        return None
    parts = raw.split("-")
    if len(parts) != 3:
        raise ValueError(f"{field}格式应为 YYYY-MM-DD：{text}")
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError as exc:
        raise ValueError(f"{field}不是有效日期：{text}") from exc


class PassphraseDialog(QDialog):
    """设置或输入数据库口令。"""

    def __init__(self, is_new: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.is_new = is_new
        self.setWindowTitle("新建加密数据库" if is_new else "打开加密数据库")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        tip = QLabel(
            "数据库将使用 SQLCipher 加密。口令仅保存在内存中，不写入磁盘。\n"
            "忘记口令将无法恢复数据，请务必自行妥善保管。"
            if is_new
            else "请输入数据库口令。口令错误将无法打开数据库。"
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        form = QFormLayout()
        self.pw1 = QLineEdit()
        self.pw1.setEchoMode(QLineEdit.Password)
        form.addRow("口令：", self.pw1)
        self.pw2 = QLineEdit()
        self.pw2.setEchoMode(QLineEdit.Password)
        if is_new:
            form.addRow("确认口令：", self.pw2)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        pw = self.pw1.text()
        if len(pw) < 6:
            QMessageBox.warning(self, "提示", "口令至少 6 位")
            return
        if self.is_new and pw != self.pw2.text():
            QMessageBox.warning(self, "提示", "两次输入的口令不一致")
            return
        self.accept()

    def passphrase(self) -> str:
        return self.pw1.text()


class ChangePassphraseDialog(QDialog):
    """修改数据库口令对话框。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("修改数据库口令")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        tip = QLabel("修改口令后会重新生成加密盐并重加密数据库。请务必妥善保管新口令。")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        form = QFormLayout()
        self.old_pw = QLineEdit()
        self.old_pw.setEchoMode(QLineEdit.Password)
        self.new_pw1 = QLineEdit()
        self.new_pw1.setEchoMode(QLineEdit.Password)
        self.new_pw2 = QLineEdit()
        self.new_pw2.setEchoMode(QLineEdit.Password)
        form.addRow("原口令：", self.old_pw)
        form.addRow("新口令：", self.new_pw1)
        form.addRow("确认新口令：", self.new_pw2)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        if not self.old_pw.text():
            QMessageBox.warning(self, "提示", "请输入原口令")
            return
        if len(self.new_pw1.text()) < 6:
            QMessageBox.warning(self, "提示", "新口令至少 6 位")
            return
        if self.new_pw1.text() != self.new_pw2.text():
            QMessageBox.warning(self, "提示", "两次输入的新口令不一致")
            return
        self.accept()

    def values(self) -> tuple[str, str]:
        return self.old_pw.text(), self.new_pw1.text()


class ClaimDialog(QDialog):
    """录入 / 编辑一条债权。"""

    SEG_HEADERS = ["起始日", "截止日(可空)", "年利率%", "LPR倍数", "LPR加点%", "LPR期限(1y/5y)", "备注", "连续违约金(是/否)"]
    PAY_HEADERS = ["日期", "金额", "方式", "备注"]

    def __init__(self, claim: Claim | None = None, case_id: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑债权" if claim else "新增债权")
        self.resize(900, 720)
        self._claim = claim
        self._case_id = case_id

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8)

        tip = QLabel(
            "填写要点：① 三种利率写法（年利率% / LPR 倍数 / LPR 加点%）每行只填一种；"
            "② 有多次扣划就按行录入清偿记录；③ 没有优先权的保持「无优先权」即可。"
        )
        tip.setWordWrap(True)
        tip.setMinimumHeight(40)
        tip.setStyleSheet("color:#5A6072;")
        outer.addWidget(tip)

        # 内容较多，放进滚动区，保证 1366×768 等小屏也能完整填写
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # ---- 基本信息 ----
        info_box = QGroupBox("基本信息")
        form = QFormLayout(info_box)
        self.ed_creditor = QLineEdit()
        self.ed_creditor.setPlaceholderText("申请执行人名称")
        form.addRow("债权人：", self.ed_creditor)

        row = QHBoxLayout()
        self.ed_principal = QLineEdit("0")
        self.ed_principal.setToolTip("判决主文确定的本金金额，不含利息")
        self.ed_costs = QLineEdit("0")
        self.ed_costs.setToolTip("诉讼费、保全费等判决确定的费用，分配时计入实现债权费用")
        self.ed_fixed = QLineEdit("0")
        self.ed_fixed.setToolTip("判决直接确定的固定利息金额（非按利率计算的利息）")
        row.addWidget(QLabel("判决本金")); row.addWidget(self.ed_principal)
        row.addWidget(QLabel("诉讼费等费用")); row.addWidget(self.ed_costs)
        row.addWidget(QLabel("判决确定固定利息")); row.addWidget(self.ed_fixed)
        form.addRow("金额构成：", self._wrap(row))

        row_pen = QHBoxLayout()
        self.ed_fixed_penalty = QLineEdit("0")
        self.ed_fixed_penalty.setToolTip("内部办案参考（第20条）：固定数额违约金计入加倍部分债务利息基数")
        self.ed_cont_penalty = QLineEdit("0")
        self.ed_cont_penalty.setToolTip("内部办案参考（第20条）：按比率连续计算的违约金已核算额，不计入加倍部分债务利息基数")
        row_pen.addWidget(QLabel("固定违约金")); row_pen.addWidget(self.ed_fixed_penalty)
        row_pen.addWidget(QLabel("连续违约金(已核算)")); row_pen.addWidget(self.ed_cont_penalty)
        form.addRow("违约金(参考)：", self._wrap(row_pen))

        row2 = QHBoxLayout()
        self.ed_istart = QLineEdit()
        self.ed_istart.setPlaceholderText("YYYY-MM-DD，如 2024-05-12")
        self.ed_istart.setToolTip("一般利息起算日，通常为判决生效日或履行期限届满次日，必填")
        self.ed_iend = QLineEdit()
        self.ed_iend.setPlaceholderText("留空表示计至截止日")
        self.ed_stop_date = QLineEdit()
        self.ed_stop_date.setPlaceholderText("YYYY-MM-DD（自该日起停息，不含当日）")
        self.ed_stop_date.setToolTip("全部利息停止日：不含当日，自该日起停止计算一般利息与加倍利息")
        row2.addWidget(QLabel("一般利息起算日")); row2.addWidget(self.ed_istart)
        row2.addWidget(QLabel("一般利息止算日")); row2.addWidget(self.ed_iend)
        form.addRow("计息期间：", self._wrap(row2))
        form.addRow("全部利息停止日：", self.ed_stop_date)
        row_g = QHBoxLayout()
        self.chk_guarantee = QCheckBox("属担保债务（内部参考：主债务人破产受理后停息）")
        self.ed_pd_bk_date = QLineEdit()
        self.ed_pd_bk_date.setPlaceholderText("主债务人破产受理日 YYYY-MM-DD（不含当日）")
        row_g.addWidget(self.chk_guarantee); row_g.addWidget(self.ed_pd_bk_date)
        form.addRow("担保破产停息：", self._wrap(row_g))

        row_cap = QHBoxLayout()
        self.cb_lending_type = QComboBox()
        for key, label in LENDING_TYPE_LABELS.items():
            self.cb_lending_type.addItem(label, key)
        self.ed_cap_rate = QLineEdit()
        self.ed_cap_rate.setPlaceholderText("上限年利率%（如 24）")
        self.cb_cap_day_basis = QComboBox()
        self.cb_cap_day_basis.addItem("沿用全局", None)
        self.cb_cap_day_basis.addItem("365日", 365)
        self.cb_cap_day_basis.addItem("360日", 360)
        cap_tip = "内部办案参考：一般利息+加倍利息超上限部分不计加倍利息（不调减一般利息），不得作为法律依据写入分配方案"
        self.cb_lending_type.setToolTip(cap_tip)
        self.ed_cap_rate.setToolTip(cap_tip)
        self.cb_cap_day_basis.setToolTip(cap_tip)
        row_cap.addWidget(self.cb_lending_type)
        row_cap.addWidget(self.ed_cap_rate)
        row_cap.addWidget(self.cb_cap_day_basis)
        form.addRow("借贷利率上限：", self._wrap(row_cap))

        self.cb_base_fixed = QCheckBox("以判决本金固定为计息基数（不随清偿减少）")
        form.addRow("", self.cb_base_fixed)
        root.addWidget(info_box)

        # ---- 利率分段 ----
        seg_box = QGroupBox("利率分段（年利率、LPR 倍数、LPR 加点三者填其一）")
        seg_layout = QVBoxLayout(seg_box)
        self.tb_seg = QTableWidget(0, len(self.SEG_HEADERS))
        self.tb_seg.setHorizontalHeaderLabels(self.SEG_HEADERS)
        seg_tips = [
            "该段计息起始日，必填，如 2024-05-12",
            "该段结束日，留空表示延续到下一分段或核算截止日",
            "年利率，填百分数，如 6 表示年利率 6%",
            "LPR 倍数，如 1.5 表示一年期 LPR 的 1.5 倍",
            "LPR 加点，填百分点数，如 3.5 表示 LPR+3.5%",
            "LPR 品种：1y 一年期 / 5y 五年期以上",
            "备注，如「判决主文第一项」",
            "内部办案参考：填「是」表示按比率连续计算的违约金，不计入加倍利息基数",
        ]
        for col, text in enumerate(seg_tips):
            self.tb_seg.horizontalHeaderItem(col).setToolTip(text)
        self.tb_seg.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        seg_layout.addWidget(self.tb_seg)
        seg_btns = QHBoxLayout()
        btn_add_seg = QPushButton("增加分段")
        btn_del_seg = QPushButton("删除选中分段")
        btn_add_seg.clicked.connect(lambda: self.tb_seg.insertRow(self.tb_seg.rowCount()))
        btn_del_seg.clicked.connect(lambda: self._remove_row(self.tb_seg))
        seg_btns.addWidget(btn_add_seg); seg_btns.addWidget(btn_del_seg); seg_btns.addStretch(1)
        seg_layout.addLayout(seg_btns)
        root.addWidget(seg_box)

        # ---- 加倍利息排除区间 ----
        ex_box = QGroupBox("加倍利息排除区间（闭区间，法释〔2014〕8号第3条：非因被执行人申请的中止、暂缓执行期间等）")
        ex_layout = QVBoxLayout(ex_box)
        self.tb_ex = QTableWidget(0, 3)
        self.tb_ex.setHorizontalHeaderLabels(["起始日", "截止日", "原因"])
        self.tb_ex.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        ex_layout.addWidget(self.tb_ex)
        ex_btns = QHBoxLayout()
        btn_add_ex = QPushButton("增加排除区间")
        btn_del_ex = QPushButton("删除选中区间")
        btn_add_ex.clicked.connect(lambda: self.tb_ex.insertRow(self.tb_ex.rowCount()))
        btn_del_ex.clicked.connect(lambda: self._remove_row(self.tb_ex))
        ex_btns.addWidget(btn_add_ex); ex_btns.addWidget(btn_del_ex); ex_btns.addStretch(1)
        ex_layout.addLayout(ex_btns)
        root.addWidget(ex_box)

        # ---- 清偿记录 ----
        pay_box = QGroupBox("历史清偿记录（含分次扣划）")
        pay_layout = QVBoxLayout(pay_box)
        self.tb_pay = QTableWidget(0, len(self.PAY_HEADERS))
        self.tb_pay.setHorizontalHeaderLabels(self.PAY_HEADERS)
        pay_tips = [
            "清偿日期，如 2024-08-01",
            "本次清偿/扣划金额，单位：元",
            "方式：voluntary 主动履行 / seizure 扣划、提取 / auction 拍卖变卖或抵债",
            "备注，如「扣划银行存款」",
        ]
        for col, text in enumerate(pay_tips):
            self.tb_pay.horizontalHeaderItem(col).setToolTip(text)
        self.tb_pay.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        pay_layout.addWidget(self.tb_pay)
        pay_btns = QHBoxLayout()
        btn_add_pay = QPushButton("增加清偿")
        btn_del_pay = QPushButton("删除选中清偿")
        btn_add_pay.clicked.connect(lambda: self._add_payment_row())
        btn_del_pay.clicked.connect(lambda: self._remove_row(self.tb_pay))
        pay_btns.addWidget(btn_add_pay); pay_btns.addWidget(btn_del_pay); pay_btns.addStretch(1)
        pay_layout.addLayout(pay_btns)
        root.addWidget(pay_box)

        # ---- 优先权 ----
        pri_box = QGroupBox("优先权 / 担保物权")
        pf = QFormLayout(pri_box)
        self.cb_priority = QComboBox()
        for key, label in PRIORITY_LABELS.items():
            self.cb_priority.addItem(label, key)
        pf.addRow("类型：", self.cb_priority)
        prow = QHBoxLayout()
        self.ed_secured = QLineEdit()
        self.ed_secured.setPlaceholderText("优先受偿限额，留空表示按全部剩余债权")
        self.ed_subject = QLineEdit()
        self.ed_subject.setPlaceholderText("担保物 / 工程名称")
        prow.addWidget(QLabel("限额")); prow.addWidget(self.ed_secured)
        prow.addWidget(QLabel("标的")); prow.addWidget(self.ed_subject)
        pf.addRow("", self._wrap(prow))
        prow2 = QHBoxLayout()
        self.cb_registered = QCheckBox("已办理登记")
        self.sp_rank = QDoubleSpinBox()
        self.sp_rank.setRange(0, 999)
        self.sp_rank.setDecimals(0)
        self.sp_rank.setSpecialValueText("按规则")
        self.sp_rank.setValue(0)
        prow2.addWidget(self.cb_registered)
        prow2.addWidget(QLabel("人工指定顺位")); prow2.addWidget(self.sp_rank); prow2.addStretch(1)
        pf.addRow("", self._wrap(prow2))
        self.cb_overdue_unclaimed = QCheckBox("已知优先权人逾期未申请（内部参考：份额预留、不列为发放）")
        pf.addRow("", self.cb_overdue_unclaimed)
        root.addWidget(pri_box)

        self.ed_note = QTextEdit()
        self.ed_note.setMaximumHeight(60)
        self.ed_note.setPlaceholderText("备注（如判决主文原文、计息特别说明）")
        root.addWidget(self.ed_note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        if claim:
            self._load(claim)

    @staticmethod
    def _wrap(layout: QHBoxLayout) -> QWidget:
        w = QWidget()
        w.setLayout(layout)
        return w

    def _remove_row(self, table: QTableWidget) -> None:
        rows = sorted({i.row() for i in table.selectedIndexes()}, reverse=True)
        for r in rows:
            table.removeRow(r)

    def _add_payment_row(self) -> None:
        r = self.tb_pay.rowCount()
        self.tb_pay.insertRow(r)
        self.tb_pay.setItem(r, 2, QTableWidgetItem("voluntary"))

    # ---------- 载入与回填 ----------
    def _load(self, claim: Claim) -> None:
        self.ed_creditor.setText(claim.creditor)
        self.ed_principal.setText(str(claim.principal))
        self.ed_costs.setText(str(claim.court_costs))
        self.ed_fixed.setText(str(claim.fixed_interest))
        self.ed_fixed_penalty.setText(str(claim.fixed_penalty))
        self.ed_cont_penalty.setText(str(claim.continuous_penalty))
        self.ed_istart.setText(claim.interest_start.isoformat() if claim.interest_start else "")
        self.ed_iend.setText(claim.interest_end.isoformat() if claim.interest_end else "")
        self.ed_stop_date.setText(claim.interest_stop_date.isoformat() if claim.interest_stop_date else "")
        self.chk_guarantee.setChecked(bool(claim.is_guarantee_claim))
        self.ed_pd_bk_date.setText(
            claim.principal_debtor_bankruptcy_date.isoformat() if claim.principal_debtor_bankruptcy_date else ""
        )
        lt_idx = self.cb_lending_type.findData(claim.lending_type)
        if lt_idx >= 0:
            self.cb_lending_type.setCurrentIndex(lt_idx)
        if claim.interest_cap_annual_rate is not None:
            pct = format(claim.interest_cap_annual_rate * Decimal("100"), "f")
            pct = pct.rstrip("0").rstrip(".") if "." in pct else pct
            self.ed_cap_rate.setText(pct)
        else:
            self.ed_cap_rate.setText("")
        cb_idx = self.cb_cap_day_basis.findData(claim.interest_cap_day_basis)
        if cb_idx >= 0:
            self.cb_cap_day_basis.setCurrentIndex(cb_idx)
        self.cb_base_fixed.setChecked(claim.interest_base_fixed)

        for seg in claim.rate_segments:
            r = self.tb_seg.rowCount()
            self.tb_seg.insertRow(r)
            self.tb_seg.setItem(r, 0, QTableWidgetItem(seg.start.isoformat()))
            self.tb_seg.setItem(r, 1, QTableWidgetItem(seg.end.isoformat() if seg.end else ""))
            self.tb_seg.setItem(r, 2, QTableWidgetItem(f"{seg.annual_rate * 100}" if seg.annual_rate is not None else ""))
            self.tb_seg.setItem(r, 3, QTableWidgetItem(str(seg.lpr_multiple) if seg.lpr_multiple is not None else ""))
            self.tb_seg.setItem(r, 4, QTableWidgetItem(f"{seg.lpr_plus * 100}" if seg.lpr_plus is not None else ""))
            self.tb_seg.setItem(r, 5, QTableWidgetItem(seg.lpr_term or "1y"))
            self.tb_seg.setItem(r, 6, QTableWidgetItem(seg.label))
            self.tb_seg.setItem(r, 7, QTableWidgetItem("是" if seg.is_continuous_penalty else "否"))

        for ex in claim.double_exclusions:
            r = self.tb_ex.rowCount()
            self.tb_ex.insertRow(r)
            self.tb_ex.setItem(r, 0, QTableWidgetItem(ex.start.isoformat()))
            self.tb_ex.setItem(r, 1, QTableWidgetItem(ex.end.isoformat()))
            self.tb_ex.setItem(r, 2, QTableWidgetItem(ex.reason))

        for pay in claim.payments:
            r = self.tb_pay.rowCount()
            self.tb_pay.insertRow(r)
            self.tb_pay.setItem(r, 0, QTableWidgetItem(pay.date.isoformat()))
            self.tb_pay.setItem(r, 1, QTableWidgetItem(str(pay.amount)))
            self.tb_pay.setItem(r, 2, QTableWidgetItem(pay.kind))
            self.tb_pay.setItem(r, 3, QTableWidgetItem(pay.note))

        idx = self.cb_priority.findData(claim.priority.type)
        if idx >= 0:
            self.cb_priority.setCurrentIndex(idx)
        self.ed_secured.setText(str(claim.priority.secured_amount) if claim.priority.secured_amount is not None else "")
        self.ed_subject.setText(claim.priority.subject)
        self.cb_registered.setChecked(bool(claim.priority.registered))
        self.cb_overdue_unclaimed.setChecked(bool(claim.priority.overdue_unclaimed))
        if claim.priority.rank is not None:
            self.sp_rank.setValue(claim.priority.rank)
        self.ed_note.setPlainText(claim.note)

    # ---------- 收集 ----------
    def _collect(self) -> Claim:
        if not self.ed_creditor.text().strip():
            raise ValueError("请填写债权人名称")

        segments: list[RateSegment] = []
        for r in range(self.tb_seg.rowCount()):
            cells = [self._cell(self.tb_seg, r, c) for c in range(8)]
            if not any(cells):
                continue
            start = parse_date(cells[0], "分段起始日")
            if start is None:
                raise ValueError(f"第 {r + 1} 行分段缺少起始日")
            end = parse_date(cells[1], "分段截止日")
            annual = parse_rate_percent(cells[2], "年利率")
            mult = parse_decimal(cells[3], "LPR 倍数")
            plus = parse_rate_percent(cells[4], "LPR 加点")
            lpr_term = (cells[5] or "1y").lower()
            if lpr_term in ("5", "5年", "五年", "五年期", "5年期"):
                lpr_term = "5y"
            elif lpr_term in ("1", "1年", "一年", "一年期", "1年期"):
                lpr_term = "1y"
            filled = [x for x in (annual, mult, plus) if x is not None]
            if len(filled) != 1:
                raise ValueError(f"第 {r + 1} 行分段必须且只能填写年利率 / LPR倍数 / LPR加点 中的一项")
            is_cont_pen = cells[7] in ("是", "1", "true", "True", "yes", "Y")
            segments.append(
                RateSegment(
                    start=start,
                    end=end,
                    annual_rate=annual,
                    lpr_multiple=mult,
                    lpr_plus=plus,
                    lpr_term=lpr_term,
                    label=cells[6],
                    is_continuous_penalty=is_cont_pen,
                )
            )

        double_exclusions: list[ExclusionPeriod] = []
        for r in range(self.tb_ex.rowCount()):
            cells = [self._cell(self.tb_ex, r, c) for c in range(3)]
            if not any(cells):
                continue
            ex_start = parse_date(cells[0], "排除起始日")
            ex_end = parse_date(cells[1], "排除截止日")
            if ex_start is None or ex_end is None:
                raise ValueError(f"第 {r + 1} 行排除区间缺少起始日或截止日")
            double_exclusions.append(ExclusionPeriod(start=ex_start, end=ex_end, reason=cells[2]))

        payments: list[Payment] = []
        for r in range(self.tb_pay.rowCount()):
            cells = [self._cell(self.tb_pay, r, c) for c in range(4)]
            if not any(cells):
                continue
            day = parse_date(cells[0], "清偿日期")
            if day is None:
                raise ValueError(f"第 {r + 1} 行清偿缺少日期")
            amount = parse_money(cells[1], "清偿金额")
            payments.append(Payment(date=day, amount=amount, kind=cells[2] or "voluntary", note=cells[3]))

        priority_type = self.cb_priority.currentData()
        rank_text = self.sp_rank.value()
        old_p = self._claim.priority if self._claim else None
        priority = Priority(
            type=priority_type,
            secured_amount=parse_money(self.ed_secured.text(), "优先受偿限额") if self.ed_secured.text().strip() else None,
            subject=self.ed_subject.text().strip(),
            registered=self.cb_registered.isChecked() or None,
            rank=int(rank_text) if rank_text else None,
            note=old_p.note if old_p else "",
            asset_id=old_p.asset_id if old_p else "",
            registration_date=old_p.registration_date if old_p else None,
            scope=old_p.scope if old_p else "",
            verified=old_p.verified if old_p else False,
            verification=dict(old_p.verification) if old_p else {},
            holder=old_p.holder if old_p else "",
            third_party_security=old_p.third_party_security if old_p else False,
            overdue_unclaimed=self.cb_overdue_unclaimed.isChecked(),
        )

        return Claim(
            id=self._claim.id if self._claim else new_entity_id("CL"),
            creditor=self.ed_creditor.text().strip(),
            principal=parse_money(self.ed_principal.text(), "判决本金"),
            court_costs=parse_money(self.ed_costs.text(), "诉讼费等费用"),
            fixed_interest=parse_money(self.ed_fixed.text(), "判决确定固定利息"),
            fixed_penalty=parse_money(self.ed_fixed_penalty.text(), "固定违约金"),
            continuous_penalty=parse_money(self.ed_cont_penalty.text(), "连续违约金"),
            rate_segments=segments,
            interest_start=parse_date(self.ed_istart.text(), "一般利息起算日"),
            interest_end=parse_date(self.ed_iend.text(), "一般利息止算日"),
            payments=payments,
            priority=priority,
            note=self.ed_note.toPlainText().strip(),
            interest_base_fixed=self.cb_base_fixed.isChecked(),
            double_exclusions=double_exclusions,
            interest_stop_date=parse_date(self.ed_stop_date.text(), "全部利息停止日"),
            is_guarantee_claim=self.chk_guarantee.isChecked(),
            principal_debtor_bankruptcy_date=parse_date(self.ed_pd_bk_date.text(), "主债务人破产受理日"),
            lending_type=self.cb_lending_type.currentData() or "",
            interest_cap_annual_rate=parse_rate_percent(self.ed_cap_rate.text(), "利率上限年利率"),
            interest_cap_day_basis=self.cb_cap_day_basis.currentData(),
        )

    @staticmethod
    def _cell(table: QTableWidget, row: int, col: int) -> str:
        item = table.item(row, col)
        return item.text().strip() if item else ""

    def _on_accept(self) -> None:
        try:
            self._result = self._collect()
        except ValueError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return
        self.accept()

    def result_claim(self) -> Claim:
        return self._result
