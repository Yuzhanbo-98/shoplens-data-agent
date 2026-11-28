"""手写 agent 循环（与 es-support-agent 同源的思路，抽成通用版本）。

模型每一步选工具，程序执行后把结果塞回上下文。工具可以声明自己是“终止”工具
（例如 final_answer、ask_clarification）：终止工具执行成功就结束本轮；
它也可以返回 accepted=False（例如引用校验没通过），这时把拒绝原因交还模型，循环继续。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core.llm import LLM, LLMError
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
