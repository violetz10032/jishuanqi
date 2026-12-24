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
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.models import (
    EXCLUSION_TYPE_LABELS,
    PRIORITY_LABELS,
    PRIORITY_REVIEW_LABELS,
    PRIORITY_REVIEW_PENDING,
    Claim,
    DoubleInterestExclusion,
    Installment,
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

    SEG_HEADERS = ["起始日", "截止日(可空)", "年利率%", "LPR倍数", "LPR加点%", "LPR期限(1y/5y)", "备注"]
    PAY_HEADERS = ["日期", "金额", "方式", "备注"]
    INST_HEADERS = ["履行期限届满日", "该期应履行金额"]
    EXCL_HEADERS = ["起始日", "截止日(可空)", "不计息类型", "法律依据", "证明材料", "审查状态"]

    def __init__(
        self,
        claim: Claim | None = None,
        case_id: str = "",
        parent: QWidget | None = None,
        assets: list | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑债权" if claim else "新增债权")
        self.resize(860, 760)
        self._claim = claim
        self._case_id = case_id
        self._assets = list(assets or [])

        root = QVBoxLayout(self)

        # ---- 基本信息 ----
        info_box = QGroupBox("基本信息")
        form = QFormLayout(info_box)
        self.ed_creditor = QLineEdit()
        form.addRow("债权人：", self.ed_creditor)

        row = QHBoxLayout()
        self.ed_principal = QLineEdit("0")
        self.ed_costs = QLineEdit("0")
        self.ed_fixed = QLineEdit("0")
        row.addWidget(QLabel("判决本金")); row.addWidget(self.ed_principal)
        row.addWidget(QLabel("诉讼费等费用")); row.addWidget(self.ed_costs)
        row.addWidget(QLabel("判决确定固定利息")); row.addWidget(self.ed_fixed)
        form.addRow("金额构成：", self._wrap(row))

        row2 = QHBoxLayout()
        self.ed_istart = QLineEdit()
        self.ed_istart.setPlaceholderText("YYYY-MM-DD")
        self.ed_iend = QLineEdit()
        self.ed_iend.setPlaceholderText("留空表示计至截止日")
        row2.addWidget(QLabel("一般利息起算日")); row2.addWidget(self.ed_istart)
        row2.addWidget(QLabel("一般利息止算日")); row2.addWidget(self.ed_iend)
        form.addRow("计息期间：", self._wrap(row2))

        self.cb_base_fixed = QCheckBox("以判决本金固定为计息基数（不随清偿减少）")
        form.addRow("", self.cb_base_fixed)
        root.addWidget(info_box)

        # ---- 利率分段 ----
        seg_box = QGroupBox("利率分段（年利率、LPR 倍数、LPR 加点三者填其一）")
        seg_layout = QVBoxLayout(seg_box)
        self.tb_seg = QTableWidget(0, len(self.SEG_HEADERS))
        self.tb_seg.setHorizontalHeaderLabels(self.SEG_HEADERS)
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

        # ---- 清偿记录 ----
        pay_box = QGroupBox("历史清偿记录（含分次扣划）")
        pay_layout = QVBoxLayout(pay_box)
        self.tb_pay = QTableWidget(0, len(self.PAY_HEADERS))
        self.tb_pay.setHorizontalHeaderLabels(self.PAY_HEADERS)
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

        # ---- 分期履行 ----
        inst_box = QGroupBox("分期履行（生效文书确定分期时填写，每期各自起算加倍利息）")
        inst_layout = QVBoxLayout(inst_box)
        self.tb_inst = QTableWidget(0, len(self.INST_HEADERS))
        self.tb_inst.setHorizontalHeaderLabels(self.INST_HEADERS)
        self.tb_inst.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        inst_layout.addWidget(self.tb_inst)
        inst_btns = QHBoxLayout()
        btn_add_inst = QPushButton("增加一期")
        btn_del_inst = QPushButton("删除选中分期")
        btn_add_inst.clicked.connect(lambda: self.tb_inst.insertRow(self.tb_inst.rowCount()))
        btn_del_inst.clicked.connect(lambda: self._remove_row(self.tb_inst))
        inst_btns.addWidget(btn_add_inst); inst_btns.addWidget(btn_del_inst); inst_btns.addStretch(1)
        inst_layout.addLayout(inst_btns)
        root.addWidget(inst_box)

        # ---- 不计息期间 ----
        excl_box = QGroupBox("加倍利息不计息期间（仅“已核实成立”的期间会被扣除）")
        excl_layout = QVBoxLayout(excl_box)
        self.tb_excl = QTableWidget(0, len(self.EXCL_HEADERS))
        self.tb_excl.setHorizontalHeaderLabels(self.EXCL_HEADERS)
        self.tb_excl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        excl_layout.addWidget(self.tb_excl)
        excl_btns = QHBoxLayout()
        btn_add_excl = QPushButton("增加期间")
        btn_del_excl = QPushButton("删除选中期间")
        btn_add_excl.clicked.connect(lambda: self._add_exclusion_row())
        btn_del_excl.clicked.connect(lambda: self._remove_row(self.tb_excl))
        excl_btns.addWidget(btn_add_excl); excl_btns.addWidget(btn_del_excl); excl_btns.addStretch(1)
        excl_layout.addLayout(excl_btns)
        root.addWidget(excl_box)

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

        prow3 = QHBoxLayout()
        self.cb_asset = QComboBox()
        self.cb_asset.addItem("（未归属具体标的物）", "")
        for asset in self._assets:
            self.cb_asset.addItem(f"{asset.asset_name}（{asset.type_label}）", asset.asset_id)
        self.cb_review = QComboBox()
        for key, label in PRIORITY_REVIEW_LABELS.items():
            self.cb_review.addItem(label, key)
        prow3.addWidget(QLabel("所属标的物")); prow3.addWidget(self.cb_asset)
        prow3.addWidget(QLabel("审查状态")); prow3.addWidget(self.cb_review)
        pf.addRow("", self._wrap(prow3))

        prow4 = QHBoxLayout()
        self.ed_scope = QLineEdit()
        self.ed_scope.setPlaceholderText("优先受偿范围（如：本金、利息、违约金）")
        self.ed_basis = QLineEdit()
        self.ed_basis.setPlaceholderText("法律依据（条文名称及条款）")
        self.ed_evidence = QLineEdit()
        self.ed_evidence.setPlaceholderText("证明材料 / 核查依据")
        prow4.addWidget(self.ed_scope); prow4.addWidget(self.ed_basis); prow4.addWidget(self.ed_evidence)
        pf.addRow("范围与依据：", self._wrap(prow4))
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
        root.addWidget(buttons)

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

    def _add_exclusion_row(self) -> None:
        r = self.tb_excl.rowCount()
        self.tb_excl.insertRow(r)
        self.tb_excl.setItem(r, 2, QTableWidgetItem(EXCLUSION_TYPE_LABELS["other"]))
        self.tb_excl.setItem(r, 5, QTableWidgetItem(PRIORITY_REVIEW_LABELS[PRIORITY_REVIEW_PENDING]))

    # ---------- 载入与回填 ----------
    def _load(self, claim: Claim) -> None:
        self.ed_creditor.setText(claim.creditor)
        self.ed_principal.setText(str(claim.principal))
        self.ed_costs.setText(str(claim.court_costs))
        self.ed_fixed.setText(str(claim.fixed_interest))
        self.ed_istart.setText(claim.interest_start.isoformat() if claim.interest_start else "")
        self.ed_iend.setText(claim.interest_end.isoformat() if claim.interest_end else "")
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

        for pay in claim.payments:
            r = self.tb_pay.rowCount()
            self.tb_pay.insertRow(r)
            self.tb_pay.setItem(r, 0, QTableWidgetItem(pay.date.isoformat()))
            self.tb_pay.setItem(r, 1, QTableWidgetItem(str(pay.amount)))
            self.tb_pay.setItem(r, 2, QTableWidgetItem(pay.kind))
            self.tb_pay.setItem(r, 3, QTableWidgetItem(pay.note))

        for inst in claim.installments:
            r = self.tb_inst.rowCount()
            self.tb_inst.insertRow(r)
            self.tb_inst.setItem(r, 0, QTableWidgetItem(inst.due_date.isoformat()))
            self.tb_inst.setItem(r, 1, QTableWidgetItem(str(inst.amount)))

        for ex in claim.double_exclusions:
            r = self.tb_excl.rowCount()
            self.tb_excl.insertRow(r)
            self.tb_excl.setItem(r, 0, QTableWidgetItem(ex.start.isoformat()))
            self.tb_excl.setItem(r, 1, QTableWidgetItem(ex.end.isoformat() if ex.end else ""))
            self.tb_excl.setItem(r, 2, QTableWidgetItem(ex.type_label))
            self.tb_excl.setItem(r, 3, QTableWidgetItem(ex.legal_basis))
            self.tb_excl.setItem(r, 4, QTableWidgetItem(ex.evidence_reference))
            self.tb_excl.setItem(
                r, 5, QTableWidgetItem(PRIORITY_REVIEW_LABELS.get(ex.review_status, ex.review_status))
            )

        idx = self.cb_priority.findData(claim.priority.type)
        if idx >= 0:
            self.cb_priority.setCurrentIndex(idx)
        self.ed_secured.setText(str(claim.priority.secured_amount) if claim.priority.secured_amount is not None else "")
        self.ed_subject.setText(claim.priority.subject)
        self.cb_registered.setChecked(bool(claim.priority.registered))
        if claim.priority.rank is not None:
            self.sp_rank.setValue(claim.priority.rank)
        idx = self.cb_asset.findData(claim.priority.asset_id)
        self.cb_asset.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.cb_review.findData(claim.priority.review_status)
        self.cb_review.setCurrentIndex(idx if idx >= 0 else 0)
        self.ed_scope.setText(claim.priority.scope)
        self.ed_basis.setText(claim.priority.legal_basis)
        self.ed_evidence.setText(claim.priority.evidence_reference)
        self.ed_note.setPlainText(claim.note)

    # ---------- 收集 ----------
    def _collect(self) -> Claim:
        if not self.ed_creditor.text().strip():
            raise ValueError("请填写债权人名称")

        segments: list[RateSegment] = []
        for r in range(self.tb_seg.rowCount()):
            cells = [self._cell(self.tb_seg, r, c) for c in range(7)]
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
            segments.append(
                RateSegment(
                    start=start,
                    end=end,
                    annual_rate=annual,
                    lpr_multiple=mult,
                    lpr_plus=plus,
                    lpr_term=lpr_term,
                    label=cells[6],
                )
            )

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

        installments: list[Installment] = []
        for r in range(self.tb_inst.rowCount()):
            due_text = self._cell(self.tb_inst, r, 0)
            amount_text = self._cell(self.tb_inst, r, 1)
            if not due_text and not amount_text:
                continue
            due = parse_date(due_text, "分期履行届满日")
            if due is None:
                raise ValueError(f"第 {r + 1} 期缺少履行期限届满日")
            installments.append(
                Installment(due_date=due, amount=parse_money(amount_text, "分期履行金额"))
            )

        exclusions: list[DoubleInterestExclusion] = []
        for r in range(self.tb_excl.rowCount()):
            cells = [self._cell(self.tb_excl, r, c) for c in range(6)]
            if not any(cells):
                continue
            start = parse_date(cells[0], "不计息起始日")
            if start is None:
                raise ValueError(f"第 {r + 1} 行不计息期间缺少起始日")
            type_key = next(
                (k for k, label in EXCLUSION_TYPE_LABELS.items() if cells[2] in (k, label)), "other"
            )
            review_key = next(
                (k for k, label in PRIORITY_REVIEW_LABELS.items() if cells[5] in (k, label)),
                PRIORITY_REVIEW_PENDING,
            )
            exclusions.append(
                DoubleInterestExclusion(
                    start=start,
                    end=parse_date(cells[1], "不计息截止日"),
                    exclusion_type=type_key,
                    legal_basis=cells[3],
                    evidence_reference=cells[4],
                    review_status=review_key,
                )
            )

        priority_type = self.cb_priority.currentData()
        rank_text = self.sp_rank.value()
        priority = Priority(
            type=priority_type,
            secured_amount=parse_money(self.ed_secured.text(), "优先受偿限额") if self.ed_secured.text().strip() else None,
            subject=self.ed_subject.text().strip(),
            registered=self.cb_registered.isChecked() or None,
            rank=int(rank_text) if rank_text else None,
            asset_id=self.cb_asset.currentData() or "",
            scope=self.ed_scope.text().strip(),
            legal_basis=self.ed_basis.text().strip(),
            evidence_reference=self.ed_evidence.text().strip(),
            review_status=self.cb_review.currentData() or PRIORITY_REVIEW_PENDING,
        )

        return Claim(
            id=self._claim.id if self._claim else new_entity_id("CL"),
            creditor=self.ed_creditor.text().strip(),
            principal=parse_money(self.ed_principal.text(), "判决本金"),
            court_costs=parse_money(self.ed_costs.text(), "诉讼费等费用"),
            fixed_interest=parse_money(self.ed_fixed.text(), "判决确定固定利息"),
            rate_segments=segments,
            interest_start=parse_date(self.ed_istart.text(), "一般利息起算日"),
            interest_end=parse_date(self.ed_iend.text(), "一般利息止算日"),
            payments=payments,
            installments=installments,
            double_exclusions=exclusions,
            priority=priority,
            note=self.ed_note.toPlainText().strip(),
            interest_base_fixed=self.cb_base_fixed.isChecked(),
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
