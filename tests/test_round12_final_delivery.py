"""最终交付优化回归测试：
1. 正式当事人送达文书（分配方案 Word、按当事人分页的送达及意见确认书 Word、核算明细 Excel、PDF）；
2. 当事人正式版与内部留痕版严格分离（正式文书无版本/哈希/工具调试字样，内部评议笔录与 Excel 保留完整留痕）；
3. Android 纯标准库 docx_lite 与 fpdf2 pdf_lite 均具备 A4、重复表头、页码、分页、金额对齐；
4. 日期选择器直选年份/月份、快捷日期（今天/昨天/本月首日/本月末日）及全字段接入；
5. 应用内逐文件独立卡片（预览/打开/分享/另存）、离线预览（含 Excel 工作表切换）与 MIME 精确映射；
6. 保持零联网权限、不降低正式导出复核门槛。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.distribution import MODE_PROPORTIONAL, DistributionRequest
from app.core.interest import LprEntry, LprTable
from app.core.models import Claim, Priority, RateSegment
from app.export.docx_lite import build_docx
from app.export.plan_content import (
    build_minutes_blocks,
    build_plan_blocks,
    build_receipt_blocks,
    receipt_parties,
    render_blocks_preview_text,
)
from app.mobile.file_picker import _mime_for_filename
from app.mobile.controller import open_session
from app.mobile.ui_util import date_picker_shortcuts
from app.rules.engine import RuleSet
from app.service import run_workflow, write_reports

from helpers import confirm_all_rules


@pytest.fixture()
def session(tmp_path):
    sess = open_session(tmp_path / "r12.db", "123456")
    try:
        yield sess
    finally:
        sess.store.close()


INTERNAL_FORBIDDEN_TOKENS = (
    "快照编号",
    "快照指纹",
    "引擎版本",
    "规则版本",
    "程序版本",
    "执行款核算与分配工具",
    "内部核算留痕",
    "复核说明",
)


def _verified_multi_creditor_session(session):
    """构造已完成全部人工核实与复核签署的多债权人任务。"""
    c = session.controller
    cutoff = date(2026, 6, 30)
    c.new_task(name="张某执行款分配", debtor="张某", cutoff=cutoff, amount="120000")
    c.save_task(execution_fee="1500", other_fees="500")
    c1 = c.new_case("（2026）京0105执1001号", "张某")
    c1.court = "北京市朝阳区人民法院"
    c1.effective_date = date(2025, 1, 10)
    c1.expiry_date = date(2025, 1, 20)
    c1.measure_date = date(2025, 2, 1)
    c1.claims.append(
        Claim(
            id="cl-a",
            creditor="甲银行北京分行",
            principal=Decimal("100000"),
            court_costs=Decimal("1200"),
            interest_start=date(2025, 1, 21),
            rate_segments=[RateSegment(start=date(2025, 1, 21), annual_rate=Decimal("0.06"))],
        )
    )
    c2 = c.new_case("（2026）京0105执1002号", "张某")
    c2.court = "北京市朝阳区人民法院"
    c2.effective_date = date(2025, 2, 10)
    c2.expiry_date = date(2025, 2, 20)
    c2.measure_date = date(2025, 3, 1)
    c2.claims.append(
        Claim(
            id="cl-b",
            creditor="乙建材有限公司",
            principal=Decimal("150000"),
            court_costs=Decimal("800"),
            interest_start=date(2025, 2, 21),
            rate_segments=[RateSegment(start=date(2025, 2, 21), annual_rate=Decimal("0.045"))],
        )
    )
    c.save_case(c1)
    c.save_case(c2)
    c.attach_cases([c1.id, c2.id])
    assert c.compute(cutoff) is not None
    assert c.distribute("120000", "1500", court_costs="500") is not None
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    c.verify_common_fund("王法官", "已核对案款专户入账回单", source_name="银行扣划案款")
    confirm_all_rules(c, actor="王法官")
    c.confirm_review("李庭长", "已核对两案执行依据、利率与入账凭证")
    assert c.formal_ready() is True
    return c


def test_formal_party_vs_internal_separation_and_four_materials(session, tmp_path):
    """正式输出包含 4 类正式材料 + 内部存档笔录，且当事人版彻底不含内部技术与复核调试字样。"""
    from docx import Document
    from openpyxl import load_workbook

    c = _verified_multi_creditor_session(session)
    snap = c.workflow.snapshot
    paths = c.export(tmp_path / "formal", debtor="张某")
    assert set(paths) == {"word", "receipt", "excel", "pdf", "minutes"}
    for key, p in paths.items():
        assert p.exists() and p.stat().st_size > 2000, key
        assert not p.name.startswith("草稿")
        assert snap["snapshot_id"] not in p.name, f"正式文件名不应暴露内部快照编号：{p.name}"

    # 1) 《执行财产分配方案》Word（当事人版）
    plan_doc = Document(str(paths["word"]))
    plan_text = "\n".join(
        [p.text for p in plan_doc.paragraphs]
        + [cell.text for t in plan_doc.tables for r in t.rows for cell in r.cells]
    )
    for required in ("北京市朝阳区人民法院", "执行财产分配方案", "甲银行北京分行", "乙建材有限公司", "分配法律依据", "异议"):
        assert required in plan_text, required
    for forbidden in (*INTERNAL_FORBIDDEN_TOKENS, snap["snapshot_id"], snap["payload_hash"], "李庭长"):
        assert forbidden not in plan_text, f"正式分配方案不应包含内部信息：{forbidden}"
    with ZipFile(paths["word"]) as zf:
        plan_xml = zf.read("word/document.xml").decode("utf-8")
        assert "w:tblHeader" in plan_xml, "Word 表格应设置跨页重复表头"
        assert "w:cantSplit" in plan_xml, "Word 表格行应防止跨页截断"
        footer_files = [n for n in zf.namelist() if n.startswith("word/footer")]
        assert footer_files, "Word 正式文书应含页码页脚"
        footer_xml = zf.read(footer_files[0]).decode("utf-8")
        assert "PAGE" in footer_xml and "NUMPAGES" in footer_xml

    # 2) 《分配方案送达及意见确认书》Word（按当事人分生成，2 申请执行人 + 1 被执行人 = 3 份）
    parties = receipt_parties(snap, "张某")
    assert len(parties) == 3
    receipt_doc = Document(str(paths["receipt"]))
    receipt_text = "\n".join(
        [p.text for p in receipt_doc.paragraphs]
        + [cell.text for t in receipt_doc.tables for r in t.rows for cell in r.cells]
    )
    for required in (
        "分配方案送达及意见确认书",
        "甲银行北京分行",
        "乙建材有限公司",
        "张某",
        "（2026）京0105执1001号",
        "（2026）京0105执1002号",
        "签收本分配方案仅证明您已收到该文书",
        "亦不得解释为放弃法定异议权",
        "无异议",
        "有异议",
        "异议内容填写区域",
        "当事人签名 / 盖章",
        "签收日期",
        "联系电话",
    ):
        assert required in receipt_text, required
    for forbidden in (*INTERNAL_FORBIDDEN_TOKENS, snap["snapshot_id"], snap["payload_hash"], "李庭长"):
        assert forbidden not in receipt_text, f"送达确认书不应包含内部信息：{forbidden}"
    with ZipFile(paths["receipt"]) as zf:
        r_xml = zf.read("word/document.xml").decode("utf-8")
        assert r_xml.count('w:type="page"') >= 2, "3 位当事人应使用分页符独立成页"

    # 3) 《合议庭评议笔录（内部存档）》保留快照编号、哈希、版本、复核人与复核说明
    min_doc = Document(str(paths["minutes"]))
    min_text = "\n".join(p.text for p in min_doc.paragraphs)
    for must_keep in (snap["snapshot_id"], snap["payload_hash"], "引擎版本", "规则版本", "李庭长"):
        assert must_keep in min_text, f"内部评议笔录应保留留痕：{must_keep}"

    # 4) Excel 与 Word、PDF 金额完全一致
    wb = load_workbook(str(paths["excel"]))
    ws_dist = wb["分配结果"]
    excel_allocs = [
        round(float(row[7]), 2)
        for row in ws_dist.iter_rows(min_row=2, values_only=True)
        if row and row[0] not in (None, "合计") and isinstance(row[7], (int, float))
    ]
    snap_allocs = [round(float(Decimal(line["total"])), 2) for line in snap["distribution"]["lines"]]
    assert excel_allocs == snap_allocs

    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(str(paths["pdf"]))
    pdf_text = "".join(page.extract_text() or "" for page in reader.pages)
    for forbidden in (*INTERNAL_FORBIDDEN_TOKENS, snap["snapshot_id"], snap["payload_hash"], "李庭长"):
        assert forbidden not in pdf_text, f"正式 PDF 不应包含内部信息：{forbidden}"
    for line in snap["distribution"]["lines"]:
        whole, _, cents = line["total"].partition(".")
        money_str = f"{int(whole):,}.{cents}"
        assert money_str in plan_text
        assert money_str in pdf_text


def test_android_docx_lite_and_pdf_lite_court_formatting(session, tmp_path):
    """Android 纯标准库 docx_lite 与 fpdf2 pdf_lite 必须具备规范排版与正式/内部隔离。"""
    c = _verified_multi_creditor_session(session)
    snap = c.workflow.snapshot

    plan_p = build_docx(snap, tmp_path / "lite_plan.docx", debtor="张某", court="北京市朝阳区人民法院", kind="plan")
    receipt_p = build_docx(snap, tmp_path / "lite_receipt.docx", debtor="张某", court="北京市朝阳区人民法院", kind="receipt")
    minutes_p = build_docx(snap, tmp_path / "lite_minutes.docx", debtor="张某", court="北京市朝阳区人民法院", kind="minutes")

    with ZipFile(plan_p) as zf:
        assert "word/header1.xml" not in zf.namelist(), "正式版不生成草稿页眉"
        assert "word/footer1.xml" in zf.namelist()
        ftr = zf.read("word/footer1.xml").decode("utf-8")
        assert "PAGE" in ftr and "NUMPAGES" in ftr
        xml = zf.read("word/document.xml").decode("utf-8")
        assert 'w:w="11906" w:h="16838"' in xml  # A4
        assert "<w:tblHeader/>" in xml
        assert "<w:cantSplit/>" in xml
        assert snap["snapshot_id"] not in xml and snap["payload_hash"] not in xml

    with ZipFile(receipt_p) as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
        assert xml.count('<w:br w:type="page"/>') == 2
        assert "亦不得解释为放弃法定异议权" in xml
        assert snap["snapshot_id"] not in xml

    with ZipFile(minutes_p) as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
        assert snap["snapshot_id"] in xml and snap["payload_hash"] in xml

    # 离线预览文本同样与对应版本一致
    plan_preview = render_blocks_preview_text(build_plan_blocks(snap, court="北京市朝阳区人民法院", debtor="张某"))
    receipt_preview = render_blocks_preview_text(build_receipt_blocks(snap, court="北京市朝阳区人民法院", debtor="张某"))
    minutes_preview = render_blocks_preview_text(build_minutes_blocks(snap, court="北京市朝阳区人民法院", debtor="张某"))
    assert "执行财产分配方案" in plan_preview and snap["snapshot_id"] not in plan_preview
    assert "分配方案送达及意见确认书" in receipt_preview and "第 2 份 / 分页" in receipt_preview
    assert snap["snapshot_id"] in minutes_preview

    # Android fpdf2 链路（有中文字体时执行完整生成与校验）
    fpdf = pytest.importorskip("fpdf")
    assert fpdf is not None
    from app.export.pdf_lite import _candidate_fonts, export_pdf_lite

    if _candidate_fonts():
        pdf_out = export_pdf_lite(snap, tmp_path / "lite.pdf", debtor="张某", court="北京市朝阳区人民法院")
        assert pdf_out.exists() and pdf_out.read_bytes()[:5] == b"%PDF-"
        pypdf = pytest.importorskip("pypdf")
        reader = pypdf.PdfReader(str(pdf_out))
        txt = "".join(p.extract_text() or "" for p in reader.pages)
        assert "执行款核算与分配工具" not in txt
        assert snap["snapshot_id"] not in txt


def test_draft_gate_marks_receipt_and_blocks_formal(session, tmp_path):
    """未完成核实与复核时继续严禁正式输出，草稿模式下送达确认书同样显著标红为草稿。"""
    c = session.controller
    c.new_task(name="未复核草稿测试", debtor="赵六", cutoff=date(2026, 6, 30), amount="50000")
    case = c.new_case("（2026）执901号", "赵六")
    case.claims.append(Claim(id="cl1", creditor="申请执行人甲", principal=Decimal("80000")))
    c.save_case(case)
    c.attach_cases([case.id])
    assert c.compute(date(2026, 6, 30)) is not None
    assert c.distribute("50000", "0") is not None
    assert c.formal_ready() is False

    with pytest.raises(RuntimeError):
        c.export(tmp_path / "formal_blocked")

    draft_paths = c.export(tmp_path / "draft_only", draft=True)
    assert "receipt" in draft_paths
    assert draft_paths["receipt"].name.startswith("草稿-待复核-")
    with ZipFile(draft_paths["receipt"]) as zf:
        assert "草稿／待复核" in zf.read("word/header1.xml").decode("utf-8")
        assert "不得向当事人正式送达" in zf.read("word/document.xml").decode("utf-8")


def test_date_picker_shortcuts_and_mime_and_offline_permissions():
    """验证快捷日期（含闰年/平年/跨年）、精确 MIME 映射，以及 buildozer.spec 零联网权限。"""
    leap = date_picker_shortcuts(date(2024, 2, 15))
    assert leap == {
        "今天": date(2024, 2, 15),
        "昨天": date(2024, 2, 14),
        "本月首日": date(2024, 2, 1),
        "本月末日": date(2024, 2, 29),
    }
    non_leap = date_picker_shortcuts(date(2025, 2, 10))
    assert non_leap["本月末日"] == date(2025, 2, 28)
    new_year = date_picker_shortcuts(date(2026, 1, 1))
    assert new_year["昨天"] == date(2025, 12, 31)
    assert new_year["本月首日"] == date(2026, 1, 1)
    assert new_year["本月末日"] == date(2026, 1, 31)

    assert _mime_for_filename("方案.docx") == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert _mime_for_filename("明细.xlsx") == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert _mime_for_filename("方案.pdf") == "application/pdf"

    spec_text = (Path(__file__).resolve().parents[1] / "buildozer.spec").read_text(encoding="utf-8")
    for line in spec_text.splitlines():
        if line.strip().startswith("android.permissions"):
            assert line.strip() == "android.permissions =", f"不得新增任何网络或外部权限：{line}"


def _headless_app(tmp_path, monkeypatch):
    pytest.importorskip("kivy")
    from kivy.core.window import Window
    from app.mobile.app import ExecFundApp

    Window.size = (360, 640)
    db_file = tmp_path / "r12_mobile.db"
    monkeypatch.setenv("EXECFUND_MOBILE_DB", str(db_file))
    app = ExecFundApp()
    app.build()
    app.on_unlock("123456", "123456")
    app._dismiss_open_popups()
    return app


def _collect_button_texts(widget) -> list[str]:
    from kivy.uix.button import Button

    found: list[str] = []
    if isinstance(widget, Button):
        found.append(widget.text)
    for child in getattr(widget, "children", ()):
        found.extend(_collect_button_texts(child))
    return found


def test_kivy_per_file_export_management_and_offline_preview(tmp_path, monkeypatch):
    """无头 Kivy 回归：导出页为每份文件渲染独立卡片（预览/打开/分享/另存），离线预览可打开 Word/确认书/Excel/PDF。"""
    app = _headless_app(tmp_path, monkeypatch)
    try:
        c = app.controller
        cutoff = date(2026, 6, 30)
        c.new_task(name="手机导出管理测试", debtor="张某", cutoff=cutoff, amount="80000")
        case = c.new_case("（2026）执501号", "张某")
        case.court = "测试人民法院"
        case.claims.append(Claim(id="cl1", creditor="申请执行人甲", principal=Decimal("100000")))
        c.save_case(case)
        c.attach_cases([case.id])
        c.compute(cutoff)
        c.distribute("80000", "500")
        c.set_key_fact("bankruptcy_accepted", "no")
        c.set_key_fact("cross_criminal", "no")
        c.verify_common_fund("复核人", "核对流水")
        confirm_all_rules(c, actor="复核人")
        c.confirm_review("复核人", "同意正式导出")

        app.goto_task_export()
        app.generate_materials()
        assert set(app._last_export_paths) == {"word", "receipt", "excel", "pdf", "minutes"}

        file_list = app.sm.get_screen("task_export").ids.file_list
        assert len(file_list.children) == 5, "5 份导出文件应各自拥有独立卡片"
        for card in file_list.children:
            btns = _collect_button_texts(card)
            for action_text in ("应用内预览", "WPS/应用打开", "分享", "另存"):
                assert action_text in btns, f"每个文件卡片必须包含「{action_text}」按钮：{btns}"

        # 依次验证应用内离线预览（含 Excel 工作表读取）在标准与特大号长辈模式下均正常打开关闭
        for key in ("word", "receipt", "excel", "pdf", "minutes"):
            popup = app.preview_export_file(key)
            assert popup is not None
            popup.dismiss()

        app.toggle_elder_mode(True)
        app.set_font_tier("xlarge")
        app.refresh_export()
        popup_xl = app.preview_export_file("excel")
        assert popup_xl is not None
        popup_xl.dismiss()
    finally:
        app.on_stop()


def test_kivy_date_picker_direct_year_month_shortcuts_and_all_inputs(tmp_path, monkeypatch):
    """无头 Kivy 回归：日历支持直选年份/月份及 4 项快捷日期，并覆盖利率分段与清偿记录入口。"""
    app = _headless_app(tmp_path, monkeypatch)
    try:
        from app.mobile.ui_base import FormInput

        target = FormInput(text="2025-05-10")
        popup = app.open_date_picker(target)
        assert popup is not None
        api = popup._date_picker_api
        # 4 个快捷日期按钮全部存在
        assert set(api["shortcuts"]) == {"今天", "昨天", "本月首日", "本月末日"}
        # 直选年份 + 直选月份，无需逐月翻页
        api["toggle_years"]()
        assert popup._date_picker_state["view"] == "years"
        api["select_year"](2019)
        assert popup._date_picker_state["year"] == 2019
        assert popup._date_picker_state["view"] == "days"
        api["toggle_months"]()
        assert popup._date_picker_state["view"] == "months"
        api["select_month"](11)
        assert popup._date_picker_state["month"] == 11
        api["choose"](date(2019, 11, 20))
        assert target.text == "2019-11-20"

        # 快捷按钮点击回填
        popup2 = app.open_date_picker(target)
        popup2._date_picker_api["shortcuts"]["本月首日"].trigger_action(duration=0)
        assert target.text == date.today().replace(day=1).isoformat()

        # 利率分段弹窗、清偿记录弹窗、加倍利息排除区间弹窗均接入「选日期」
        c = app.controller
        case = c.new_case("（2026）执601号", "张某")
        c.save_case(case)
        app.open_case(case.id)
        app.new_claim()

        seg_popup = app.edit_segment(0) if app._segments else None
        if seg_popup is None:
            app._segments.append({"start": "", "end": "", "annual": "6", "multiple": "", "plus": "", "term": "1y", "label": ""})
            seg_popup = app.edit_segment(0)
        assert seg_popup is not None
        assert _collect_button_texts(seg_popup.content).count("选日期") == 2
        seg_popup.dismiss()

        pay_popup = app.open_payment_quick_add()
        assert pay_popup is not None
        assert "选日期" in _collect_button_texts(pay_popup.content)
        pay_popup.dismiss()

        ex_popup = app.open_exclusion_quick_add()
        assert ex_popup is not None
        assert _collect_button_texts(ex_popup.content).count("选日期") == 2
        ex_popup.dismiss()
    finally:
        app.on_stop()
