"""无障碍、长辈友好填写辅助与离线本地语音朗读（纯 Python，不依赖 Kivy）。

设计原则：
1. 100% 离线运行：本地语音朗读仅调用设备系统离线 TTS 朗读「字段填写说明」，绝不联网、绝不上传案件信息；
2. 兼容 Android 系统字体缩放（fontScale）与 TalkBack 语义标签，桌面与 CI 环境安全回退；
3. 金额/数字输入字符过滤支持自动转换全角数字与句点，实时拦截非法字符；
4. 每个专业字段提供通俗解释、填写示例与常见错误提示，辅助填写但不替代法律判断。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Any

# 全角数字与标点映射（长辈使用中文输入法时常误输全角字符）
_FULLWIDTH_TRANS = str.maketrans(
    {
        "０": "0",
        "１": "1",
        "２": "2",
        "３": "3",
        "４": "4",
        "５": "5",
        "６": "6",
        "７": "7",
        "８": "8",
        "９": "9",
        "．": ".",
        "。": ".",
        "－": "-",
        "，": ",",
    }
)


def read_android_font_scale() -> float:
    """读取 Android 系统字体缩放比例（fontScale），非 Android 或异常时安全回退 1.0。"""
    try:
        from jnius import autoclass  # type: ignore

        scale = None
        try:
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is not None:
                scale = float(activity.getResources().getConfiguration().fontScale)
        except Exception:
            scale = None
        if scale is None:
            res = autoclass("android.content.res.Resources").getSystem()
            if res is not None:
                scale = float(res.getConfiguration().fontScale)
        if scale is not None and scale > 0:
            return round(min(max(scale, 0.85), 1.50), 2)
    except Exception:
        pass
    return 1.0


def describe_control(widget: Any, label: str, hint: str = "") -> None:
    """为控件附加无障碍说明（供 TalkBack 与无障碍测试读取）。"""
    if widget is None:
        return
    try:
        widget.a11y_label = (label or "").strip()
        widget.a11y_hint = (hint or "").strip()
    except Exception:
        pass


def announce_for_accessibility(text: str) -> bool:
    """向 Android TalkBack 发送无障碍播报；非 Android 环境安静返回 False。"""
    clean = (text or "").strip()
    if not clean:
        return False
    try:
        from jnius import autoclass  # type: ignore

        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return False
        window = activity.getWindow()
        decor = window.getDecorView() if window is not None else None
        if decor is None:
            return False
        decor.announceForAccessibility(clean)
        return True
    except Exception:
        return False


class LocalVoiceSpeaker:
    """离线本地语音朗读器（仅朗读静态字段说明文案，必须使用离线引擎，绝不联网、绝不上传案件数据）。"""

    OFFLINE_UNAVAILABLE_MSG = (
        "本机暂未检测到可离线运行的中文语音引擎，已为您完整显示文字说明（全程不联网、不上传案件信息）。"
    )

    def __init__(self, *, enabled: bool = False, backend: Any = None) -> None:
        self.enabled: bool = bool(enabled)
        self._backend = backend
        self._android_tts: Any = None
        self._android_inited: bool = False
        self.offline_verified: bool = False
        self.unavailable_reason: str = ""
        self.last_spoken: str = ""

    def _select_offline_android_voice(self, tts: Any) -> bool:
        """确认并优先绑定 Android 离线本地语音（拒绝仅联网语音，绝不使用网络合成）。"""
        try:
            # 优先从 getVoices() 查找无需网络的本地中文语音
            voices = tts.getVoices() if hasattr(tts, "getVoices") else None
            if voices is not None:
                zh_offline = None
                any_offline = None
                voice_iter = voices.toArray() if hasattr(voices, "toArray") else voices
                for v in voice_iter:
                    try:
                        if bool(v.isNetworkConnectionRequired()):
                            continue
                    except Exception:
                        continue
                    any_offline = any_offline or v
                    try:
                        lang = str(v.getLocale().getLanguage() or "").lower()
                    except Exception:
                        lang = ""
                    if lang.startswith("zh"):
                        zh_offline = v
                        break
                chosen = zh_offline or any_offline
                if chosen is not None:
                    try:
                        tts.setVoice(chosen)
                    except Exception:
                        pass
                    return True
                return False
            # 低版本回退：检查当前默认语音是否要求联网
            cur = tts.getVoice() if hasattr(tts, "getVoice") else None
            if cur is not None and hasattr(cur, "isNetworkConnectionRequired"):
                return not bool(cur.isNetworkConnectionRequired())
            return True
        except Exception:
            return False

    def _ensure_android_tts(self) -> Any:
        if self._android_inited:
            return self._android_tts
        self._android_inited = True
        try:
            from jnius import autoclass  # type: ignore

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is None:
                self.unavailable_reason = self.OFFLINE_UNAVAILABLE_MSG
                return None
            tts_cls = autoclass("android.speech.tts.TextToSpeech")
            locale_cls = autoclass("java.util.Locale")
            tts = tts_cls(activity, None)
            try:
                tts.setLanguage(locale_cls.CHINA)
            except Exception:
                pass
            if not self._select_offline_android_voice(tts):
                try:
                    tts.shutdown()
                except Exception:
                    pass
                self.offline_verified = False
                self.unavailable_reason = self.OFFLINE_UNAVAILABLE_MSG
                self._android_tts = None
                return None
            self.offline_verified = True
            self.unavailable_reason = ""
            self._android_tts = tts
        except Exception:
            self.offline_verified = False
            self.unavailable_reason = self.OFFLINE_UNAVAILABLE_MSG
            self._android_tts = None
        return self._android_tts

    def is_available(self) -> bool:
        if self._backend is not None:
            checker = getattr(self._backend, "is_offline_capable", None)
            if callable(checker) and not checker():
                self.offline_verified = False
                self.unavailable_reason = self.OFFLINE_UNAVAILABLE_MSG
                return False
            self.offline_verified = True
            self.unavailable_reason = ""
            return True
        return self._ensure_android_tts() is not None

    def speak(self, text: str, *, force: bool = False) -> bool:
        """朗读静态字段说明。enabled=False 且非 force 时不朗读；拒绝联网语音引擎。"""
        clean = (text or "").strip()
        if not clean:
            return False
        if not self.enabled and not force:
            return False
        if not self.is_available():
            return False
        self.last_spoken = clean
        if self._backend is not None:
            try:
                self._backend.speak(clean)
                return True
            except Exception:
                self.unavailable_reason = self.OFFLINE_UNAVAILABLE_MSG
                return False
        tts = self._ensure_android_tts()
        if tts is None:
            return False
        try:
            # QUEUE_FLUSH = 0，显式传递空参数不启用网络合成，仅使用已核验的本机离线 TTS
            tts.speak(clean, 0, None, "execfund_field_help")
            return True
        except Exception:
            try:
                tts.speak(clean, 0, None)
                return True
            except Exception:
                self.unavailable_reason = self.OFFLINE_UNAVAILABLE_MSG
                return False

    def speak_field_help(self, field_key: str, *, force: bool = False) -> bool:
        """安全入口：仅朗读预置的静态字段解释，绝不接收或传输任何案件业务数据。"""
        if field_key not in FIELD_HELP:
            return False
        return self.speak(field_help_voice_text(field_key), force=force)

    def stop(self) -> None:
        if self._backend is not None:
            try:
                if hasattr(self._backend, "stop"):
                    self._backend.stop()
            except Exception:
                pass
            return
        if self._android_tts is not None:
            try:
                self._android_tts.stop()
            except Exception:
                pass


# ---------------------------------------------------------------- 金额/数字/日期输入过滤与就地校验


def filter_money_insert(
    substring: str,
    current_text: str = "",
    *,
    allow_negative: bool = False,
    max_decimals: int = 2,
    cursor_index: int | None = None,
    selection_from: int | None = None,
    selection_to: int | None = None,
) -> str:
    """过滤金额/数字框输入与粘贴：支持全角转换、全选覆盖粘贴、光标中间插入与小数位限制。"""
    if not substring:
        return ""
    raw = substring.translate(_FULLWIDTH_TRANS)
    existing = (current_text or "").translate(_FULLWIDTH_TRANS)

    # 先按当前选中区间与光标位置拆出保留的前缀与后缀，避免全选粘贴或小数点前补数字被误拦截
    if selection_from is not None and selection_to is not None and selection_from != selection_to:
        lo, hi = sorted((max(0, int(selection_from)), max(0, int(selection_to))))
        prefix = existing[:lo]
        suffix = existing[hi:]
    elif cursor_index is not None:
        pos = min(max(0, int(cursor_index)), len(existing))
        prefix = existing[:pos]
        suffix = existing[pos:]
    else:
        prefix = existing
        suffix = ""

    base = prefix + suffix
    has_dot = "." in base
    has_minus = "-" in base
    # 判断插入点是否在现有小数点之后
    dot_in_prefix = "." in prefix
    dec_after_dot = len(base.split(".", 1)[1]) if has_dot else 0

    out: list[str] = []
    for ch in raw:
        if ch.isdigit():
            if dot_in_prefix and max_decimals >= 0 and dec_after_dot >= max_decimals:
                continue
            out.append(ch)
            if dot_in_prefix:
                dec_after_dot += 1
        elif ch == "." and max_decimals > 0 and not has_dot:
            # 只有插入小数点后后缀数字位数不超过上限才允许
            if len(suffix) > max_decimals:
                continue
            out.append(".")
            has_dot = True
            dot_in_prefix = True
            dec_after_dot = len(suffix)
        elif ch == "-" and allow_negative and not has_minus and not prefix and not out:
            out.append("-")
            has_minus = True
    return "".join(out)


def filter_int_insert(substring: str) -> str:
    """过滤整数输入：仅保留 ASCII 数字，自动转换全角数字。"""
    if not substring:
        return ""
    return "".join(ch for ch in substring.translate(_FULLWIDTH_TRANS) if ch.isdigit())


def validate_money_field(
    text: str,
    label: str,
    *,
    allow_empty: bool = True,
    allow_zero: bool = True,
    max_value: Decimal | None = None,
    max_label: str = "",
) -> tuple[bool, str]:
    """校验金额字段，失败时返回「原因 + 修改方法」的就地错误提示。"""
    raw = (text or "").strip().translate(_FULLWIDTH_TRANS).replace(",", "").replace("，", "")
    if not raw:
        if allow_empty:
            return True, ""
        return False, f"原因：{label}尚未填写。修改方法：请输入大于 0 的数字金额（例如 50000 或 50000.50）。"
    try:
        val = Decimal(raw)
    except InvalidOperation:
        return False, f"原因：{label}「{raw}」不是有效数字。修改方法：只保留数字和小数点，不要写「元」或汉字。"
    if not val.is_finite():
        return False, f"原因：{label}数值无效。修改方法：请输入正常数字金额。"
    if val < Decimal("0"):
        return False, f"原因：{label}不能填写负数。修改方法：请去掉负号，无此项费用填 0。"
    if not allow_zero and val == Decimal("0"):
        return False, f"原因：{label}必须大于 0。修改方法：请输入实际到位金额；若仅有房产/车辆处置款，请转入「完整计算」。"
    if max_value is not None and val > max_value:
        cap_name = max_label or "可分配总额"
        return (
            False,
            f"原因：{label}（{val} 元）超过了{cap_name}（{max_value} 元）。修改方法：请核对扣除金额或先补录到账款。",
        )
    return True, ""


_DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")


def validate_date_field(text: str, label: str, *, required: bool = False) -> tuple[bool, str]:
    """校验日期字段，失败时返回「原因 + 修改方法」（优先引导使用日历弹窗）。"""
    raw = (text or "").strip().translate(_FULLWIDTH_TRANS)
    if not raw:
        if required:
            return False, f"原因：{label}不能为空。修改方法：点右侧「选日期」从日历直接点选。"
        return True, ""
    if not _DATE_RE.match(raw):
        return (
            False,
            f"原因：{label}格式不正确（应为 年-月-日）。修改方法：点右侧「选日期」按钮选择，或输入如 2026-01-31。",
        )
    parts = [int(p) for p in raw.split("-")]
    try:
        date(parts[0], parts[1], parts[2])
    except ValueError:
        return (
            False,
            f"原因：{label}「{raw}」不是日历上存在的日期。修改方法：点右侧「选日期」重新挑选正确日期。",
        )
    return True, ""


def validate_int_field(text: str, label: str, *, min_value: int = 0) -> tuple[bool, str]:
    """校验整数字段（如履行天数、顺位）。"""
    raw = (text or "").strip().translate(_FULLWIDTH_TRANS)
    if not raw:
        return True, ""
    if not raw.isdigit():
        return False, f"原因：{label}只能填整数。修改方法：只填数字，例如 10（不要填「天」或小数）。"
    if int(raw) < min_value:
        return False, f"原因：{label}不能小于 {min_value}。修改方法：请改为 {min_value} 或更大的整数。"
    return True, ""


# ---------------------------------------------------------------- 专业字段通俗说明与填写示例

FIELD_HELP: dict[str, dict[str, str]] = {
    "quick_amount": {
        "title": "本次执行到位金额",
        "plain": "填写法院本次实际到账、可以拿来分给债权人的执行款总额（单位：元）。",
        "example": "例如：到账 6 万元就填 60000；带角分填 60000.50。",
        "caution": "不要填「万」字或「元」字；如果是卖房子、卖车子得来的处置款，请点「转入完整计算」按标的物录入。",
    },
    "quick_fee": {
        "title": "执行费用",
        "plain": "本次执行实际花掉、需要最先从执行款里扣掉的费用，如评估费、拍卖费、公告费、保管费等。",
        "example": "例如：没有费用就保持 0；花了 500 元就填 500。",
        "caution": "只填实际要先扣除的执行费用，不要把判决书里的诉讼费重复填在这里。",
    },
    "quick_other": {
        "title": "其他扣除费用",
        "plain": "除执行费用外，依法需要优先扣留或扣除的其他费用（如过户税费、预留费用）。",
        "example": "例如：没有就保持 0；需扣 2300 元就填 2300。",
        "caution": "执行费用与其他扣除加起来不能超过到账金额。",
    },
    "quick_cutoff": {
        "title": "核算截止日",
        "plain": "利息算到哪一天为止。通常填执行款到账当天，或者合议庭评议的日期。",
        "example": "例如：2026-03-31。建议直接点右侧「选日期」按钮从日历点选。",
        "caution": "日期填错会导致利息天数多算或少算。",
    },
    "quick_mode": {
        "title": "分配方式（法定清偿顺序）",
        "plain": "决定多笔债权人怎么分这笔钱：是按各自债权比例分，还是按查封/扣押/冻结先后顺序分。",
        "example": "自然人符合参与分配条件通常按比例；企业法人不移送破产须核实全部条件后再定。",
        "caution": "不能确定是否符合条件时，不要随便猜，请点选「不清楚」并转人工核实。",
    },
    "quick_basis": {
        "title": "按比例分配基数",
        "plain": "按比例分钱时，用什么数当分母。法律默认口径是「未清偿金钱债务（本金+一般利息+费用）」。",
        "example": "一般案件保持默认选项即可，只有当事人另有书面约定时才改选其他口径。",
        "caution": "更改比例基数会改变各债权人分到的金额，复核时会重点提示。",
    },
    "task_name": {
        "title": "核算名称",
        "plain": "给这次执行款分配起一个好认的名字，方便以后在「历史核算」里一眼找到。",
        "example": "例如：张三执行款分配（2026年3月）",
        "caution": "必填项，尽量写清被执行人姓名和大致时间。",
    },
    "task_debtor": {
        "title": "被执行人",
        "plain": "欠钱、被法院强制执行的个人姓名或公司全称。",
        "example": "例如：张三 或 北京××商贸有限公司",
        "caution": "姓名/单位名称要和判决书一致，方便系统帮你找出同一人的已有案件。",
    },
    "fund_amount": {
        "title": "普通到账执行款",
        "plain": "除房产/车辆等标的物拍卖处置款以外，通过扣划银行存款或主动履行到账的普通执行款。",
        "example": "例如：60000；如果本次全是卖房款，这里填 0 即可。",
        "caution": "如果下面录入了「逐笔普通资金来源」，此处会自动清零停用，避免重复算两次。",
    },
    "fund_unknown": {
        "title": "来源不明款项",
        "plain": "账户里暂时查不清是谁交的、或者对应哪项财产的款项，先单独登记，不能拿来分配。",
        "example": "例如：没有就填 0；有 5000 元未查清来源就填 5000。",
        "caution": "系统会自动把来源不明款排除在可分配金额之外，且阻断正式导出直到核清。",
    },
    "fee_case_no": {
        "title": "扣除费用归属案号",
        "plain": "当这笔扣除费用对应某个具体案件（如该案的诉讼费）时，填写该案号以便在抵充时精准扣减。",
        "example": "例如：点「选案号」从本次案件列表里直接选，不需要手敲。",
        "caution": "如果不勾选「冲抵诉讼费」，这里可以留空。",
    },
    "priority_first": {
        "title": "优先债权先行受偿",
        "plain": "存在抵押权、工程款优先权等法定优先债权时，依法应先清偿优先债权，再分给普通债权。",
        "example": "默认保持开启；标的物模式下依法锁定开启，不可关闭。",
        "caution": "若案件里有优先债权却手动关闭，复核时会被系统拦截。",
    },
    "case_no": {
        "title": "执行案号",
        "plain": "法院执行立案后的正式案号，会直接打印在分配方案和明细表里。",
        "example": "例如：（2025）京0105执1234号",
        "caution": "照立案通知书或裁定书完整抄录，括号和年份不要漏。",
    },
    "debtor_type": {
        "title": "主体类型",
        "plain": "被执行人是个人（自然人）、个体户/合伙（其他组织），还是公司（企业法人）。",
        "example": "张三选「自然人」；××有限公司选「企业法人」。",
        "caution": "主体类型直接关系到能否适用「参与分配」规则，切勿选错。",
    },
    "effective_date": {
        "title": "生效日与履行天数",
        "plain": "判决书/调解书生效的日期，以及判决给的履行期限天数。",
        "example": "判决写「生效之日起十日内履行」：生效日选 2024-05-01，履行天数填 10。",
        "caution": "填了生效日和履行天数后，系统会自动推算履行届满日；若判决写死了具体日期，直接填届满日即可。",
    },
    "measure_date": {
        "title": "执行措施日期",
        "plain": "本案最早采取查封、扣押、冻结财产措施的日期。",
        "example": "例如：2024-06-01（点「选日期」从日历挑选）。",
        "caution": "按执行措施先后顺序受偿时，这个日期决定谁排在前面，务必核对查封裁定。",
    },
    "principal": {
        "title": "判决本金",
        "plain": "判决书或调解书确定的欠款本金金额，不包含诉讼费和利息。",
        "example": "例如：欠款 10 万元填 100000。",
        "caution": "本金、诉讼费、固定利息要分开填，不要加在一起写进本金里。",
    },
    "court_costs": {
        "title": "诉讼费等费用",
        "plain": "判决书判令由被执行人承担的案件受理费、保全费、公告费等。",
        "example": "例如：2300；没有就填 0。",
        "caution": "一般不计入一般债务利息基数，单独列明即可。",
    },
    "fixed_interest": {
        "title": "固定利息",
        "plain": "判决书里已经直接算出具体数字的利息（不是按利率继续往后算的那部分）。",
        "example": "例如：判决写「支付截至某日利息 3500 元」，就填 3500；没有填 0。",
        "caution": "已经算进固定利息的时间段，不要在下面利率分段里重复起算。",
    },
    "interest_start": {
        "title": "计息起算日与止算日",
        "plain": "一般债务利息从哪天开始算、算到哪天停。止算日不填表示一直算到本次核算截止日。",
        "example": "例如：起算日选 2024-05-12，止算日一般留空。",
        "caution": "止算日不能早于起算日，建议都点「选日期」从日历挑选。",
    },
    "rate_segments": {
        "title": "利率分段",
        "plain": "设置判决确定的利率。如果不同时间段利率不一样，就添加多段，每段写清起算日和利率。",
        "example": "例如：2024-05-12 起填年利率 6（表示 6%）；或填 LPR 倍数 1.5。",
        "caution": "年利率和 LPR 倍数同一段只填一个；不添加任何利率段表示不计一般利息。",
    },
    "payments": {
        "title": "已发生的清偿记录",
        "plain": "以前已经还过或扣划过的钱，一行写一笔，格式为「日期,金额,方式」。",
        "example": "例如：2024-08-01,20000,扣划",
        "caution": "方式可写「主动履行」「扣划」或「拍卖变卖」；没有还过钱就留空。",
    },
    "priority_type": {
        "title": "优先权类型与限额",
        "plain": "只有享有抵押权、质押权、工程款优先权、商品房消费者优先权等法定权利时才选择。",
        "example": "普通欠款保持「无优先权（普通债权）」；有房产抵押选「抵押权」并关联对应房产标的物。",
        "caution": "选了优先权后，必须关联标的物并在保存后点「确认优先权已核对」，否则不能正式导出。",
    },
    "lending_type": {
        "title": "借贷利率上限与违约金",
        "plain": "民间借贷（如 4 倍 LPR 上限）或金融借贷（如年化 24% 上限）需要按司法解释封顶时填写。",
        "example": "普通案件保持「不适用/普通案件」；需要封顶时再选择对应类型或填年利率上限如 24。",
        "caution": "不确定的案件不要随意填上限，请对照生效判决主文核实。",
    },
    "double_exclusions": {
        "title": "加倍利息排除区间",
        "plain": "因法院中止执行、双方书面约定暂缓等原因，依法不计算迟延履行加倍利息的时间段。",
        "example": "每行一段，格式：2024-09-01,2024-10-01,双方和解暂缓",
        "caution": "没有需要扣除的时间段就留空。",
    },
}


def format_field_help(field_key: str) -> tuple[str, str]:
    """返回 (标题, 通俗说明正文)，用于说明弹窗展示。"""
    item = FIELD_HELP.get(field_key)
    if not item:
        return "字段填写说明", "请对照生效法律文书或执行案卷如实填写，不确定时先保存草稿并人工核实。"
    body = (
        f"【怎么理解】\n{item['plain']}\n\n"
        f"【填写示例】\n{item['example']}\n\n"
        f"【易错提醒】\n{item['caution']}"
    )
    return f"填写说明：{item['title']}", body


def field_help_voice_text(field_key: str) -> str:
    """生成适合离线本地 TTS 朗读的纯说明文案（不含任何案件数据）。"""
    item = FIELD_HELP.get(field_key)
    if not item:
        return "请对照判决书或执行案卷如实填写，不确定的内容请人工核实。"
    return f"{item['title']}。{item['plain']}{item['example']}注意：{item['caution']}"
