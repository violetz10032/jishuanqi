"""主窗口。"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core.distribution import (
    BASIS_LABELS,
    BASIS_MONEY_DEBT,
    MODE_CUSTOM,
    MODE_LABELS,
    MODE_PROPORTIONAL,
    MODE_SEQUENTIAL,
    TIE_LABELS,
    DistributionRequest,
)
from ..core.models import (
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    DEBTOR_TYPE_LABELS,
    PRIORITY_LABELS,
    Case,
    Claim,
    new_entity_id,
)
from ..core.money import D, fmt
from ..rules.engine import RuleSet, build_facts
from ..service import params_from_settings, run_workflow, write_reports
from ..storage import repo
from ..storage.db import Database
from ..version import APP_VERSION
from .dialogs import ChangePassphraseDialog, ClaimDialog, parse_money
from .guide import GuideDialog
from .theme import ACCENTS, DEFAULT_ACCENT, apply_theme

DEBTOR_CHOICES = [DEBTOR_NATURAL, DEBTOR_OTHER_ORG, DEBTOR_LEGAL_PERSON]


def _date_edit(value: date | None = None) -> QDateEdit:
    edit = QDateEdit()
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("yyyy-MM-dd")
    picked = value or date.today()
    edit.setDate(QDate(picked.year, picked.month, picked.day))
    return edit


class _OptionalDateEdit(QWidget):
    """支持留空（None）的日期选择控件，避免未填日期时默认填入今日或跨案件残留。"""

    def __init__(self, value: date | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.chk = QCheckBox()
        self.edit = _date_edit(value)
        self.chk.toggled.connect(self.edit.setEnabled)
        lay.addWidget(self.chk)
        lay.addWidget(self.edit, 1)
        self.set_date(value)

    def set_date(self, value: date | None) -> None:
        if value is None:
            self.chk.setChecked(False)
            self.edit.setEnabled(False)
        else:
            self.chk.setChecked(True)
            self.edit.setEnabled(True)
            self.edit.setDate(QDate(value.year, value.month, value.day))

    def get_date(self) -> date | None:
        if not self.chk.isChecked():
            return None
        return self.edit.date().toPython()


def _item(text: object, align_right: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(str(text))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if align_right:
        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return it


class MainWindow(QMainWindow):
    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.cases: list[Case] = []
        self.rule_set = RuleSet.load()
        self._confirm_scope: str = repo.DEFAULT_CONFIRM_SCOPE
        self.confirmations: dict[str, list[str]] = repo.get_confirmations(db, scope=self._confirm_scope)
        self.workflow = None
        self._last_request: DistributionRequest | None = None
        self._current_case: Case | None = None
        self._snapshot_saved = True
        self._saved_weights: dict[str, str] = {}

        self.setWindowTitle(f"执行款核算与分配工具 V{APP_VERSION}（离线）")
        self.resize(1280, 860)
        self._build_ui()
        self._load_cases()

    def _encryption_label(self) -> str:
        if not self.db.encrypted:
            return "⚠ 未加密（明文模式）"
        if self.db.encryption_backend == "sqlcipher":
            return "SQLCipher 已加密"
        return "AES-256-GCM 整库加密"

    # ================= 界面骨架 =================
    def _build_ui(self) -> None:
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_case_tab(), "① 案件与债权")
        self.tabs.addTab(self._build_calc_tab(), "② 债权核算")
        self.tabs.addTab(self._build_rule_tab(), "③ 规则审查")
        self.tabs.addTab(self._build_dist_tab(), "④ 执行款分配")
        self.tabs.addTab(self._build_review_tab(), "⑤ 结果复核")
        self.tabs.addTab(self._build_export_tab(), "⑥ 文件输出")
        self.tabs.addTab(self._build_settings_tab(), "⑦ 设置与安全")
        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            if page.layout() is not None:
                page.layout().setContentsMargins(14, 12, 14, 12)

        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(12, 12, 12, 8)
        root.setSpacing(8)
        root.addWidget(self._build_header())
        self.lbl_step = QLabel()
        self.lbl_step.setObjectName("StepHint")
        self.lbl_step.setWordWrap(True)
        root.addWidget(self.lbl_step)
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(container)

        status = self.statusBar()
        enc = self._encryption_label()
        status.showMessage(f"数据库：{self.db.path} ｜ {enc} ｜ 规则版本 {self.rule_set.version}")
        if not self.db.encrypted:
            status.setStyleSheet("color:#B45309;")
        self._update_step_hint()

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("BrandHeader")
        lay = QHBoxLayout(header)
        lay.setContentsMargins(18, 12, 18, 12)
        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        title = QLabel("执行款核算与分配工具")
        title.setObjectName("BrandTitle")
        sub = QLabel("完全离线 · 本地加密 · 算清利息、分好执行款、生成文书")
        sub.setObjectName("BrandSub")
        text_box.addWidget(title)
        text_box.addWidget(sub)
        lay.addLayout(text_box)
        lay.addStretch(1)
        btn_guide = QPushButton("新手引导")
        btn_guide.setObjectName("HeaderButton")
        btn_guide.setToolTip("不知道从哪开始？点这里看流程、填写说明和示例数据")
        btn_guide.clicked.connect(lambda: self.show_guide())
        lay.addWidget(btn_guide)
        return header

    def show_guide(self, *, first_run: bool = False) -> None:
        """打开新手引导；首次使用时可一键写入示例案件。"""
        dlg = GuideDialog(self, allow_sample=True).attach_db(self.db)
        dlg.setWindowTitle("欢迎使用 · 3 分钟上手" if first_run else "新手引导")
        accepted = dlg.exec() == QDialog.Accepted
        if accepted and dlg.sample_inserted:
            self._load_cases()
            QMessageBox.information(
                self,
                "示例案件已就绪",
                "已写入 1 个示例案件（含 2 笔债权），案件列表已自动打开。\n"
                "接着点「② 债权核算」→「开始核算」，即可看到利息与剩余债权。",
            )
        elif first_run:
            self.tabs.setCurrentIndex(0)

    def _update_step_hint(self) -> None:
        """在顶部显示"下一步做什么"，让新手始终知道当前该填哪一页。"""
        if not hasattr(self, "lbl_step"):
            return
        hint: str
        if not self.cases:
            hint = "第 1 步：点左侧「新增」新建案件，填写执行案号与被执行人（不确定怎么填可点右上角「新手引导」）"
        elif not any(c.claims for c in self.cases):
            hint = "第 2 步：选中案件后点「新增债权」，录入判决本金、利息起算日与利率"
        elif self.workflow is None:
            hint = "第 3 步：切到「② 债权核算」，确认核算截止日后点「开始核算」"
        elif self._pending_confirmations() > 0:
            hint = (
                f"第 4 步：切到「③ 规则审查」，逐项勾选人工确认（还有 {self._pending_confirmations()} 项待确认）"
            )
        elif not self.workflow.distribution:
            hint = "第 5 步：切到「④ 执行款分配」，填写到位款项后点「执行分配」"
        elif not self.workflow.review.passed:
            hint = "第 6 步：切到「⑤ 结果复核」，按提示修正问题后再导出"
        else:
            hint = "已可出具文书：切到「⑥ 文件输出」，一键生成方案 / 笔录 / Excel / PDF"
        self.lbl_step.setText("当前进度　" + hint)

    def _pending_confirmations(self) -> int:
        if not self.workflow:
            return 0
        return sum(len(ev.pending_confirmations) for ev in self.workflow.evaluations)

    # ================= ① 案件 =================
    def _build_case_tab(self) -> QWidget:
        w = QWidget()
        layout = QHBoxLayout(w)

        left = QVBoxLayout()
        left.addWidget(QLabel("案件列表（勾选参与本次核算与分配）"))
        self.lst_cases = QListWidget()
        self.lst_cases.setTextElideMode(Qt.ElideRight)
        self.lst_cases.currentRowChanged.connect(self._on_case_selected)
        left.addWidget(self.lst_cases, 1)
        sel_btns = QHBoxLayout()
        b_sel_all = QPushButton("全选")
        b_sel_debtor = QPushButton("仅选同被执行人")
        b_sel_all.clicked.connect(self._check_all_cases)
        b_sel_debtor.clicked.connect(self._check_same_debtor_cases)
        sel_btns.addWidget(b_sel_all); sel_btns.addWidget(b_sel_debtor)
        left.addLayout(sel_btns)
        btns = QHBoxLayout()
        b_new = QPushButton("新增")
        b_batch = QPushButton("批量新增")
        b_del = QPushButton("删除")
        b_new.clicked.connect(self._new_case)
        b_batch.clicked.connect(self._batch_new_cases)
        b_del.clicked.connect(self._delete_case)
        btns.addWidget(b_new); btns.addWidget(b_batch); btns.addWidget(b_del)
        left.addLayout(btns)
        left_box = QWidget(); left_box.setLayout(left)
        left_box.setMinimumWidth(330)
        left_box.setMaximumWidth(380)
        layout.addWidget(left_box)

        right = QVBoxLayout()
        form_box = QGroupBox("案件信息")
        form = QFormLayout(form_box)
        self.ed_case_no = QLineEdit()
        self.ed_case_no.setPlaceholderText("如：（2025）京0105执1234号")
        self.ed_case_no.setToolTip("必填，照立案信息填完整案号，会出现在导出的文书中")
        self.ed_debtor = QLineEdit()
        self.ed_debtor.setPlaceholderText("被执行人姓名或单位全称")
        self.cb_debtor_type = QComboBox()
        self.cb_debtor_type.setToolTip(
            "自然人、其他组织：可申请参与分配，普通债权原则上按比例；企业法人（未进入破产）：按查封、扣押、冻结先后受偿。"
        )
        for key in DEBTOR_CHOICES:
            self.cb_debtor_type.addItem(DEBTOR_TYPE_LABELS[key], key)
        self.ed_court = QLineEdit()
        self.ed_court.setPlaceholderText("如：北京市朝阳区人民法院")
        self.ed_judgment = QLineEdit()
        self.ed_judgment.setPlaceholderText("如：（2024）京0105民初5678号")
        self.de_effective = _OptionalDateEdit()
        self.de_effective.setToolTip("判决生效之日；勾选后填写，程序可按「生效日 + 履行天数」推算届满日")
        self.sp_perform = QLineEdit("0")
        self.sp_perform.setToolTip("判决主文「生效之日起十日内履行」就填 10")
        self.de_expiry = _OptionalDateEdit()
        self.de_expiry.setToolTip("判决直接写明届满日的，勾选后直接录；留空则按生效日 + 履行天数推算")
        self.de_measure = _OptionalDateEdit()
        self.de_measure.setToolTip("查封 / 扣押 / 冻结日期，按顺序受偿时据此排序，建议填写")
        self.ed_fee = QLineEdit("0")
        self.ed_fee.setToolTip("评估、拍卖、保管等实际支出，分配时先扣除")
        self.ed_case_note = QLineEdit()
        self.ed_case_note.setPlaceholderText("可填判决主文摘要或特别说明")

        form.addRow("执行案号：", self.ed_case_no)
        form.addRow("被执行人：", self.ed_debtor)
        form.addRow("主体类型：", self.cb_debtor_type)
        form.addRow("执行法院：", self.ed_court)
        form.addRow("执行依据：", self.ed_judgment)
        row = QHBoxLayout()
        row.addWidget(QLabel("生效日")); row.addWidget(self.de_effective)
        row.addWidget(QLabel("履行天数")); row.addWidget(self.sp_perform)
        form.addRow("", self._wrap(row))
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("履行期限届满日")); row2.addWidget(self.de_expiry)
        row2.addWidget(QLabel("执行措施日期")); row2.addWidget(self.de_measure)
        form.addRow("", self._wrap(row2))
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("执行费用")); row3.addWidget(self.ed_fee)
        row3.addWidget(QLabel("备注")); row3.addWidget(self.ed_case_note)
        form.addRow("", self._wrap(row3))
        right.addWidget(form_box)

        claims_box = QGroupBox("债权（同一案件下可有多名债权人）")
        cl = QVBoxLayout(claims_box)
        self.tb_claims = QTableWidget(0, 8)
        self.tb_claims.setHorizontalHeaderLabels(
            ["债权人", "判决本金", "费用", "固定利息", "计息起", "利率分段", "清偿笔数", "优先权"]
        )
        self.tb_claims.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tb_claims.setSelectionBehavior(QAbstractItemView.SelectRows)
        cl.addWidget(self.tb_claims, 1)
        cb = QHBoxLayout()
        b_add = QPushButton("新增债权")
        b_edit = QPushButton("编辑债权")
        b_rem = QPushButton("删除债权")
        b_add.clicked.connect(self._add_claim)
        b_edit.clicked.connect(self._edit_claim)
        b_rem.clicked.connect(self._remove_claim)
        cb.addWidget(b_add); cb.addWidget(b_edit); cb.addWidget(b_rem); cb.addStretch(1)
        cl.addLayout(cb)
        right.addWidget(claims_box, 1)

        b_save = QPushButton("保存案件")
        b_save.setProperty("primary", True)
        b_save.clicked.connect(self._save_case)
        right.addWidget(b_save, alignment=Qt.AlignRight)

        layout.addLayout(right, 1)
        return w

    @staticmethod
    def _wrap(layout: QHBoxLayout) -> QWidget:
        holder = QWidget()
        holder.setLayout(layout)
        return holder

    @staticmethod
    def _right_aligned(button: QPushButton) -> QWidget:
        """把按钮放进右对齐的行，避免 QFormLayout 把按钮拉成整行宽条。"""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(button)
        return MainWindow._wrap(row)

    def _load_cases(self, *, select_id: str | None = None) -> None:
        prev_checked = {
            self.lst_cases.item(i).data(Qt.UserRole): self.lst_cases.item(i).checkState() == Qt.Checked
            for i in range(self.lst_cases.count())
        }
        self.cases = repo.list_cases(self.db)
        self.lst_cases.clear()
        select_row = 0
        for idx, c in enumerate(self.cases):
            item = QListWidgetItem(f"{c.case_no}　{c.debtor or '（未填被执行人）'}")
            item.setToolTip(f"{c.case_no}\n被执行人：{c.debtor or '（未填）'}\n债权笔数：{len(c.claims)}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            checked = prev_checked.get(c.id, True)
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            item.setData(Qt.UserRole, c.id)
            self.lst_cases.addItem(item)
            if select_id and c.id == select_id:
                select_row = idx
        if self.cases:
            self.lst_cases.setCurrentRow(select_row)
        self._update_step_hint()

    def _check_all_cases(self) -> None:
        for i in range(self.lst_cases.count()):
            self.lst_cases.item(i).setCheckState(Qt.Checked)

    def _check_same_debtor_cases(self) -> None:
        if not self._current_case:
            return
        target = (self.ed_debtor.text().strip() or self._current_case.debtor or "").strip()
        if not target:
            QMessageBox.information(self, "提示", "当前案件尚未填写被执行人名称")
            return
        for i, c in enumerate(self.cases):
            state = Qt.Checked if (c.debtor or "").strip() == target else Qt.Unchecked
            self.lst_cases.item(i).setCheckState(state)

    def _selected_cases_for_run(self) -> list[Case]:
        checked_ids = {
            self.lst_cases.item(i).data(Qt.UserRole)
            for i in range(self.lst_cases.count())
            if self.lst_cases.item(i).checkState() == Qt.Checked
        }
        return [c for c in self.cases if c.id in checked_ids]

    def _on_case_selected(self, row: int) -> None:
        if row < 0 or row >= len(self.cases):
            self._current_case = None
            return
        self._current_case = self.cases[row]
        c = self._current_case
        self.ed_case_no.setText(c.case_no)
        self.ed_debtor.setText(c.debtor)
        idx = self.cb_debtor_type.findData(c.debtor_type)
        self.cb_debtor_type.setCurrentIndex(max(idx, 0))
        self.ed_court.setText(c.court)
        self.ed_judgment.setText(c.judgment_no)
        self.de_effective.set_date(c.effective_date)
        self.sp_perform.setText(str(c.perform_days))
        self.de_expiry.set_date(c.expiry_date)
        self.de_measure.set_date(c.measure_date)
        self.ed_fee.setText(str(c.execution_fee))
        self.ed_case_note.setText(c.note)
        self._refresh_claims_table()

    def _refresh_claims_table(self) -> None:
        self.tb_claims.setRowCount(0)
        if not self._current_case:
            return
        for claim in self._current_case.claims:
            r = self.tb_claims.rowCount()
            self.tb_claims.insertRow(r)
            self.tb_claims.setItem(r, 0, _item(claim.creditor))
            self.tb_claims.setItem(r, 1, _item(fmt(claim.principal), True))
            self.tb_claims.setItem(r, 2, _item(fmt(claim.court_costs), True))
            self.tb_claims.setItem(r, 3, _item(fmt(claim.fixed_interest), True))
            self.tb_claims.setItem(r, 4, _item(claim.interest_start.isoformat() if claim.interest_start else ""))
            self.tb_claims.setItem(r, 5, _item(str(len(claim.rate_segments))))
            self.tb_claims.setItem(r, 6, _item(str(len(claim.payments))))
            self.tb_claims.setItem(r, 7, _item(PRIORITY_LABELS.get(claim.priority.type, "")))

    def _collect_case_form(self, case: Case) -> Case:
        case.case_no = self.ed_case_no.text().strip() or case.case_no
        case.debtor = self.ed_debtor.text().strip()
        case.debtor_type = self.cb_debtor_type.currentData()
        case.court = self.ed_court.text().strip()
        case.judgment_no = self.ed_judgment.text().strip()
        case.effective_date = self.de_effective.get_date()
        case.perform_days = int(self.sp_perform.text() or 0)
        case.expiry_date = self.de_expiry.get_date()
        case.measure_date = self.de_measure.get_date()
        case.execution_fee = parse_money(self.ed_fee.text(), "执行费用")
        case.note = self.ed_case_note.text().strip()
        return case

    def _new_case(self) -> None:
        case = Case(
            id=new_entity_id("CASE"),
            case_no="新案件",
            court=self.db.get_setting("default_court", ""),
        )
        repo.save_case(self.db, case)
        self._load_cases(select_id=case.id)

    def _batch_new_cases(self) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self, "批量新增案件", "每行一个执行案号（可附带被执行人，用空格分隔）："
        )
        if not ok or not text.strip():
            return
        created = 0
        last_id = None
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            case_no = parts[0]
            debtor = parts[1] if len(parts) > 1 else ""
            case = Case(
                id=new_entity_id("CASE"),
                case_no=case_no,
                debtor=debtor,
            )
            repo.save_case(self.db, case)
            last_id = case.id
            created += 1
        self._load_cases(select_id=last_id)
        QMessageBox.information(self, "完成", f"已新增 {created} 个案件")

    def _delete_case(self) -> None:
        if not self._current_case:
            return
        if QMessageBox.question(self, "确认", f"删除案件 {self._current_case.case_no}？") != QMessageBox.Yes:
            return
        repo.delete_case(self.db, self._current_case.id)
        self._current_case = None
        self._load_cases()

    def _save_case(self) -> None:
        if not self._current_case:
            QMessageBox.warning(self, "提示", "请先选择或新增案件")
            return
        try:
            case = self._collect_case_form(self._current_case)
        except ValueError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return
        repo.save_case(self.db, case)
        self._load_cases(select_id=case.id)
        QMessageBox.information(self, "已保存", "案件信息已保存")

    def _add_claim(self) -> None:
        if not self._current_case:
            QMessageBox.warning(self, "提示", "请先选择案件")
            return
        dlg = ClaimDialog(parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._current_case.claims.append(dlg.result_claim())
            repo.save_case(self.db, self._current_case)
            self._refresh_claims_table()
            self._update_step_hint()

    def _edit_claim(self) -> None:
        row = self.tb_claims.currentRow()
        if not self._current_case or row < 0 or row >= len(self._current_case.claims):
            return
        dlg = ClaimDialog(self._current_case.claims[row], parent=self)
        if dlg.exec() == QDialog.Accepted:
            self._current_case.claims[row] = dlg.result_claim()
            repo.save_case(self.db, self._current_case)
            self._refresh_claims_table()

    def _remove_claim(self) -> None:
        row = self.tb_claims.currentRow()
        if not self._current_case or row < 0:
            return
        del self._current_case.claims[row]
        repo.save_case(self.db, self._current_case)
        self._refresh_claims_table()

    # ================= ② 核算 =================
    def _build_calc_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("核算截止日："))
        self.de_cutoff = _date_edit(date.today())
        self.de_cutoff.setToolTip("算到哪一天为止，一般填执行款到账日或合议评议日")
        bar.addWidget(self.de_cutoff)
        self.chk_bankruptcy = QCheckBox("被执行人已被受理破产")
        self.chk_bankruptcy.setToolTip("会影响规则提示与受偿顺序，按案件事实勾选")
        self.chk_criminal = QCheckBox("存在刑事涉财产执行")
        bar.addWidget(self.chk_bankruptcy)
        bar.addWidget(self.chk_criminal)
        bar.addStretch(1)
        b = QPushButton("开始核算")
        b.setProperty("primary", True)
        b.clicked.connect(lambda: self._run(None))
        bar.addWidget(b)
        layout.addLayout(bar)

        self.lbl_params = QLabel("")
        self.lbl_params.setWordWrap(True)
        layout.addWidget(self.lbl_params)
        tip = QLabel("说明：核算后下方表格显示每条债权的利息与剩余债权；选中任意一行可查看逐段计息与清偿抵充明细。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#5A6072;")
        layout.addWidget(tip)

        splitter = QSplitter(Qt.Vertical)
        self.tb_results = QTableWidget(0, 10)
        self.tb_results.setHorizontalHeaderLabels(
            ["案号", "债权人", "本金", "费用", "一般利息", "加倍利息", "债权总额", "已清偿", "剩余债权", "优先权"]
        )
        self.tb_results.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tb_results.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tb_results.itemSelectionChanged.connect(self._show_claim_detail)
        splitter.addWidget(self.tb_results)

        self.txt_detail = QPlainTextEdit()
        self.txt_detail.setReadOnly(True)
        self.txt_detail.setPlaceholderText("选择一行查看逐段计息与清偿抵充明细")
        splitter.addWidget(self.txt_detail)
        splitter.setSizes([420, 300])
        layout.addWidget(splitter, 1)
        return w

    def _params_dict(self) -> dict:
        settings = self.db.all_settings()
        return params_from_settings(settings).to_dict()

    def _run(self, request: DistributionRequest | None) -> None:
        cutoff = self.de_cutoff.date().toPython()
        cases = self._collect_all_cases()
        if not cases or not any(c.claims for c in cases):
            QMessageBox.warning(self, "提示", "请先在案件列表中勾选至少一个包含债权的案件")
            return
        self._confirm_scope = repo.confirmation_scope_for_cases(cases)
        self.confirmations = repo.get_confirmations(self.db, scope=self._confirm_scope)
        params = params_from_settings(self.db.all_settings())
        lpr = repo.load_lpr(self.db)
        facts_extra = {
            "bankruptcy_accepted": self.chk_bankruptcy.isChecked(),
            "cross_criminal": self.chk_criminal.isChecked(),
            "lpr_verified": self.db.get_setting("lpr_verified") == "1",
        }
        try:
            self.workflow = run_workflow(
                cases=cases,
                cutoff=cutoff,
                lpr=lpr,
                rule_set=self.rule_set,
                confirmations=self.confirmations,
                params=params,
                request=request,
                facts_extra=facts_extra,
                meta={"operator": self.db.get_setting("operator", "")},
            )
        except Exception as exc:  # 输入错误要明确告知，不能静默
            QMessageBox.critical(self, "核算失败", f"{type(exc).__name__}: {exc}")
            return
        self._last_request = request
        self._snapshot_saved = False
        self.lbl_params.setText(
            f"口径：日利率分母 {params.day_basis}；加倍利息起算 "
            f"{'届满之次日' if params.double_start_rule == 'next_day' else '届满之日'}；"
            f"抵充顺序 {'→'.join(params.allocation_order)}；"
            f"LPR {'已核对' if facts_extra['lpr_verified'] else '⚠未核对'}"
        )
        self._fill_results()
        self._refresh_rule_list()
        self._refresh_review()
        self._refresh_weights()
        if request is not None:
            self._fill_distribution()

    def _collect_all_cases(self) -> list[Case]:
        if self._current_case:
            try:
                self._collect_case_form(self._current_case)
            except ValueError:
                pass
        return self._selected_cases_for_run()

    def _fill_results(self) -> None:
        self.tb_results.setRowCount(0)
        if not self.workflow:
            return
        for r in self.workflow.results:
            i = self.tb_results.rowCount()
            self.tb_results.insertRow(i)
            values = [
                r.case_no, r.creditor, fmt(r.principal_in), fmt(r.court_costs_in),
                fmt(r.general_interest), fmt(r.double_interest), fmt(r.total_claim),
                fmt(r.total_paid), fmt(r.total_outstanding),
                PRIORITY_LABELS.get(r.priority_type, ""),
            ]
            for c, v in enumerate(values):
                self.tb_results.setItem(i, c, _item(v, 2 <= c <= 8))

    def _show_claim_detail(self) -> None:
        row = self.tb_results.currentRow()
        if not self.workflow or row < 0 or row >= len(self.workflow.results):
            return
        r = self.workflow.results[row]
        lines = [f"{r.case_no} / {r.creditor}", ""]
        lines.append("【逐段计息】")
        lines.append("起算日      截止日      天数   计息基数        年利率    一般利息      加倍基数        加倍利息")
        for it in r.intervals:
            lines.append(
                f"{it.start}  {it.end}  {it.days:>4}  {fmt(it.principal_base):>14}  "
                f"{float(it.annual_rate) * 100:>7.4f}%  {fmt(it.general_interest):>10}  "
                f"{fmt(it.double_base):>12}  {fmt(it.double_interest):>10}"
            )
        lines.append("")
        lines.append("【清偿抵充】")
        if not r.applications:
            lines.append("（无清偿记录）")
        for a in r.applications:
            lines.append(
                f"{a.date}  {fmt(a.amount)} 元：冲抵费用 {fmt(a.to_cost)}，一般利息 {fmt(a.to_general_interest)}，"
                f"本金 {fmt(a.to_principal)}，加倍利息 {fmt(a.to_double_interest)}，未分配 {fmt(a.unapplied)}"
            )
        lines.append("")
        lines.append("【核算提示】")
        lines.extend(r.warnings or ["（无）"])
        self.txt_detail.setPlainText("\n".join(lines))

    # ================= ③ 规则 =================
    def _build_rule_tab(self) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        hint = QLabel(
            "怎么用这一页：左侧是规则清单，状态只表示「是否可能适用」，不是结论。"
            "选中一条规则后，把右侧「人工确认项」逐项勾选；未勾选的项目会在复核页提示为未核实事项。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#5A6072;")
        outer.addWidget(hint)
        layout = QHBoxLayout()
        outer.addLayout(layout, 1)
        self.tb_rules = QTableWidget(0, 4)
        self.tb_rules.setHorizontalHeaderLabels(["规则", "状态", "待确认", "版本"])
        self.tb_rules.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tb_rules.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tb_rules.itemSelectionChanged.connect(self._show_rule_detail)
        layout.addWidget(self.tb_rules, 3)

        right = QVBoxLayout()
        self.txt_rule = QTextBrowser()
        right.addWidget(self.txt_rule, 2)
        right.addWidget(QLabel("人工确认项（逐项勾选后方可视为已审查）"))
        self.lst_confirm = QListWidget()
        self.lst_confirm.itemChanged.connect(self._on_confirm_changed)
        right.addWidget(self.lst_confirm, 2)
        right_box = QWidget(); right_box.setLayout(right)
        layout.addWidget(right_box, 4)
        return w

    def _refresh_rule_list(self) -> None:
        self.tb_rules.setRowCount(0)
        if not self.workflow:
            return
        for ev in self.workflow.evaluations:
            r = self.tb_rules.rowCount()
            self.tb_rules.insertRow(r)
            self.tb_rules.setItem(r, 0, _item(f"{ev.rule.id} {ev.rule.title}"))
            self.tb_rules.setItem(r, 1, _item(ev.status_label))
            self.tb_rules.setItem(r, 2, _item(str(len(ev.pending_confirmations))))
            self.tb_rules.setItem(r, 3, _item(ev.rule.version))

    def _show_rule_detail(self) -> None:
        row = self.tb_rules.currentRow()
        if not self.workflow or row < 0 or row >= len(self.workflow.evaluations):
            return
        ev = self.workflow.evaluations[row]
        rule = ev.rule
        is_ref = getattr(rule, "authority", "statutory") == "internal_reference"
        ref_tag = " <span style='color:#B45309'>【内部办案参考·非法律依据】</span>" if is_ref else ""
        html = [
            f"<h3>{rule.id} {rule.title}{ref_tag}</h3>",
            f"<p><b>审查状态：</b>{ev.status_label}<br/><b>规则版本：</b>{rule.version}"
            f"　<b>生效日：</b>{rule.effective_date}</p>",
            f"<p><b>规则摘要：</b>{rule.summary}</p>",
        ]
        if is_ref:
            html.append("<p><b>内部办案参考（不得作为法律依据写入分配方案）：</b></p><ul>")
            for b in getattr(rule, "reference_basis", []):
                html.append(f"<li>{b.source}{b.article}<br/><span style='color:#52525B'>{b.text}</span></li>")
            html.append("</ul>")
        else:
            html.append("<p><b>法律依据：</b></p><ul>")
            for b in rule.legal_basis:
                html.append(f"<li>{b.source}{b.article}<br/><span style='color:#52525B'>{b.text}</span></li>")
            html.append("</ul>")
        if rule.notes:
            html.append(f"<p><b>注意事项：</b>{rule.notes}</p>")
        html.append(
            "<p style='color:#B45309'><b>本工具不作出法律结论，以上内容仅供承办人审查参考。</b></p>"
        )
        self.txt_rule.setHtml("".join(html))

        self.lst_confirm.blockSignals(True)
        self.lst_confirm.clear()
        confirmed = set(self.confirmations.get(rule.id, []))
        for text in rule.manual_confirm:
            item = QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if text in confirmed else Qt.Unchecked)
            item.setData(Qt.UserRole, rule.id)
            self.lst_confirm.addItem(item)
        self.lst_confirm.blockSignals(False)

    def _on_confirm_changed(self, item: QListWidgetItem) -> None:
        rule_id = item.data(Qt.UserRole)
        ok = item.checkState() == Qt.Checked
        repo.set_confirmation(self.db, rule_id, item.text(), ok, scope=self._confirm_scope)
        self.confirmations = repo.get_confirmations(self.db, scope=self._confirm_scope)
        if self.workflow:
            facts = build_facts(
                self.workflow.cases,
                {
                    "bankruptcy_accepted": self.chk_bankruptcy.isChecked(),
                    "cross_criminal": self.chk_criminal.isChecked(),
                    "lpr_verified": self.db.get_setting("lpr_verified") == "1",
                },
            )
            self.workflow.evaluations = self.rule_set.evaluate(facts, self.confirmations)
            self._refresh_rule_list()
            self._refresh_review()

    # ================= ④ 分配 =================
    def _build_dist_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        box = QGroupBox("分配参数")
        form = QFormLayout(box)
        self.ed_amount = QLineEdit("0")
        self.ed_amount.setPlaceholderText("本次到位执行款总额")
        self.ed_amount.setToolTip("本次可供分配的到位款项总额，单位：元")
        self.ed_dist_fee = QLineEdit("0")
        self.ed_dist_fee.setToolTip("从到位款项中先行扣除的执行费，填 0 表示不扣")
        self.ed_dist_costs = QLineEdit("0")
        self.ed_dist_costs.setToolTip("从到位款项中先行扣除的诉讼费，填 0 表示不扣")
        self.ed_fee_case = QLineEdit("")
        self.ed_fee_case.setPlaceholderText("如：（2026）某地08**执1933号")
        form.addRow("到位款项：", self.ed_amount)
        form.addRow("执行费（先扣除）：", self.ed_dist_fee)
        form.addRow("诉讼费（先扣除）：", self.ed_dist_costs)
        form.addRow("费用所属案件：", self.ed_fee_case)
        self.chk_fee_offset = QCheckBox("优先扣除的费用冲抵该案债权费用项（防重复受偿）")
        form.addRow("", self.chk_fee_offset)
        self.cb_basis = QComboBox()
        self.cb_basis.setToolTip(
            "默认「按判决确定的金钱债务（分段清偿加倍利息）」；"
            "仅在当事人另有约定时选用「按尚未清偿本金」或「按剩余债权总额」"
        )
        for key, label in BASIS_LABELS.items():
            self.cb_basis.addItem(label, key)
        form.addRow("分配基数：", self.cb_basis)
        self.cb_mode = QComboBox()
        self.cb_mode.setToolTip("默认按债权比例分配；按查封先后受偿时选「顺序」")
        for key, label in MODE_LABELS.items():
            self.cb_mode.addItem(label, key)
        self.cb_mode.currentIndexChanged.connect(self._on_mode_changed)
        form.addRow("分配方式：", self.cb_mode)
        self.chk_priority_first = QCheckBox("优先债权先行处理（多顺位）")
        self.chk_priority_first.setChecked(True)
        form.addRow("", self.chk_priority_first)
        self.cb_tie = QComboBox()
        for key, label in TIE_LABELS.items():
            self.cb_tie.addItem(label, key)
        form.addRow("尾差处理：", self.cb_tie)
        layout.addWidget(box)

        self.box_weights = QGroupBox("自定义分配权重 / 金额")
        wl = QVBoxLayout(self.box_weights)
        unit_row = QHBoxLayout()
        unit_row.addWidget(QLabel("自定义口径："))
        self.cb_custom_unit = QComboBox()
        self.cb_custom_unit.addItem("按比例（%）", True)
        self.cb_custom_unit.addItem("按固定金额（元）", False)
        unit_row.addWidget(self.cb_custom_unit)
        unit_row.addStretch(1)
        wl.addLayout(unit_row)
        self.tb_weights = QTableWidget(0, 2)
        self.tb_weights.setHorizontalHeaderLabels(["债权人", "权重% / 金额"])
        self.tb_weights.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        wl.addWidget(self.tb_weights)
        self.box_weights.setVisible(False)
        layout.addWidget(self.box_weights)

        bar = QHBoxLayout()
        b = QPushButton("执行分配")
        b.setProperty("primary", True)
        b.clicked.connect(self._do_distribute)
        bar.addStretch(1); bar.addWidget(b)
        layout.addLayout(bar)

        self.tb_dist = QTableWidget(0, 7)
        self.tb_dist.setHorizontalHeaderLabels(
            ["案号", "债权人", "顺位", "优先债权", "普通债权", "本次分配", "分配后剩余"]
        )
        self.tb_dist.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.tb_dist, 1)

        self.txt_trace = QPlainTextEdit()
        self.txt_trace.setReadOnly(True)
        layout.addWidget(self.txt_trace, 1)
        return w

    def _on_mode_changed(self) -> None:
        self.box_weights.setVisible(self.cb_mode.currentData() == MODE_CUSTOM)

    def _refresh_weights(self) -> None:
        # 保留已填写的权重，避免每次执行分配后被重置为 0
        for row in range(self.tb_weights.rowCount()):
            head_item = self.tb_weights.item(row, 0)
            val_item = self.tb_weights.item(row, 1)
            if head_item and val_item:
                cid = head_item.data(Qt.UserRole)
                if cid:
                    self._saved_weights[cid] = val_item.text().strip()
        self.tb_weights.setRowCount(0)
        if not self.workflow:
            return
        for r in self.workflow.results:
            i = self.tb_weights.rowCount()
            self.tb_weights.insertRow(i)
            name_item = _item(f"{r.creditor}（{r.case_no}）")
            name_item.setData(Qt.UserRole, r.claim_id)
            self.tb_weights.setItem(i, 0, name_item)
            self.tb_weights.setItem(i, 1, QTableWidgetItem(self._saved_weights.get(r.claim_id, "0")))

    def _do_distribute(self) -> None:
        if self.workflow is None:
            QMessageBox.warning(self, "提示", "请先执行核算")
            return
        try:
            amount = parse_money(self.ed_amount.text(), "到位款项")
            fee = parse_money(self.ed_dist_fee.text(), "执行费用")
            costs = parse_money(self.ed_dist_costs.text(), "诉讼费")
        except ValueError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return
        weights: dict[str, Decimal] = {}
        if self.cb_mode.currentData() == MODE_CUSTOM:
            try:
                for i, r in enumerate(self.workflow.results):
                    item = self.tb_weights.item(i, 1)
                    if item and item.text().strip():
                        self._saved_weights[r.claim_id] = item.text().strip()
                        weights[r.claim_id] = parse_money(item.text().strip(), f"{r.creditor}自定义权重")
            except ValueError as exc:
                QMessageBox.warning(self, "输入有误", str(exc))
                return
        request = DistributionRequest(
            amount=amount,
            execution_fee=fee,
            court_costs=costs,
            fee_case_no=self.ed_fee_case.text().strip(),
            fee_offsets_claim=self.chk_fee_offset.isChecked(),
            basis=self.cb_basis.currentData() or BASIS_MONEY_DEBT,
            mode=self.cb_mode.currentData(),
            settle_priority_first=self.chk_priority_first.isChecked(),
            tie_break=self.cb_tie.currentData(),
            custom_weights=weights,
            custom_is_percentage=bool(self.cb_custom_unit.currentData()),
        )
        self._run(request)

    def _fill_distribution(self) -> None:
        self.tb_dist.setRowCount(0)
        self.txt_trace.clear()
        if not self.workflow or not self.workflow.distribution:
            return
        dist = self.workflow.distribution
        for line in dist.lines:
            i = self.tb_dist.rowCount()
            self.tb_dist.insertRow(i)
            values = [
                line.case_no, line.creditor, str(line.priority_rank), fmt(line.priority_amount),
                fmt(line.ordinary_amount), fmt(line.total), fmt(line.remaining_after),
            ]
            for c, v in enumerate(values):
                self.tb_dist.setItem(i, c, _item(v, c >= 3))
        trace = list(dist.trace)
        trace.append(
            f"可分配 {fmt(dist.distributable)} 元，分配基数 {fmt(dist.basis_total)} 元，"
            f"清偿率 {dist.settle_ratio_percent or '—'}。"
        )
        trace.append(f"分配合计 {fmt(dist.allocated_total)} 元，未分配 {fmt(dist.unallocated)} 元。")
        trace.extend(dist.warnings)
        self.txt_trace.setPlainText("\n".join(trace))

    # ================= ⑤ 复核 =================
    def _build_review_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        hint = QLabel("复核结论为「通过」才能导出正式文书；错误级问题必须修正，警告项请逐条核对后留痕。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#5A6072;")
        layout.addWidget(hint)
        self.lbl_review = QLabel("尚未复核")
        self.lbl_review.setStyleSheet("font-size:15px;font-weight:600;")
        layout.addWidget(self.lbl_review)
        self.tb_review = QTableWidget(0, 4)
        self.tb_review.setHorizontalHeaderLabels(["级别", "复核项", "说明", "对象"])
        self.tb_review.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.tb_review, 1)
        b = QPushButton("重新复核")
        b.clicked.connect(self._refresh_review)
        layout.addWidget(b, alignment=Qt.AlignRight)
        return w

    def _refresh_review(self) -> None:
        self.tb_review.setRowCount(0)
        if not self.workflow:
            self.lbl_review.setText("尚未复核")
            return
        report = self.workflow.review
        state = "通过" if report.passed else "存在错误，禁止出具正式文书"
        self.lbl_review.setText(f"复核结论：{state}（{report.summary()}）")
        self.lbl_review.setStyleSheet(
            "font-size:15px;font-weight:600;color:%s;" % ("#15803D" if report.passed else "#B91C1C")
        )
        self._update_step_hint()
        for item in report.items:
            i = self.tb_review.rowCount()
            self.tb_review.insertRow(i)
            self.tb_review.setItem(i, 0, _item(item.level_label))
            self.tb_review.setItem(i, 1, _item(item.title))
            self.tb_review.setItem(i, 2, _item(item.detail))
            self.tb_review.setItem(i, 3, _item(item.subject))

    # ================= ⑥ 导出 =================
    def _build_export_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        form = QFormLayout()
        self.ed_outdir = QLineEdit(str(Path.home() / "执行款分配输出"))
        self.ed_outdir.setToolTip("生成的 Word / Excel / PDF 存放目录，建议单独建目录归档")
        btn_browse = QPushButton("选择目录")
        btn_browse.clicked.connect(self._choose_outdir)
        row = QHBoxLayout()
        row.addWidget(self.ed_outdir); row.addWidget(btn_browse)
        form.addRow("输出目录：", self._wrap(row))
        self.ed_prefix = QLineEdit()
        self.ed_prefix.setPlaceholderText("留空则使用快照编号")
        form.addRow("文件名前缀：", self.ed_prefix)
        layout.addLayout(form)

        bar = QHBoxLayout()
        b_all = QPushButton("一键生成 方案 / 笔录 / Excel / PDF")
        b_all.setProperty("primary", True)
        b_all.clicked.connect(self._export_all)
        b_save = QPushButton("保存快照到数据库")
        b_save.clicked.connect(self._save_snapshot)
        bar.addWidget(b_all); bar.addWidget(b_save); bar.addStretch(1)
        layout.addLayout(bar)

        self.txt_export = QPlainTextEdit()
        self.txt_export.setReadOnly(True)
        layout.addWidget(self.txt_export, 2)

        layout.addWidget(QLabel("历史核算快照（可校验完整性）"))
        self.tb_snapshots = QTableWidget(0, 5)
        self.tb_snapshots.setHorizontalHeaderLabels(["快照编号", "生成时间", "截止日", "剩余债权合计", "指纹前 12 位"])
        self.tb_snapshots.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.tb_snapshots, 2)
        b_verify = QPushButton("校验选中快照")
        b_verify.clicked.connect(self._verify_snapshot)
        layout.addWidget(b_verify, alignment=Qt.AlignRight)
        self._refresh_snapshots()
        return w

    def _choose_outdir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", self.ed_outdir.text())
        if path:
            self.ed_outdir.setText(path)

    def _ensure_snapshot(self) -> bool:
        if self.workflow is None:
            QMessageBox.warning(self, "提示", "请先执行核算")
            return False
        if not self.workflow.review.passed:
            QMessageBox.critical(
                self,
                "复核未通过",
                "复核存在错误项，按开发纪律不得据此出具正式文书。\n请先处理复核问题。",
            )
            return False
        return True

    def _export_all(self) -> None:
        if not self._ensure_snapshot():
            return
        outdir = Path(self.ed_outdir.text().strip() or ".")
        debtors = [c.debtor.strip() for c in self.workflow.cases if (c.debtor or "").strip()]
        debtor = debtors[0] if debtors else self.ed_debtor.text().strip()
        try:
            paths = write_reports(
                self.workflow.snapshot, outdir, debtor=debtor, prefix=self.ed_prefix.text().strip()
            )
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", f"{type(exc).__name__}: {exc}")
            return
        lines = [f"已生成（均来自快照 {self.workflow.snapshot['snapshot_id']}）："]
        for key, p in paths.items():
            lines.append(f"  {key.upper():<6} {p}")
        self.txt_export.setPlainText("\n".join(lines))
        if not self._snapshot_saved:
            self._save_snapshot()

    def _save_snapshot(self) -> None:
        if self.workflow is None:
            return
        repo.save_snapshot(self.db, self.workflow.snapshot)
        self._snapshot_saved = True
        self._refresh_snapshots()
        QMessageBox.information(self, "已保存", f"快照 {self.workflow.snapshot['snapshot_id']} 已存入数据库")

    def _refresh_snapshots(self) -> None:
        self.tb_snapshots.setRowCount(0)
        for row in repo.list_snapshots(self.db, 50):
            i = self.tb_snapshots.rowCount()
            self.tb_snapshots.insertRow(i)
            self.tb_snapshots.setItem(i, 0, _item(row["id"]))
            self.tb_snapshots.setItem(i, 1, _item(row["created_at"]))
            self.tb_snapshots.setItem(i, 2, _item(row["cutoff"]))
            self.tb_snapshots.setItem(i, 3, _item(fmt(row["total_outstanding"]), True))
            self.tb_snapshots.setItem(i, 4, _item(row["sha256"][:12]))

    def _verify_snapshot(self) -> None:
        row = self.tb_snapshots.currentRow()
        if row < 0:
            return
        sid = self.tb_snapshots.item(row, 0).text()
        snap = repo.get_snapshot(self.db, sid)
        if not snap:
            QMessageBox.warning(self, "提示", "快照不存在")
            return
        ok = repo.verify_snapshot(snap)
        QMessageBox.information(
            self, "校验结果", "快照完整，内容未被改动。" if ok else "校验失败：快照内容与指纹不一致！"
        )

    # ================= ⑦ 设置 =================
    def _build_settings_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        personal_box = QGroupBox("个性化（只保存在本机，不影响计算结果）")
        gform = QFormLayout(personal_box)
        self.cb_accent = QComboBox()
        for key, (label, _main, _tint) in ACCENTS.items():
            self.cb_accent.addItem(label, key)
        self.cb_accent.setToolTip("切换界面主题色，立即生效")
        self.cb_accent.currentIndexChanged.connect(self._on_accent_changed)
        gform.addRow("界面主题色：", self.cb_accent)
        self.ed_default_court = QLineEdit()
        self.ed_default_court.setPlaceholderText("如：北京市朝阳区人民法院")
        self.ed_default_court.setToolTip("新增案件时自动带入的执行法院")
        gform.addRow("常用执行法院：", self.ed_default_court)
        self.ed_operator = QLineEdit()
        self.ed_operator.setPlaceholderText("如：张三")
        self.ed_operator.setToolTip("写入操作日志与核算快照，便于追溯是谁做的核算")
        gform.addRow("操作人（承办人）：", self.ed_operator)
        b_save_personal = QPushButton("保存个性化设置")
        b_save_personal.clicked.connect(self._save_personal)
        gform.addRow("", self._right_aligned(b_save_personal))
        layout.addWidget(personal_box)

        params_box = QGroupBox("计算口径（全部写入快照，可追溯）")
        pf = QFormLayout(params_box)
        self.cb_day_basis = QComboBox()
        self.cb_day_basis.addItem("365（推荐）", "365")
        self.cb_day_basis.addItem("360", "360")
        pf.addRow("日利率分母：", self.cb_day_basis)
        self.cb_start_rule = QComboBox()
        self.cb_start_rule.addItem("届满之次日（实务通行）", "next_day")
        self.cb_start_rule.addItem("届满之日（条文表述）", "expiry_date")
        pf.addRow("加倍利息起算：", self.cb_start_rule)
        self.cb_alloc = QComboBox()
        from ..core.settlement import ALLOCATION_ORDER_OPTIONS

        for value, label in ALLOCATION_ORDER_OPTIONS:
            self.cb_alloc.addItem(label, value)
        pf.addRow("清偿抵充顺序：", self.cb_alloc)
        self.chk_db_costs = QCheckBox("加倍利息基数包含诉讼费等费用")
        self.chk_db_fixed = QCheckBox("加倍利息基数包含判决确定的固定利息")
        pf.addRow("", self.chk_db_costs)
        pf.addRow("", self.chk_db_fixed)
        self.chk_lpr_verified = QCheckBox("LPR 参数已与官方公布值核对")
        pf.addRow("", self.chk_lpr_verified)
        b_save_params = QPushButton("保存口径")
        b_save_params.clicked.connect(self._save_params)
        pf.addRow("", self._right_aligned(b_save_params))
        layout.addWidget(params_box)

        lpr_box = QGroupBox("LPR 参数表（单位：%，仅本地保存，不联网）")
        ll = QVBoxLayout(lpr_box)
        self.tb_lpr = QTableWidget(0, 3)
        self.tb_lpr.setHorizontalHeaderLabels(["生效日", "一年期%", "五年期%"])
        self.tb_lpr.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        ll.addWidget(self.tb_lpr, 1)
        lb = QHBoxLayout()
        b_add_lpr = QPushButton("新增一行")
        b_del_lpr = QPushButton("删除选中")
        b_save_lpr = QPushButton("保存 LPR")
        b_import = QPushButton("从 JSON 导入")
        b_add_lpr.clicked.connect(lambda: self.tb_lpr.insertRow(self.tb_lpr.rowCount()))
        b_del_lpr.clicked.connect(self._del_lpr_row)
        b_save_lpr.clicked.connect(self._save_lpr)
        b_import.clicked.connect(self._import_lpr)
        lb.addWidget(b_add_lpr); lb.addWidget(b_del_lpr); lb.addWidget(b_save_lpr); lb.addWidget(b_import)
        lb.addStretch(1)
        ll.addLayout(lb)
        layout.addWidget(lpr_box, 1)

        sec_box = QGroupBox("数据安全")
        sl = QHBoxLayout(sec_box)
        b_backup = QPushButton("创建加密备份")
        b_restore = QPushButton("从备份恢复")
        b_chpass = QPushButton("修改数据库口令")
        b_audit = QPushButton("查看操作日志")
        b_backup.clicked.connect(self._backup)
        b_restore.clicked.connect(self._restore)
        b_chpass.clicked.connect(self._change_passphrase)
        b_audit.clicked.connect(self._show_audit)
        sl.addWidget(b_backup); sl.addWidget(b_restore); sl.addWidget(b_chpass); sl.addWidget(b_audit); sl.addStretch(1)
        layout.addWidget(sec_box)

        self.lbl_security = QLabel()
        self.lbl_security.setWordWrap(True)
        layout.addWidget(self.lbl_security)

        self._load_settings()
        return w

    def _load_settings(self) -> None:
        s = self.db.all_settings()
        self.cb_accent.blockSignals(True)
        self.cb_accent.setCurrentIndex(max(self.cb_accent.findData(s.get("ui_accent", DEFAULT_ACCENT)), 0))
        self.cb_accent.blockSignals(False)
        self.ed_default_court.setText(s.get("default_court", ""))
        self.ed_operator.setText(s.get("operator", ""))
        self.cb_day_basis.setCurrentIndex(max(self.cb_day_basis.findData(s.get("day_basis", "365")), 0))
        self.cb_start_rule.setCurrentIndex(max(self.cb_start_rule.findData(s.get("double_start_rule", "next_day")), 0))
        self.cb_alloc.setCurrentIndex(max(self.cb_alloc.findData(s.get("allocation_order", "")), 0))
        self.chk_db_costs.setChecked(s.get("double_base_includes_costs") == "1")
        self.chk_db_fixed.setChecked(s.get("double_base_includes_fixed_interest") == "1")
        self.chk_lpr_verified.setChecked(s.get("lpr_verified") == "1")

        self.tb_lpr.setRowCount(0)
        for entry in repo.load_lpr(self.db).entries:
            i = self.tb_lpr.rowCount()
            self.tb_lpr.insertRow(i)
            self.tb_lpr.setItem(i, 0, QTableWidgetItem(entry.effective_date.isoformat()))
            self.tb_lpr.setItem(i, 1, QTableWidgetItem(f"{float(entry.one_year) * 100:.2f}"))
            self.tb_lpr.setItem(i, 2, QTableWidgetItem(f"{float(entry.five_year) * 100:.2f}" if entry.five_year else ""))

        self.lbl_security.setText(
            f"数据库：{self.db.path}\n"
            f"加密状态：{self._encryption_label()}\n"
            f"规则版本：{self.rule_set.version}　规则指纹：{self.rule_set.fingerprint[:16]}…\n"
            "本程序不联网、不上传任何案件数据、不接入云端 AI。"
        )

    def _on_accent_changed(self) -> None:
        """切换主题色立即生效，同时记入设置，下次启动沿用。"""
        key = self.cb_accent.currentData() or DEFAULT_ACCENT
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, key)
        self.db.set_setting("ui_accent", key)

    def _save_personal(self) -> None:
        self.db.set_setting("ui_accent", self.cb_accent.currentData() or DEFAULT_ACCENT)
        self.db.set_setting("default_court", self.ed_default_court.text().strip())
        self.db.set_setting("operator", self.ed_operator.text().strip())
        self.db.log("保存个性化设置")
        QMessageBox.information(self, "已保存", "个性化设置已保存，界面主题色立即生效")

    def _save_params(self) -> None:
        self.db.set_setting("day_basis", self.cb_day_basis.currentData())
        self.db.set_setting("double_start_rule", self.cb_start_rule.currentData())
        self.db.set_setting("allocation_order", self.cb_alloc.currentData())
        self.db.set_setting("double_base_includes_costs", "1" if self.chk_db_costs.isChecked() else "0")
        self.db.set_setting("double_base_includes_fixed_interest", "1" if self.chk_db_fixed.isChecked() else "0")
        self.db.set_setting("lpr_verified", "1" if self.chk_lpr_verified.isChecked() else "0")
        self.db.log("保存计算口径")
        QMessageBox.information(self, "已保存", "计算口径已保存，下次核算生效")

    def _del_lpr_row(self) -> None:
        rows = sorted({i.row() for i in self.tb_lpr.selectedIndexes()}, reverse=True)
        for r in rows:
            self.tb_lpr.removeRow(r)

    def _save_lpr(self) -> None:
        from ..core.interest import LprEntry, LprTable

        entries = []
        try:
            for r in range(self.tb_lpr.rowCount()):
                d = self.tb_lpr.item(r, 0)
                one = self.tb_lpr.item(r, 1)
                if not d or not one:
                    continue
                five = self.tb_lpr.item(r, 2)
                entries.append(
                    LprEntry(
                        effective_date=date.fromisoformat(d.text().strip().replace("/", "-")),
                        one_year=D(one.text().strip()) / Decimal("100"),
                        five_year=D(five.text().strip()) / Decimal("100") if five and five.text().strip() else None,
                    )
                )
        except Exception as exc:
            QMessageBox.warning(self, "输入有误", f"LPR 数据格式错误：{exc}")
            return
        repo.save_lpr(self.db, LprTable(entries))
        QMessageBox.information(self, "已保存", "LPR 参数已保存到本地数据库")

    def _import_lpr(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 LPR JSON", "", "JSON 文件 (*.json)")
        if not path:
            return
        try:
            repo.import_lpr_json(self.db, path)
        except Exception as exc:
            QMessageBox.critical(self, "导入失败", str(exc))
            return
        self._load_settings()
        QMessageBox.information(self, "已导入", "LPR 参数已导入")

    def _backup(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存加密备份", "执行款工具备份.bak", "备份文件 (*.bak)")
        if not path:
            return
        from PySide6.QtWidgets import QInputDialog

        pw, ok = QInputDialog.getText(self, "备份口令", "请为备份设置口令：", QLineEdit.Password)
        if not ok or len(pw) < 6:
            QMessageBox.warning(self, "提示", "备份口令至少 6 位")
            return
        try:
            repo.create_backup(self.db, path, pw)
        except Exception as exc:
            QMessageBox.critical(self, "备份失败", str(exc))
            return
        QMessageBox.information(self, "完成", "备份已创建（AES-256-GCM 加密）")

    def _restore(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择备份文件", "", "备份文件 (*.bak)")
        if not path:
            return
        from PySide6.QtWidgets import QInputDialog

        pw, ok = QInputDialog.getText(self, "备份口令", "请输入备份口令：", QLineEdit.Password)
        if not ok:
            return
        if QMessageBox.question(self, "确认", "恢复将覆盖当前数据库，是否继续？") != QMessageBox.Yes:
            return
        try:
            self.db.close()
            repo.restore_backup(self.db.path, path, pw)
            self.db.open()
        except Exception as exc:
            QMessageBox.critical(self, "恢复失败", str(exc))
            return
        self._load_cases()
        self._load_settings()
        QMessageBox.information(self, "完成", "已从备份恢复")

    def _change_passphrase(self) -> None:
        if not self.db.encrypted:
            QMessageBox.warning(self, "提示", "当前处于明文模式，无法修改数据库口令")
            return
        dlg = ChangePassphraseDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        old_pw, new_pw = dlg.values()
        try:
            self.db.change_passphrase(old_pw, new_pw)
        except Exception as exc:
            QMessageBox.critical(self, "修改失败", str(exc))
            return
        QMessageBox.information(self, "完成", "数据库口令已修改并完成重新加密，下次启动请使用新口令。")

    def _show_audit(self) -> None:
        rows = self.db.list_audit(300)
        text = "\n".join(" | ".join(str(c) for c in row) for row in rows) or "（暂无日志）"
        dlg = QDialog(self)
        dlg.setWindowTitle("操作日志")
        dlg.resize(900, 600)
        lay = QVBoxLayout(dlg)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(text)
        lay.addWidget(view)
        dlg.exec()
