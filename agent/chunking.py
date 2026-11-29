"""父子分块（parent-child chunking）：子块用来召回，父块交给模型。

为什么要分两层：只用大块检索，关键词会被整块的其它内容稀释，召回不准；
只用小块给模型，模型只看到一句话的片段，丢掉同一段里的例外条款和前提条件。
常见翻车：退货政策的小块只写了“30 天内可退”，真正的例外（“定制商品、礼品行不退”）
在三段之后，小块检索永远拿不到。

约定：父块约 800 字（一段完整的政策 / 说明），子块约 200 字；
子块是父块的切片，召回时按子块打分，返回时按父块去重、给整段父块。
纯函数，不依赖任何数据库：向量存哪（内存 DuckDB / Postgres pgvector）
是检索层的事，分块逻辑与存储解耦。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class ChildChunk:
    id: str            # 例如 doc.store_policies#p2c1
    parent_id: str
    source: str        # 文档 id，例如 doc.store_policies
    text: str


@dataclass
class ParentChunk:
    id: str            # 例如 doc.store_policies#p2
    source: str
    kind: str = "doc"
    text: str = ""
    children: list[ChildChunk] = field(default_factory=list)


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for para in re.split(r"\n\s*\n", text.strip()):
        # 句末标点后不要求有空格：中文正文里“。”后面通常直接接下一句。
        out.extend(p.strip() for p in re.split(r"(?<=[。！？；.!?])\s*", para.strip()) if p.strip())
    return out or ([text.strip()] if text.strip() else [])


def _pack(sentences: list[str], limit: int, overlap: int) -> list[str]:
    """按句贪心装箱：每块尽量接近 limit 但不超过；块之间重叠约 overlap 字。"""
    if not sentences:
        return []
    blocks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for s in sentences:
        if cur and cur_len + len(s) > limit:
            blocks.append("".join(cur))
            # 下一块的开头：从当前块尾部取够 overlap 字的句子（至少一句）。
            carry: list[str] = []
            carry_len = 0
            for prev in reversed(cur):
                if carry_len >= overlap:
                    break
                carry.insert(0, prev)
                carry_len += len(prev)
            cur, cur_len = carry, carry_len
        cur.append(s)
        cur_len += len(s)
    if cur:
        blocks.append("".join(cur))
    # 只有一块且超长（单句本身超 limit）时不硬切：宁可超长，别把句子拦腰切断。
    return blocks


def split_parents(text: str, parent_chars: int = 800, overlap_chars: int = 100) -> list[str]:
    return _pack(_sentences(text), parent_chars, overlap_chars)


def split_children(parent_text: str, child_chars: int = 200, overlap_chars: int = 50) -> list[str]:
    return _pack(_sentences(parent_text), child_chars, overlap_chars)


def chunk_document(source: str, text: str, *, kind: str = "doc",
                   parent_chars: int = 800, child_chars: int = 200,
                   parent_overlap: int = 100, child_overlap: int = 50) -> list[ParentChunk]:
    """把一篇长文档切成父块；每个父块再切子块。空文本返回 []。"""
    parents: list[ParentChunk] = []
    for i, ptext in enumerate(split_parents(text, parent_chars, parent_overlap), 1):
        pid = f"{source}#p{i}"
        children = [ChildChunk(f"{pid}c{j}", pid, source, ctext)
                    for j, ctext in enumerate(split_children(ptext, child_chars, child_overlap), 1)]
        parents.append(ParentChunk(pid, source, kind, ptext, children))
    return parents


def flatten_children(parents: list[ParentChunk]) -> list[ChildChunk]:
    return [c for p in parents for c in p.children]
