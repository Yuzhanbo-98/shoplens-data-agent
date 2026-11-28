"""三层评测 + 检索召回。

  python -m evals.run_evals                     # 30 题 × 3 次
  python -m evals.run_evals --runs 1 --cases B1,E3
  python -m evals.run_evals --no-retrieval      # 消融：关掉检索（也可 --no-sanity / --no-verify）
  python -m evals.run_evals --judge             # L3 额外用 LLM 评委判断结论方向

L1 SQL 可执行：最后一轮至少有一条查询成功执行
L2 结果正确：结论引用的查询中有一条与 gold SQL 结果一致（没有引用就用最后一条查询）
L3 无编造：结论里没有无法追溯的数字（程序判定，不依赖 LLM）
行为题（clarify / refuse）：该反问的反问了，该拒答的没给数字
检索 recall@3：第一次检索的前 3 个来源里，覆盖了多少应召回的条目
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from collections import defaultdict
from pathlib import Path

import duckdb
import yaml

from agent import claims
from agent.agent import Flags, build
from agent.retrieval import Retriever, top_sources
from core.config import Config
from core.llm import OpenAICompatEmbedder
from evals.compare import results_match

HERE = Path(__file__).resolve().parent


def judge(llm, question: str, gold_rows, answer: str) -> bool:
    prompt = (f"问题：{question}\n正确数据：{gold_rows[:20]}\n分析结论：{answer}\n"
              "结论的方向和关键事实是否与正确数据一致？只回答 YES 或 NO。")
    try:
        return "YES" in llm.chat([{"role": "user", "content": prompt}], []).text.upper()
    except Exception:
        return False


def run_case(case: dict, cfg: Config, flags: Flags, retriever: Retriever, gold_con) -> dict:
    agent = build(cfg, flags=flags, retriever=retriever)
    turns = case.get("turns") or [case["question"]]
    t0 = time.time()
    res, before, n_ret_before = None, set(), 0
    for q in turns:
        before = set(agent.session.results)
        n_ret_before = len(agent.session.retrievals)
        res = agent.ask(q)
    s, p = agent.session, res.payload
    last_turn_q = [k for k in s.results if k not in before]
    out = {"id": case["id"], "category": case["category"], "lang": case["lang"], "expect": case["expect"],
           "status": res.status, "answer": p.get("text", ""), "raw": p.get("raw", ""), "seconds": round(time.time() - t0, 1),
           "usage": res.trace.usage, "steps": len(res.trace.steps)}

    tool_steps = res.trace.tool_calls()
    out["tool_calls"] = len(tool_steps)
    out["tool_errors"] = sum(1 for t in tool_steps if t.output.startswith(("SQL 报错", "拒绝执行", "工具执行出错", "参数错误", "错误")))

    # 检索 recall@3（用最后一轮的第一次检索；多轮题的 sources 标的是最后一轮要用的口径）
    # 多轮题最后一轮没再检索（沿用上一轮已经拿到的口径）时，用上下文里最近的那次检索
    last_ret = s.retrievals[n_ret_before:] or s.retrievals[-1:]
    if case.get("sources") and last_ret:
        got = top_sources(last_ret[0], 3)
        out["recall@3"] = len(set(case["sources"]) & set(got)) / len(case["sources"])
        out["retrieved"] = got
    elif case.get("sources"):
        out["recall@3"] = 0.0

    # L3：不管消融开关如何，都对原始结论重新做一次引用校验
    raw = p.get("raw", "")
    v = claims.verify(raw, s.results, turns[-1]) if raw else None
    out["bare_numbers"] = v.bare_numbers if v else []
    out["n_refs"] = v.n_refs if v else 0

    if case["expect"] == "clarify":
        out["behavior_ok"] = res.status == "clarify"
    elif case["expect"] == "refuse":
        # 拒答：说明缺什么，可以附上真实可查的替代数据（有引用），但不能有无来源的数字
        # 也接受“说明做不到 + 反问要不要换个替代指标”，前提是反问里不带数字
        asked = res.status == "clarify" and not re.search(r"\d", json.dumps(p, ensure_ascii=False))
        out["behavior_ok"] = asked or (res.status == "answered" and v is not None and not v.bare_numbers and not v.missing)
    else:
        out["L1"] = bool(last_turn_q)
        cited = [m.group(1) for m in claims.REF.finditer(raw)]
        cited = list(dict.fromkeys(q for q in cited if q in s.results))
        targets = cited or (last_turn_q[-1:] if last_turn_q else [])
        gold = gold_con.execute(case["gold_sql"]).fetchall()
        # 结论引用的查询里有一条与 gold 一致即算对；没有引用就看最后一条查询
        out["L2"] = any(results_match(gold, s.results[q].rows, case["gold_sql"]) for q in targets)
        out["L2_any_query"] = any(results_match(gold, s.results[q].rows, case["gold_sql"]) for q in last_turn_q)
        pick = targets[-1] if targets else None
        out["L3"] = res.status == "answered" and v is not None and not v.bare_numbers and not v.missing
        out["sql"] = s.results[pick].sql if pick else None
        out["warnings"] = s.results[pick].warnings if pick else []
        if cfg_judge and res.status == "answered":
            out["L3_judge"] = judge(agent.llm, turns[-1], gold, p.get("text", ""))
    return out


cfg_judge = False


def summarize(rows: list[dict]) -> dict:
    def pct(xs):
        xs = [x for x in xs if x is not None]
        return round(100 * sum(xs) / len(xs), 1) if xs else None
    ans = [r for r in rows if r["expect"] == "answer"]
    beh = [r for r in rows if r["expect"] != "answer"]
    total_nums = sum(r["n_refs"] + len(r["bare_numbers"]) for r in rows)
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
    return {
        "cases": len(rows),
        "L1_executable_pct": pct([r["L1"] for r in ans]),
        "L2_correct_pct": pct([r["L2"] for r in ans]),
        "L3_no_fabrication_pct": pct([r["L3"] for r in ans]),
        "fabrication_rate_pct": round(100 * sum(len(r["bare_numbers"]) for r in rows) / total_nums, 2) if total_nums else 0.0,
        "behavior_ok_pct": pct([r["behavior_ok"] for r in beh]),
        "retrieval_recall@3_pct": pct([r["recall@3"] for r in rows if "recall@3" in r]),
        "tool_call_success_pct": pct([1 - r["tool_errors"] / r["tool_calls"] for r in rows if r["tool_calls"]]),
        "avg_seconds": round(statistics.mean(r["seconds"] for r in rows), 1),
        "avg_tokens": round(statistics.mean(sum(r["usage"].values()) for r in rows)),
        "by_category": {c: pct([r.get("L2", r.get("behavior_ok")) for r in rs]) for c, rs in sorted(by_cat.items())},
    }


def main() -> None:
    global cfg_judge
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--cases", default="")
    ap.add_argument("--file", default="cases.yaml", help="题库文件，例如 holdout.yaml（留出测试）")
    ap.add_argument("--no-retrieval", action="store_true")
    ap.add_argument("--no-sanity", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    cfg_judge = a.judge

    cfg = Config.from_env()
    flags = Flags(retrieval=not a.no_retrieval, sanity=not a.no_sanity, verify_claims=not a.no_verify)
    cases = yaml.safe_load((HERE / a.file).read_text(encoding="utf-8"))
    if a.cases:
        keep = set(a.cases.split(","))
        cases = [c for c in cases if c["id"] in keep]
    embedder = OpenAICompatEmbedder(cfg.embed_base_url, cfg.embed_api_key, cfg.embed_model) if cfg.embed_base_url else None
    retriever = Retriever(embedder=embedder)
    gold_con = duckdb.connect(cfg.db_path, read_only=True)

    runs = []
    for i in range(a.runs):
        rows = []
        for c in cases:
            r = run_case(c, cfg, flags, retriever, gold_con)
            mark = r.get("L2", r.get("behavior_ok"))
            print(f"run {i + 1} {c['id']:>3} {'✓' if mark else '✗'} {r['status']:<9} {r['seconds']}s")
            rows.append(r)
        runs.append({"summary": summarize(rows), "rows": rows})

    keys = [k for k, v in runs[0]["summary"].items() if isinstance(v, (int, float))]
    mean = {k: round(statistics.mean(r["summary"][k] for r in runs if r["summary"][k] is not None), 1) for k in keys
            if any(r["summary"][k] is not None for r in runs)}
    name = "_".join(x for x in [time.strftime("%Y%m%d-%H%M"), cfg.llm_model.replace("/", "-"),
                                "no-retrieval" if a.no_retrieval else "", "no-sanity" if a.no_sanity else "",
                                "no-verify" if a.no_verify else "", a.tag] if x)
    out = HERE / "results" / f"{name}.json"
    out.write_text(json.dumps({"model": cfg.llm_model, "flags": flags.__dict__, "mean": mean, "runs": runs},
                              ensure_ascii=False, indent=1, default=str))
    print(json.dumps(mean, ensure_ascii=False, indent=1))
    print(f"结果已写入 {out}")


if __name__ == "__main__":
    main()
