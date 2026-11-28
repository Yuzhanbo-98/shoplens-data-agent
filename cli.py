"""命令行版 ShopLens。

  python cli.py                      交互模式（支持多轮追问）
  python cli.py "10 月净销售额是多少？"  单次提问
  python cli.py --steps "..."        简要显示每一步（检索了什么、跑了什么 SQL、有什么警告），录演示用
  python cli.py --trace "..."        同时打印每一步完整轨迹（JSON）
"""
from __future__ import annotations

import json
import re
import sys

from agent.agent import build


def _short(text: str, n: int = 160) -> str:
    one = " ".join(text.split())
    return one if len(one) <= n else one[: n - 1] + "…"


def show_steps(res) -> None:
    """把轨迹压成几行人能看懂的步骤。"""
    for s in res.trace.tool_calls():
        try:
            out = json.loads(s.output) if s.output[:1] in "[{" else None
        except json.JSONDecodeError:
            out = None
        if s.name == "retrieve_context":
            ids = list(dict.fromkeys(h["id"] for h in out)) if isinstance(out, list) else []
            print(f"  [检索] {s.arguments.get('query', '')} → {', '.join(ids)}")
        elif s.name == "run_sql":
            print(f"  [SQL]  {_short(s.arguments.get('sql', ''))}")
            if isinstance(out, dict):
                print(f"         → {out.get('query_id')}：{out.get('total_rows')} 行")
                for w in out.get("sanity_warnings", []):
                    print(f"         ⚠ 合理性检查：{_short(w, 200)}")
            else:
                print(f"         ✗ {_short(s.output, 200)}")
        elif s.name in ("list_tables", "describe_table"):
            print(f"  [查表] {s.name} {s.arguments.get('table', '')}")
        elif s.name == "final_answer" and s.output not in ("已交付。", "已停止。"):
            print(f"  [退回] 结论没通过引用校验：{_short(s.output, 200)}")
        elif s.name == "final_answer":
            raw = s.arguments.get("text", "")
            refs = sorted(set(re.findall(r"\{\{\s*cell:([^}|]+)", raw)))
            if refs:
                print(f"  [引用] 结论里的数字来自：{', '.join(r.strip() for r in refs)}")


def show(res, trace: bool, steps: bool = False) -> None:
    if steps:
        show_steps(res)
    p = res.payload
    if res.status == "clarify":
        print(f"\n? {p['text']}")
        for i, o in enumerate(p.get("options", []), 1):
            print(f"  {i}. {o}")
    else:
        print(f"\n{p.get('text', '')}")
        if p.get("metric_ids"):
            print(f"  口径：{', '.join(p['metric_ids'])}")
        for cid in p.get("charts", {}):
            print(f"  图表：{cid}（Vega-Lite 规格见 --trace）")
    if trace:
        print(res.trace.to_json())
        if p.get("charts"):
            print(json.dumps(p["charts"], ensure_ascii=False, indent=1)[:3000])
    u = res.trace.usage
    print(f"  [{res.status} · {len(res.trace.tool_calls())} 次工具调用 · "
          f"{u['input_tokens']}+{u['output_tokens']} tokens]")


def main(argv: list[str]) -> None:
    trace = "--trace" in argv
    steps = "--steps" in argv
    args = [a for a in argv if a not in ("--trace", "--steps")]
    agent = build()
    if args:
        show(agent.ask(" ".join(args)), trace, steps)
        return
    print("ShopLens：用中文、英文或西班牙语提问，空行退出。")
    while True:
        try:
            q = input("\n> ").strip()
        except EOFError:
            break
        if not q:
            break
        show(agent.ask(q), trace, steps)


if __name__ == "__main__":
    main(sys.argv[1:])
