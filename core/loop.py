"""手写 agent 循环（与 es-support-agent 同源的思路，抽成通用版本）。

模型每一步选工具，程序执行后把结果塞回上下文。工具可以声明自己是“终止”工具
（例如 final_answer、ask_clarification）：终止工具执行成功就结束本轮；
它也可以返回 accepted=False（例如引用校验没通过），这时把拒绝原因交还模型，循环继续。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Callable

from core.llm import LLM, LLMError, _is_async_llm
from core.trace import Trace


@dataclass
class ToolResult:
    content: str                     # 交还给模型的文本
    terminal: bool = False           # True = 本轮到此结束
    payload: dict[str, Any] = field(default_factory=dict)   # 给调用方的结构化结果


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., ToolResult]

    @property
    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class LoopResult:
    status: str                      # answered | clarify | gave_up
    payload: dict[str, Any]
    trace: Trace
    history: list[dict]


GAVE_UP = "没能可靠地回答这个问题。"


def run(llm: LLM, system: str, tools: list[Tool], history: list[dict], question: str,
        *, max_steps: int = 12) -> LoopResult:
    by_name = {t.name: t for t in tools}
    specs = [t.spec for t in tools]
    history = history + [{"role": "user", "content": question}]
    trace = Trace(question=question)

    for _ in range(max_steps):
        t0 = time.time()
        try:
            resp = llm.chat([{"role": "system", "content": system}] + history, specs)
        except LLMError as e:
            trace.add(kind="llm", output=f"error: {e}")
            break
        trace.add(kind="llm", output=resp.text[:2000], ms=int((time.time() - t0) * 1000),
                  input_tokens=resp.usage.get("input_tokens", 0),
                  output_tokens=resp.usage.get("output_tokens", 0))
        history.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls})

        if not resp.tool_calls:
            # 规则：数字结论只能经由 final_answer 交付。纯文本回复会被退回一次。
            history.append({"role": "user", "content":
                            "请通过 final_answer 工具提交结论（数字必须用 {{cell:...}} 引用），"
                            "或用 ask_clarification 提问。"})
            continue

        for tc in resp.tool_calls:
            tool = by_name.get(tc.name)
            t0 = time.time()
            if tool is None:
                result = ToolResult(content=f"错误：没有名为 {tc.name} 的工具。")
            else:
                try:
                    result = tool.fn(**tc.arguments)
                except TypeError as e:
                    result = ToolResult(content=f"参数错误：{e}")
                except Exception as e:  # 工具内部错误交还给模型，而不是让整个循环崩掉
                    result = ToolResult(content=f"工具执行出错：{type(e).__name__}: {e}")
            trace.add(kind="tool", name=tc.name, arguments=tc.arguments, output=result.content[:4000],
                      ms=int((time.time() - t0) * 1000))
            history.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": result.content})
            if result.terminal:
                status = result.payload.get("status", "answered")
                return LoopResult(status=status, payload=result.payload, trace=trace, history=history)

    history.append({"role": "assistant", "content": GAVE_UP, "tool_calls": []})
    return LoopResult(status="gave_up", payload={"text": GAVE_UP}, trace=trace, history=history)


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


# ---------------- 异步版：流式事件 + 并行工具调用 + 超时 ----------------
# 同步 run() 原样保留（评测走它），异步是新增路径，不改旧行为。
#
# 事件（dict，供 CLI / 将来的 HTTP 服务边跑边推给用户）：
#   {"type": "llm_text", "text": ...}          模型流式吐出的文本碎片（有就推）
#   {"type": "tool_arg_delta", "name": ..., "text": ...}  工具参数的流式碎片（模型调工具时）
#   {"type": "tool_start", "name": ...}        开始执行某个工具
#   {"type": "tool_end", "name": ..., "ms": n, "preview": ...}  工具完成（超时也算完成）
#   {"type": "done", "status": ..., "payload": ...}              本轮结束
# DataAgent.ask_stream 在 loop 事件之上还推一种：
#   {"type": "verify_warning", "issue": ...}   流式实时校验发现引用语义问题
#
# 并行规则：同一轮模型一次要调多个非终止工具时，并行跑（asyncio.gather），
# 每个工具单独计时、单独超时；终止工具（final_answer / ask_clarification）
# 按原顺序串行跑，第一个 terminal 结果即结束——和同步版行为一致。
# 超时规则：单个工具超过 tool_timeout 秒就取消它，把“超时”当成一条工具结果
# 交还给模型，让模型决定重试、换方法还是如实说做不到，而不是整个循环崩掉。


async def _call_llm(llm: Any, messages: list[dict], specs: list[dict],
                    on_event: Callable[[dict], Any] | None = None):
    if _is_async_llm(llm):
        stream = getattr(llm, "achat_stream", None)
        if callable(stream):
            resp = None
            async for ev in stream(messages, specs):
                if ev.get("type") == "text_delta" and on_event is not None:
                    await _emit(on_event, {"type": "llm_text", "text": ev["text"]})
                elif ev.get("type") == "tool_arg_delta" and on_event is not None:
                    await _emit(on_event, {"type": "tool_arg_delta",
                                           "name": ev.get("name", ""), "text": ev["text"]})
                elif ev.get("type") == "done":
                    resp = ev["response"]
            if resp is None:
                raise LLMError("流式模型没有返回 done 事件")
            return resp
        return await llm.achat(messages, specs)
    return await asyncio.to_thread(llm.chat, messages, specs)


async def _emit(on_event: Callable[[dict], Any] | None, event: dict) -> None:
    if on_event is None:
        return
    r = on_event(event)
    if inspect.isawaitable(r):
        await r


async def _run_tool(tool: Tool, arguments: dict, *, timeout: float) -> ToolResult:
    try:
        if inspect.iscoroutinefunction(tool.fn):
            coro = tool.fn(**arguments)
        else:
            coro = asyncio.to_thread(tool.fn, **arguments)
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError:
        return ToolResult(content=f"工具 {tool.name} 超时（>{timeout:g}s），已取消。"
                                  "可以换一个更快的方法重试，或如实说明这一步没能完成。")
    except TypeError as e:
        return ToolResult(content=f"参数错误：{e}")
    except Exception as e:  # 工具内部错误交还给模型，而不是让整个循环崩掉
        return ToolResult(content=f"工具执行出错：{type(e).__name__}: {e}")


async def arun(llm: Any, system: str, tools: list[Tool], history: list[dict], question: str,
               *, max_steps: int = 12, tool_timeout: float = 30.0,
               on_event: Callable[[dict], Any] | None = None) -> LoopResult:
    result: LoopResult | None = None
    async for event in arun_stream(llm, system, tools, history, question,
                                   max_steps=max_steps, tool_timeout=tool_timeout,
                                   on_event=on_event):
        if event["type"] == "done":
            result = event["result"]
    assert result is not None
    return result


async def arun_stream(llm: Any, system: str, tools: list[Tool], history: list[dict],
                      question: str, *, max_steps: int = 12, tool_timeout: float = 30.0,
                      on_event: Callable[[dict], Any] | None = None) -> AsyncIterator[dict]:
    """边跑边 yield 事件；on_event 回调和 yield 是同一批事件的两条通道，二选一用。

    注意：llm_text 是模型每轮调用内实时流出的 token 碎片（achat_stream 提供时）；
    同步模型没有 token 流，就没有 llm_text 事件，只有 tool_start / tool_end / done。
    """
    by_name = {t.name: t for t in tools}
    specs = [t.spec for t in tools]
    history = history + [{"role": "user", "content": question}]
    trace = Trace(question=question)
    queue: asyncio.Queue[dict] = asyncio.Queue()

    async def _send(event: dict) -> None:
        await queue.put(event)
        await _emit(on_event, event)

    async def _drain(task: asyncio.Task) -> AsyncIterator[dict]:
        while not task.done():
            try:
                yield await asyncio.wait_for(queue.get(), timeout=0.05)
            except asyncio.TimeoutError:
                continue
        while not queue.empty():
            yield queue.get_nowait()

    for _ in range(max_steps):
        t0 = time.time()
        llm_task = asyncio.create_task(
            _call_llm(llm, [{"role": "system", "content": system}] + history, specs, _send))
        async for event in _drain(llm_task):
            yield event
        try:
            resp = llm_task.result()
        except LLMError as e:
            trace.add(kind="llm", output=f"error: {e}")
            break
        trace.add(kind="llm", output=resp.text[:2000], ms=int((time.time() - t0) * 1000),
                  input_tokens=resp.usage.get("input_tokens", 0),
                  output_tokens=resp.usage.get("output_tokens", 0))
        history.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls})

        if not resp.tool_calls:
            history.append({"role": "user", "content":
                            "请通过 final_answer 工具提交结论（数字必须用 {{cell:...}} 引用），"
                            "或用 ask_clarification 提问。"})
            continue

        terminal = [tc for tc in resp.tool_calls
                    if by_name.get(tc.name) is not None and _is_terminal_tool(by_name[tc.name])]
        # 终止工具串行、其余并行；本轮没有终止工具时全部并行。
        if terminal:
            ordered = resp.tool_calls
            results: list[tuple[Any, ToolResult, int]] = []
            for tc in ordered:
                tool = by_name.get(tc.name)
                t1 = time.time()
                await _send({"type": "tool_start", "name": tc.name})
                while not queue.empty():
                    yield queue.get_nowait()  # 开始事件先推出去，别等工具跑完才报
                if tool is None:
                    r = ToolResult(content=f"错误：没有名为 {tc.name} 的工具。")
                else:
                    r = await _run_tool(tool, tc.arguments, timeout=tool_timeout)
                ms = int((time.time() - t1) * 1000)
                results.append((tc, r, ms))
                await _send({"type": "tool_end", "name": tc.name, "ms": ms,
                             "preview": r.content[:200]})
                while not queue.empty():
                    yield queue.get_nowait()
                if r.terminal:
                    break  # 和同步版一致：终止工具一结束就停，不再跑同批剩下的调用
        else:
            async def _one(tc):
                t1 = time.time()
                await _send({"type": "tool_start", "name": tc.name})
                tool = by_name.get(tc.name)
                if tool is None:
                    r = ToolResult(content=f"错误：没有名为 {tc.name} 的工具。")
                else:
                    r = await _run_tool(tool, tc.arguments, timeout=tool_timeout)
                ms = int((time.time() - t1) * 1000)
                await _send({"type": "tool_end", "name": tc.name, "ms": ms,
                            "preview": r.content[:200]})
                return tc, r, ms

            gather_task = asyncio.ensure_future(asyncio.gather(*[_one(tc) for tc in resp.tool_calls]))
            async for event in _drain(gather_task):
                yield event
            results = list(gather_task.result())

        for tc, result, ms in results:
            trace.add(kind="tool", name=tc.name, arguments=tc.arguments, output=result.content[:4000], ms=ms)
            history.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": result.content})
            if result.terminal:
                status = result.payload.get("status", "answered")
                done = LoopResult(status=status, payload=result.payload, trace=trace, history=history)
                yield {"type": "done", "status": status, "payload": result.payload, "result": done}
                return

    history.append({"role": "assistant", "content": GAVE_UP, "tool_calls": []})
    done = LoopResult(status="gave_up", payload={"text": GAVE_UP}, trace=trace, history=history)
    yield {"type": "done", "status": "gave_up", "payload": {"text": GAVE_UP}, "result": done}


def _is_terminal_tool(tool: Tool) -> bool:
    # 终止性不在 Tool 上声明：按名字判断（final_answer / ask_clarification）。
    # 这样不用改 Tool 的数据结构，旧工具定义原样兼容。
    return tool.name in ("final_answer", "ask_clarification")
