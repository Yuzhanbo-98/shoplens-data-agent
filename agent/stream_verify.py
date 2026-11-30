"""流式实时校验：结论里的引用，数字对了还不够，描述的语义也得对上。

背景：留出集 X07——数字 56.81% 本身是对的，但结论把墨西哥那一行的数说成
了总数（还带着自我纠正的碎碎念 "wait, that's Mexico…"）。原来的 claims.verify()
只查引用存在不存在、数字有没有来源，查不出“数对、意思错”。

这一层只做规则式语义检查（不调模型，便宜、确定、可测试），查四类问题：
- wrong_dimension：引用指向西班牙那一行，句子里写的却是墨西哥（或问题问的是西班牙，
  引用却指向墨西哥那一行）。
- wrong_metric：句子里说的指标和引用那一列不是同一个（比如说“退款率”，引用的却是净销售额那一列）。
- described_as_total：句子把某一行（比如某个国家）说成“总/合计”，引用的却不是汇总行。
- self_correction：结论里出现 "wait"、"让我重新" 这类自我纠正——模型自己都含糊，
  数字大概率不可信，先拦下来让它重写。

保守原则：证据不足不拦。句子里同时出现引用那一列自己的关键词就不判 wrong_metric；
只在句子明确写了另一行/另一指标/“总”时才判。宁可漏拦，不要误拦——误拦会把
开发集 100% 的回归分数打掉。
"""
from __future__ import annotations

import re

from agent.claims import REF
from agent.db import QueryResult

# 列名片段 -> 句子里表示这个指标的关键词（中英文）。按列名子串匹配。
_COLUMN_KEYWORDS: list[tuple[str, list[str]]] = [
    ("share", ["占比", "份额", "比例", "share"]),
    ("net_sales", ["净销售额", "净销售", "net sales"]),
    ("gmv", ["GMV", "总销售额", "gross merchandise"]),
    ("refund", ["退款率", "退款", "refund"]),
    ("repeat", ["复购率", "复购", "repeat"]),
    ("aov", ["客单价", "平均订单额", "AOV"]),
    ("orders", ["订单数", "订单量", "单数"]),
    ("customers", ["客户数", "客户量", "客户"]),
    ("growth", ["增长", "growth"]),
    ("margin", ["毛利", "margin"]),
]

SELF_CORRECTION = ["wait", "等一下", "让我重新", "我说错了", "更正一下", "sorry"]
TOTAL_WORDS = ("总", "合计", "共计", "整体", "全部")
# 含“总 / 整体”但不是在说“总数”的话术，判 described_as_total 之前先去掉，
# 否则“总的来说，西班牙净销售额为 …”这种正确的句子会被退回重写。
_NOT_TOTAL = re.compile(r"总的来说|总的来看|总结|总之|总而言之|总体来看|总体而言|总体上|整体来看|整体而言|整体上看")
_SENTENCE_SPLIT = re.compile(r"[。！？!?\n]+")

# 维度值的中英文别名：数据库里的国家是英文（Spain），问题和结论里常写中文（西班牙）。
# 维度比对时按别名算“提到”，否则中英文混用会误判。
_ALIASES = {
    "Spain": ["西班牙"], "Mexico": ["墨西哥"], "France": ["法国"], "Germany": ["德国"],
    "Italy": ["意大利"], "UK": ["英国"], "United Kingdom": ["英国"],
    "US": ["美国"], "USA": ["美国"], "United States": ["美国"],
    "Portugal": ["葡萄牙"], "Netherlands": ["荷兰"], "Brazil": ["巴西"],
    "Argentina": ["阿根廷"], "Chile": ["智利"], "Colombia": ["哥伦比亚"],
}


def _mentions(value: str, text: str) -> bool:
    return value in text or any(a in text for a in _ALIASES.get(value, []))


def _keywords_for(col: str) -> list[str]:
    for frag, words in _COLUMN_KEYWORDS:
        if frag in col:
            return words
    return [col]


def _row_dict(result: QueryResult, row_idx: int) -> dict:
    return dict(zip(result.columns, result.rows[row_idx]))


