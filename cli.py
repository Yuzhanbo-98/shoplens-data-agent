"""命令行版 ShopLens。

  python cli.py                      交互模式（支持多轮追问）
  python cli.py "10 月净销售额是多少？"  单次提问
  python cli.py --trace "..."        同时打印每一步轨迹
"""
from __future__ import annotations

import json
import sys

from agent.agent import build


def show(res, trace: bool) -> None:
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
    args = [a for a in argv if a != "--trace"]
    agent = build()
    if args:
        show(agent.ask(" ".join(args)), trace)
        return
    print("ShopLens：用中文、英文或西班牙语提问，空行退出。")
    while True:
        try:
            q = input("\n> ").strip()
        except EOFError:
            break
        if not q:
            break
        show(agent.ask(q), trace)


if __name__ == "__main__":
    main(sys.argv[1:])
