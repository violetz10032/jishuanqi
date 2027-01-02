"""界面冒烟脚本（第二阶段新增交互：候选案件、标的物、优先权、规则确认、草稿导出）。

在无 Android 设备的桌面环境用真实 Kivy App 实例走一遍新增界面逻辑，
只用于发现 KV/控件/回调层面的运行错误，不等同于真机验收。

运行：KIVY_NO_ARGS=1 python tools/ui_smoke_assets.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import traceback
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="execfund-smoke-"))
os.environ["EXECFUND_MOBILE_DB"] = str(TMP / "smoke.db")
os.environ.setdefault("KIVY_NO_ARGS", "1")


def main() -> int:
    from kivy.clock import Clock

    from app.core.models import AssetExpense, Claim, Priority, RateSegment
    from app.mobile.app import ExecFundApp

    app = ExecFundApp()
    app.build()
    app.export_dir = lambda: (TMP / "exports").mkdir(parents=True, exist_ok=True) or (TMP / "exports")
    app.on_unlock("Smoke-Pass-123", "Smoke-Pass-123")
    c = app.controller
    assert c is not None, "解锁失败"

    # 1. 已有案件（同一被执行人）→ 新建任务不得自动带入，只作为候选
    for no, creditor, principal in (
        ("（2026）执1号", "甲银行", "100000"),
        ("（2026）执2号", "乙公司", "50000"),
    ):
        case = c.new_case(no, "张三")
        case.claims.append(
            Claim(
                id=f"cl-{no[-2:]}",
                creditor=creditor,
                principal=Decimal(principal),
                rate_segments=[RateSegment(start=date(2024, 1, 1), annual_rate=Decimal("0.05"))],
                interest_start=date(2024, 1, 1),
            )
        )
        c.save_case(case)
    c.set_setting("operator", "冒烟操作人")

    app.goto_task_new()
    screen = app.sm.get_screen("task_new")
    screen.ids.name.text = "界面冒烟任务"
    screen.ids.debtor.text = "张三"
    screen.ids.amount.text = "1000"
    screen.ids.cutoff.text = "2026-01-31"
    app.submit_task_new()
    assert c.task is not None and c.task.case_ids == [], "不得自动带入同名案件"
    print("[1] 新建任务不自动带入案件 OK")

    # 2. 候选案件弹窗渲染（不崩溃）
    app.open_case_picker()
    Clock.tick()
    print("[2] 候选案件弹窗渲染 OK，候选数 =", len(c.candidate_cases("张三")))
    # 关闭所有弹窗
    from kivy.uix.popup import Popup
    from kivy.core.window import Window

    for w in list(Window.children):
        if isinstance(w, Popup):
            w.dismiss()

    # 3. 勾选案件纳入
    case_ids = [row["id"] for row in c.candidate_cases("张三")]
    assert c.add_cases_selected(case_ids) == 2
    app.refresh_task_cases()
    print("[3] 勾选纳入案件 OK")

    # 4. 进入执行款页，录入并核对标的物
    app.goto_task_fund()
    app.open_asset_form()
    Clock.tick()
    for w in list(Window.children):
        if isinstance(w, Popup):
            w.dismiss()
    asset = c.new_asset(
        "测试房产",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        disposal_amount=Decimal("520000"),
        actual_received_amount=Decimal("500000"),
        expense_items=[AssetExpense(name="评估费", amount=Decimal("5000")).to_dict()],
        remainder_to_common=None,
    )
    assert asset is not None
    try:
        c.verify_asset(asset.asset_id, "冒烟操作人")
        raise AssertionError("剩余款项未确认时不应允许核对通过")
    except ValueError as exc:
        print("[4] 核对前校验（剩余款项未确认被拒绝）OK：", exc)
    c.set_asset_remainder(asset.asset_id, True)
    c.verify_asset(asset.asset_id, "冒烟操作人", "已核对到账回单")
    app.refresh_assets()
    app.open_asset_form(asset.asset_id)
    Clock.tick()
    for w in list(Window.children):
        if isinstance(w, Popup):
            w.dismiss()
    print("[5] 标的物录入/核对/编辑弹窗 OK")

    # 5. 债权编辑页优先权标的物关联（保存 → 核对）
    first_case = c.task_cases()[0]
    app.open_case(first_case.id)
    app.edit_claim(0)
    claim_screen = app.sm.get_screen("claim_edit")
    assert claim_screen.ids.priority_asset.text == "未关联标的物"
    claim_screen.ids.priority_type.text = "抵押权"
    claim_screen.ids.secured.text = "350000"
    claim_screen.ids.priority_asset.text = app.priority_asset_display[1]
    claim_screen.ids.priority_rank.text = "1"
    claim_screen.ids.priority_registered.text = "已登记"
    claim_screen.ids.priority_reg_date.text = "2024-01-01"
    claim_screen.ids.priority_scope.text = "全部本息"
    claim_screen.ids.priority_actor.text = "冒烟操作人"
    app.save_claim()
    app.open_case(first_case.id)
    app.edit_claim(0)
    assert app.sm.get_screen("claim_edit").ids.priority_asset.text == app.priority_asset_display[1]
    app.verify_current_priority()
    saved = c.case(first_case.id).claims[0]
    assert saved.priority.verified and saved.priority.asset_id == asset.asset_id
    print("[6] 优先权关联标的物并核对 OK")

    # 6. 责任关系弹窗
    app.goto_task_fund()
    app.open_liability_form()
    Clock.tick()
    rel = c.add_liability(
        "sole", ["张三"], basis="（2026）执1号、执2号", note="单被执行人一般情形，不需建关系（仅验证渲染）"
    )
    for w in list(Window.children):
        if isinstance(w, Popup):
            w.dismiss()
    if rel is not None:
        c.remove_liability(rel.id)
    print("[7] 责任关系弹窗渲染 OK")

    # 7. 核算 + 分配（标的物模式）
    c.save_task(amount="0", unknown_fund_amount="0", execution_fee="0", other_fees="0", cutoff="2026-01-31")
    app.goto_task_fund()
    fund_screen = app.sm.get_screen("task_fund")
    fund_screen.ids.fund_amount.text = "1"
    fund_screen.ids.fund_unknown.text = "0"
    fund_screen.ids.fund_fee.text = "0"
    fund_screen.ids.fund_other.text = "0"
    app._fund_cache = app._fund_values()
    cutoff = date(2026, 1, 31)
    wf = c.compute(cutoff)
    assert wf is not None, c.last_error
    dist = c.distribute("1", "0")
    assert dist is not None and dist.asset_mode, c.last_error
    print("[8] 多标的物模式核算与分配 OK：可分配", dist.distributable, "已分配", dist.allocated_total)

    # 8. 复核页：关键事实 + 适用规则逐项确认
    app.goto_task_review()
    Clock.tick()
    review_screen = app.sm.get_screen("task_review")
    review_screen.ids.rule_actor.text = "冒烟操作人"
    app.on_fact_change("bankruptcy_accepted", "否")
    app.on_fact_change("cross_criminal", "否")
    for _ in range(30):
        tasks = [t for t in c.rule_tasks() if t["status"] == "applicable"]
        if not tasks:
            break
        item = next(it for t in tasks for it in t["items"] if not it["confirmed"])
        app.toggle_rule_item(tasks[0]["rule_id"], item["item"], True)
    assert not [t for t in c.rule_tasks() if t["status"] == "applicable"], "规则确认未收敛"
    if c.needs_common_fund_verification():
        review_screen.ids.review_actor.text = "冒烟复核人"
        review_screen.ids.fund_source_desc.text = "案款专户到账"
        app.verify_common_fund_now()
    print("[9] 复核页规则与资金逐项确认 OK，剩余阻断：", c.review_blockers())

    # 9. 草稿导出（阻断未清或未签署时）与正式导出
    app.goto_task_export()
    Clock.tick()
    if c.review_blockers():
        app._generate_materials(draft=True)
        print("[10] 阻断状态导出草稿 OK，阻断项：", c.review_blockers())
    review_screen.ids.review_actor.text = "冒烟复核人"
    app.confirm_review_now()
    Clock.tick()
    if c.formal_ready():
        app._generate_materials(draft=False)
        print("[11] 正式导出 OK")
    else:
        print("[11] 当前仍未满足正式导出条件，阻断项：", c.review_blockers())
    exported = list((TMP / "exports").glob("*")) if (TMP / "exports").exists() else []
    print("     导出目录文件数：", len(exported))

    # 10. 生命周期：暂停/恢复不清数据
    app.on_pause()
    app.on_resume()
    app.on_stop()
    print("UI_SMOKE_OK")
    return 0


if __name__ == "__main__":
    code = 0
    try:
        code = main()
    except Exception:
        traceback.print_exc()
        code = 1
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        shutil.rmtree(TMP, ignore_errors=True)
    os._exit(code)
