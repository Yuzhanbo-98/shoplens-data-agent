"""只读 SQL 守卫。数据库连接本身也以 read_only 打开，这里是第一道、能给模型清楚报错的那道。"""
from __future__ import annotations

import re

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|create|drop|alter|truncate|copy|attach|detach|pragma|install|load|"
    r"export|import|call|set|reset|checkpoint|vacuum|grant|revoke)\b", re.I)
_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
_STRING = re.compile(r"'(?:[^']|'')*'")


class UnsafeSQL(ValueError):
    pass


def check(sql: str) -> str:
    """通过则返回去掉结尾分号的 SQL；不通过抛 UnsafeSQL（报错原文会交还给模型）。"""
    if not sql or not sql.strip():
        raise UnsafeSQL("SQL 为空。")
    body = _COMMENT.sub(" ", sql).strip().rstrip(";").strip()
    bare = _STRING.sub("''", body)            # 字符串里的关键字不算
    if ";" in bare:
        raise UnsafeSQL("一次只能执行一条语句。")
    if not re.match(r"^\s*(select|with|from)\b", bare, re.I):
        raise UnsafeSQL("只允许 SELECT / WITH 查询。")
    m = _FORBIDDEN.search(bare)
    if m:
        raise UnsafeSQL(f"只读模式，不允许 {m.group(1).upper()}。")
    if re.search(r"\b(read_csv|read_parquet|read_json|read_text|read_blob|glob)\s*\(", bare, re.I):
        raise UnsafeSQL("不允许读取文件，只能查询数据库里的表。")
    return body
