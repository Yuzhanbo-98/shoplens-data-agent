"""流式 + 异步循环的测试：并行、超时、事件顺序、SSE 解析。

注意：这里不发真实网络请求。ScriptedLLM 是同步假模型，
arun 会把它包进 asyncio.to_thread 跑——这本身就是要测的回退路径。
"""
import asyncio
import time

from agent.agent import Flags, build
from core import loop
from core.config import Config
from core.llm import parse_sse_chunk
from core.loop import Tool, ToolResult
from tests.fakes import ScriptedLLM

SQL = ("SELECT ROUND(SUM(net_eur), 2) AS net_sales_eur FROM v_lines_net "
       "WHERE order_date_local >= DATE '2026-10-01' AND order_date_local < DATE '2026-11-01'")


def agent_with(script, db_path, **flags):
    cfg = Config(db_path=db_path)
    return build(cfg, llm=ScriptedLLM(script), flags=Flags(**flags))


def test_arun_matches_sync_answer(db_path):
    a = agent_with([
        ("retrieve_context", {"query": "净销售额"}),
        ("run_sql", {"sql": SQL, "purpose": "10 月净销售额"}),
        ("final_answer", {"text": "10 月净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。",
                         "metric_ids": ["net_sales"]}),
    ], db_path)
    res = asyncio.run(a.aask("10 月净销售额是多少？"))
    assert res.status == "answered"
    assert "net_sales" in res.payload.get("metric_ids", [])


def test_parallel_tools_run_concurrently():
    """同批两个各睡 0.4 秒的工具，并行应远快于串行 0.8 秒。"""
    def slow_a():
        time.sleep(0.4)
        return ToolResult("A 好了")

    def slow_b():
        time.sleep(0.4)
        return ToolResult("B 好了")

    tools = [
        Tool("slow_a", "慢工具 A", {"type": "object", "properties": {}}, slow_a),
        Tool("slow_b", "慢工具 B", {"type": "object", "properties": {}}, slow_b),
        Tool("final_answer", "交付", {"type": "object", "properties": {"text": {"type": "string"}}},
             lambda text: ToolResult("已交付。", terminal=True, payload={"status": "answered", "text": text})),
    ]
    # 直接对 arun_stream 的并行分支做白盒验证：构造一次返回两个调用的假模型。
    class TwoCallLLM:
        def __init__(self):
            self.n = 0

        def chat(self, messages, tools):
            from core.llm import LLMResponse, ToolCall
            self.n += 1
            if self.n == 1:
                return LLMResponse(text="", tool_calls=[
                    ToolCall(id="c1", name="slow_a", arguments={}),
                    ToolCall(id="c2", name="slow_b", arguments={})])
            return LLMResponse(text="", tool_calls=[
                ToolCall(id="c3", name="final_answer", arguments={"text": "done"})])

    t0 = time.monotonic()
    res = asyncio.run(loop.arun(TwoCallLLM(), "sys", tools, [], "并行吗？"))
    elapsed = time.monotonic() - t0
    assert res.status == "answered"
    assert elapsed < 0.65, f"并行没生效，耗时 {elapsed:.2f}s（串行应约 0.8s）"


def test_tool_timeout_is_returned_to_model_not_crash():
    def slow():
        time.sleep(2)
        return ToolResult("太晚了")

    tools = [
        Tool("slow", "慢工具", {"type": "object", "properties": {}}, slow),
        Tool("final_answer", "交付", {"type": "object", "properties": {"text": {"type": "string"}}},
             lambda text: ToolResult("已交付。", terminal=True, payload={"status": "answered", "text": text})),
    ]

    class SlowThenAnswerLLM:
        def __init__(self):
            self.n = 0
            self.seen = []

        def chat(self, messages, tools):
            from core.llm import LLMResponse, ToolCall
            self.n += 1
            self.seen.append(messages[-1].get("content", ""))
            if self.n == 1:
                return LLMResponse(text="", tool_calls=[ToolCall(id="c1", name="slow", arguments={})])
            return LLMResponse(text="", tool_calls=[
                ToolCall(id="c2", name="final_answer", arguments={"text": "超时了我知道"})])

    llm = SlowThenAnswerLLM()
    res = asyncio.run(loop.arun(llm, "sys", tools, [], "超时会怎样？", tool_timeout=0.2))
    assert res.status == "answered"
    assert any("超时" in s for s in llm.seen), "超时结果应交还给模型"


def test_stream_events_arrive_in_order(db_path):
    a = agent_with([
        ("run_sql", {"sql": SQL}),
        ("final_answer", {"text": "{{cell:q1.r0.net_sales_eur}}"}),
    ], db_path)
    kinds = []

    async def collect():
        async for ev in a.ask_stream("10 月净销售额？"):
            kinds.append(ev["type"])
            if ev["type"] == "tool_end":
                assert ev["name"] in ("run_sql", "final_answer")

    asyncio.run(collect())
    assert kinds[0] == "tool_start"
    assert kinds[-1] == "done"
    assert kinds.count("tool_start") == kinds.count("tool_end") == 2


def test_parse_sse_chunk_accumulates_text_and_tool_calls():
    text, calls, usage = [], [], {}
    assert parse_sse_chunk('data: {"choices": [{"delta": {"content": "你好"}}]}', text, calls, usage)
    assert parse_sse_chunk('data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "run_", "arguments": ""}}]}}]}', text, calls, usage)
    assert parse_sse_chunk('data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "sql", "arguments": "{\\"sql\\": 1}"}}]}}]}', text, calls, usage)
    assert parse_sse_chunk('data: [DONE]', text, calls, usage) is False
    assert "".join(text) == "你好"
    assert calls[0]["id"] == "c1"
    assert calls[0]["function"]["name"] == "run_sql"
    assert calls[0]["function"]["arguments"] == '{"sql": 1}'
