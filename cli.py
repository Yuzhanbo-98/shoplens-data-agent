"""命令行版 ShopLens。

  python cli.py                      交互模式（支持多轮追问）
  python cli.py "10 月净销售额是多少？"  单次提问
  python cli.py --steps "..."        简要显示每一步（检索了什么、跑了什么 SQL、有什么警告），录演示用
  python cli.py --trace "..."        同时打印每一步完整轨迹（JSON）
  python cli.py --stream "..."       流式模式：工具开始/结束边跑边打印，不用等整轮跑完
                                     （异步循环：同批工具并行跑，单个工具 30 秒超时即取消）
  python cli.py --long-docs "..."    开启父子检索：长文档（店铺政策）按子块召回、父块返回
  python cli.py --skills --memory    开启 Skills（load_skill 按需读全文）+ 长期记忆（轮次后记事实和摘要）
"""
from __future__ import annotations

import asyncio
import json
import re
import sys

from agent.agent import Flags, build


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
    stream = "--stream" in argv
    long_docs = "--long-docs" in argv
    use_skills = "--skills" in argv
    use_memory = "--memory" in argv
    args = [a for a in argv if a not in ("--trace", "--steps", "--stream", "--long-docs",
                                        "--skills", "--memory")]
    agent = build(flags=Flags(long_docs=long_docs, skills=use_skills, memory=use_memory))
    if args:
        q = " ".join(args)
        if stream:
            asyncio.run(show_stream(agent, q, trace))
        else:
            show(agent.ask(q), trace, steps)
        return
    print("ShopLens：用中文、英文或西班牙语提问，空行退出。")
    while True:
        try:
            q = input("\n> ").strip()
        except EOFError:
            break
        if not q:
            break
        if stream:
            asyncio.run(show_stream(agent, q, trace))
        else:
            show(agent.ask(q), trace, steps)


async def show_stream(agent, question: str, trace: bool = False) -> None:
    """流式模式：工具事件一到就打印，最后再打印结论和用量。"""
    res = None
    async for event in agent.ask_stream(question):
        if event["type"] == "tool_start":
            print(f"  ▶ {event['name']} …", flush=True)
        elif event["type"] == "tool_end":
            print(f"  ✓ {event['name']}（{event['ms']}ms）", flush=True)
        elif event["type"] == "llm_text":
            print(event["text"], end="", flush=True)
        elif event["type"] == "verify_warning":
            issue = event["issue"]
            print(f"\n  ⚠ 实时校验提醒（{issue['kind']}）：{issue['detail']}", flush=True)
        elif event["type"] == "done":
            res = event["result"]
    if res is not None:
        show(res, trace, steps=False)  # 步骤已在流式事件里打印过，这里只打结论和用量


if __name__ == "__main__":
    main(sys.argv[1:])
