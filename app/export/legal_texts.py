"""分配方案文书引用的法律条文原文。

收录范围仅限分配方案正文需要完整引用的条文。508～510 条原文取自
承办人提供的《执行财产分配方案》参考文稿，逐字誊录，未作改写；
`verified` 标记为 False 的条目表示尚未完成原文核对，导出时只显示条号，
不显示正文，避免文书中出现未经核实的法条内容。

维护要求：
- 修改任何条文正文都必须同步修改 VERSION；
- 新增条文须经承办人核对原文后方可将 verified 置为 True。
"""

from __future__ import annotations

from typing import Any

VERSION = "2026.01"

_SOURCE_EXPLAIN = "《最高人民法院关于适用〈中华人民共和国民事诉讼法〉的解释》"
_SOURCE_EXEC = "《最高人民法院关于适用〈中华人民共和国民事诉讼法〉执行程序若干问题的解释》"
_SOURCE_WORK = "《最高人民法院关于人民法院执行工作若干问题的规定（试行）》"

ARTICLES: list[dict[str, Any]] = [
    {
        "source": _SOURCE_EXPLAIN,
        "article": "第五百零八条",
        "text": (
            "参与分配执行中，执行所得价款扣除执行费用，并清偿应当优先受偿的债权后，"
            "对于普通债权，原则上按照其占全部申请参与分配债权数额的比例受偿。"
            "清偿后的剩余债务，被执行人应当继续清偿。债权人发现被执行人有其他财产的，"
            "可以随时请求人民法院执行。"
        ),
        "verified": True,
    },
    {
        "source": _SOURCE_EXPLAIN,
        "article": "第五百零九条",
        "text": (
            "多个债权人对执行财产申请参与分配的，执行法院应当制作财产分配方案，"
            "并送达各债权人和被执行人。债权人或者被执行人对分配方案有异议的，"
            "应当自收到分配方案之日起十五日内向执行法院提出书面异议。"
        ),
        "verified": True,
    },
    {
        "source": _SOURCE_EXPLAIN,
        "article": "第五百一十条",
        "text": (
            "债权人或者被执行人对分配方案提出书面异议的，执行法院应当通知未提出异议的"
            "债权人、被执行人。\n"
            "未提出异议的债权人、被执行人收到通知之日起十五日内未提出反对意见的，"
            "执行法院依异议人的意见对分配方案审查修正后进行分配；提出反对意见的，"
            "应当通知异议人。异议人可以自收到通知之日起十五日内，以提出反对意见的"
            "债权人、被执行人为被告，向执行法院提起诉讼；异议人逾期未提起诉讼的，"
            "执行法院依原分配方案进行分配。\n"
            "诉讼期间进行分配的，执行法院应当将与争议债权数额相应的款项予以提存。"
        ),
        "verified": True,
    },
    {
        "source": _SOURCE_EXEC,
        "article": "第十七条",
        "text": "",
        "verified": False,
    },
]

SEQUENTIAL_ARTICLES: list[dict[str, Any]] = [
    {
        "source": _SOURCE_WORK,
        "article": "第五十五条",
        "text": (
            "多份生效法律文书确定金钱给付内容的多个债权人分别对同一被执行人申请执行，"
            "各债权人对执行标的物均无担保物权的，按照执行法院采取执行措施的先后顺序受偿。"
        ),
        "verified": True,
    },
    {
        "source": _SOURCE_EXPLAIN,
        "article": "第五百一十四条",
        "text": (
            "当事人不同意移送破产或者被执行人住所地人民法院不受理破产案件的，"
            "执行法院就执行变价所得财产，在扣除执行费用及清偿优先受偿的债权后，"
            "对于普通债权，按照财产保全和执行中查封、扣押、冻结财产的先后顺序清偿。"
        ),
        "verified": True,
    },
    {
        "source": _SOURCE_EXPLAIN,
        "article": "第五百零九条",
        "text": (
            "多个债权人对执行财产申请参与分配的，执行法院应当制作财产分配方案，"
            "并送达各债权人和被执行人。债权人或者被执行人对分配方案有异议的，"
            "应当自收到分配方案之日起十五日内向执行法院提出书面异议。"
        ),
        "verified": True,
    },
    {
        "source": _SOURCE_EXPLAIN,
        "article": "第五百一十条",
        "text": (
            "债权人或者被执行人对分配方案提出书面异议的，执行法院应当通知未提出异议的"
            "债权人、被执行人。\n"
            "未提出异议的债权人、被执行人收到通知之日起十五日内未提出反对意见的，"
            "执行法院依异议人的意见对分配方案审查修正后进行分配；提出反对意见的，"
            "应当通知异议人。异议人可以自收到通知之日起十五日内，以提出反对意见的"
            "债权人、被执行人为被告，向执行法院提起诉讼；异议人逾期未提起诉讼的，"
            "执行法院依原分配方案进行分配。\n"
            "诉讼期间进行分配的，执行法院应当将与争议债权数额相应的款项予以提存。"
        ),
        "verified": True,
    },
]

# 参与分配的启动条件与异议期限，供文书正文引用
OBJECTION_DAYS = 15


def articles_for_mode(mode: str = "proportional") -> list[dict[str, Any]]:
    """根据分配方式选择适用的法条清单。"""
    if mode == "sequential":
        return SEQUENTIAL_ARTICLES
    return ARTICLES


def citations(only_verified: bool = False, mode: str = "proportional") -> list[tuple[str, str]]:
    """返回 (来源, 条号) 列表，用于"法律依据"一节的条号罗列。"""
    return [
        (a["source"], a["article"])
        for a in articles_for_mode(mode)
        if not only_verified or a["verified"]
    ]


def format_article(item: dict[str, Any]) -> str:
    """把一条法律依据格式化为文书段落；原文未内置时只输出条号。"""
    head = f"{item['source']}{item['article']}"
    if item.get("text"):
        return f"{head}：{item['text']}"
    return head


def unverified(mode: str = "proportional") -> list[str]:
    """尚未核对原文的条文，导出时列入附注提醒承办人核对。"""
    return [f"{a['source']}{a['article']}" for a in articles_for_mode(mode) if not a["verified"]]


def citation_chain(mode: str = "proportional") -> str:
    """按法律文件归并条文，生成"依照《X》第A条、第B条……规定"的表述。"""
    grouped: dict[str, list[str]] = {}
    for item in articles_for_mode(mode):
        grouped.setdefault(item["source"], []).append(item["article"])
    parts = [f"{source}{'、'.join(articles)}" for source, articles in grouped.items()]
    return "、".join(parts) + "规定"
