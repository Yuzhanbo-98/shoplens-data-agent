"""离线检索评测：不调用大模型，直接用题目原文当检索词，算 recall@3。

和 run_evals 里的 recall@3 不同：那边用的是 Agent 自己写的第一次检索词，会受模型措辞影响；
这里只看检索器本身，几秒钟跑完，适合调检索时反复用。

    python -m evals.retrieval_eval [--mode bm25|hybrid] [-v]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from agent.retrieval import Retriever, top_sources

ROOT = Path(__file__).resolve().parents[1]


def evaluate(retriever: Retriever, mode: str = "bm25", verbose: bool = False) -> dict:
    cases = [c for c in yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text(encoding="utf-8"))
             if c.get("sources")]
    total, misses = 0.0, []
    for c in cases:
        q = (c.get("turns") or [c["question"]])[-1]   # 和 run_evals 一致：看最后一轮
        got = top_sources(retriever.search(q, k=5, mode=mode), 3)
        r = len(set(c["sources"]) & set(got)) / len(c["sources"])
        total += r
        if r < 1:
            misses.append((c["id"], round(r, 2), c["sources"], got))
    out = {"cases": len(cases), "recall@3_pct": round(100 * total / len(cases), 1), "misses": misses}
    if verbose:
        for m in misses:
            print(*m)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="bm25")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    res = evaluate(Retriever(), a.mode, a.v)
    print({k: v for k, v in res.items() if k != "misses"})