def _sentence_of(text: str, pos: int) -> str:
    start = 0
    for m in _SENTENCE_SPLIT.finditer(text):
        if m.start() >= pos:
            return text[start:m.start()]
        start = m.end()
    return text[start:]


def check_text(text: str, results: dict[str, QueryResult], question: str = "") -> list[dict]:
    """对整段结论文本做语义检查，返回问题列表（每项都是 JSON 可序列化的 dict）。"""
    issues: list[dict] = []
    if any(m in text for m in SELF_CORRECTION):
        issues.append({"kind": "self_correction", "ref": "",
                       "detail": "结论里出现自我纠正（wait / 让我重新等），数字可能不可信，请重写。"})
    for m in REF.finditer(text):
        qid, row_idx, col = m.group(1), int(m.group(2)), m.group(3)
        result = results.get(qid)
        if result is None or col not in result.columns or row_idx >= len(result.rows):
            continue  # 引用不存在是 claims.verify() 的事，这里不重复报
        ref = m.group(0)
        row = _row_dict(result, row_idx)
        sentence = _sentence_of(text, m.start())
        dims = {c: v for c, v in row.items() if isinstance(v, str) and len(v) >= 2}

        # 1. 维度对不上：句子写了另一行的维度值，却没写引用这一行的
        for c, v in dims.items():
            others = {r[i] for r in result.rows if r is not result.rows[row_idx]
                      for i, cc in enumerate(result.columns) if cc == c and isinstance(r[i], str)}
            if any(_mentions(o, sentence) and not _mentions(v, sentence) for o in others):
                issues.append({"kind": "wrong_dimension", "ref": ref,
                               "detail": f"引用指向 {c}={v} 这一行，句子里写的却是另一行的值，请核对行再引用。"})
                break
        else:
            # 问题问的是某一行，引用却指向另一行（句子里没点名时也拦）
            for c, v in dims.items():
                others = {r[i] for r in result.rows if r is not result.rows[row_idx]
                          for i, cc in enumerate(result.columns) if cc == c and isinstance(r[i], str)}
                named = [o for o in others if _mentions(o, question)]
                if named and not _mentions(v, question):
                    issues.append({"kind": "wrong_dimension", "ref": ref,
                                   "detail": f"问题问的是 {c}={named[0]}，"
                                             f"引用却指向 {c}={v} 这一行。"})
                    break

        # 2. 指标对不上：句子说了别的指标，没说引用这一列的指标
        own = _keywords_for(col)
        if not any(w in sentence for w in own):
            for frag, words in _COLUMN_KEYWORDS:
                if frag in col:
                    continue
                if any(w in sentence for w in words):
                    issues.append({"kind": "wrong_metric", "ref": ref,
                                   "detail": f"句子说的是 {words[0]}，引用的却是 {col} 这一列，请核对列名。"})
                    break

        # 3. 把某一行说成总数：引用是单行数值列，句子却以“总/合计”作主语
        if len(result.rows) > 1 and dims and not any(k in col for k in ("share", "rate", "pct", "ratio")):
            if any(w in _NOT_TOTAL.sub("", sentence) for w in TOTAL_WORDS):
                issues.append({"kind": "described_as_total", "ref": ref,
                               "detail": "句子把某一行说成总数/合计，但引用指向单行数值，请用汇总查询重算或改说法。"})
    return issues


class StreamVerifier:
    """流式校验器：结论文本边流边喂，引用一完整就检查，问题一发现就报。

    用法（见 agent/agent.py 的 ask_stream）：只喂 final_answer 工具参数的文本碎片，
    feed() 返回本轮新发现的问题（去重后），调用方立即以 verify_warning 事件推出去。
    """

    def __init__(self, question: str = ""):
        self.question = question
        self.buffer = ""
        self.issues: list[dict] = []
        self._seen: set[tuple] = set()

    def feed(self, text: str, results: dict[str, QueryResult]) -> list[dict]:
        self.buffer += text
        new: list[dict] = []
        for issue in check_text(self.buffer, results, self.question):
            key = (issue["kind"], issue.get("ref", ""), issue.get("detail", ""))
            if key not in self._seen:
                self._seen.add(key)
                self.issues.append(issue)
                new.append(issue)
        return new
