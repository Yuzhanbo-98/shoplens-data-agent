"""手写的模型适配层：只用 httpx 发 HTTP 请求，不用任何厂商 SDK。

内部统一的消息格式（与厂商无关）：
  {"role": "system", "content": str}
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall, ...]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}

工具定义统一为：{"name": str, "description": str, "parameters": <JSON Schema>}
每个适配器负责把统一格式转换成各家接口的格式，再把返回结果转换回来。
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class LLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse: ...


class AsyncLLM(Protocol):
    """有原生异步调用的模型：优先走 achat，避免占住事件循环。

    只有 achat，没有 achat_stream 也没关系；流式 token 是加分项，不是必需。
    """

    async def achat(self, messages: list[dict], tools: list[dict]) -> LLMResponse: ...


def _is_async_llm(llm: Any) -> bool:
    return callable(getattr(llm, "achat", None))


class LLMError(RuntimeError):
    pass


RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


def post_with_retry(
    client: httpx.Client,
    url: str,
    headers: dict,
    payload: dict,
    max_retries: int = 3,
    base_delay: float = 1.0,
    sleep=time.sleep,
) -> dict:
    """POST，遇到限流 / 5xx / 超时按指数退避重试。"""
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.post(url, headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_err = e
        else:
            if resp.status_code < 400:
                return resp.json()
            if resp.status_code not in RETRYABLE_STATUS:
                raise LLMError(f"HTTP {resp.status_code}: {resp.text[:500]}")
            last_err = LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            retry_after = resp.headers.get("retry-after")
            if retry_after and retry_after.replace(".", "", 1).isdigit() and attempt < max_retries:
                sleep(min(float(retry_after), 30))
                continue
        if attempt < max_retries:
            sleep(base_delay * (2**attempt) + random.uniform(0, 0.25))
    raise LLMError(f"重试 {max_retries} 次后仍失败：{last_err}")


async def apost_with_retry(
    client: httpx.AsyncClient,
    url: str,
    headers: dict,
    payload: dict,
    max_retries: int = 3,
    base_delay: float = 1.0,
) -> dict:
    """post_with_retry 的异步版：重试时用 asyncio.sleep，不阻塞事件循环。"""
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.post(url, headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_err = e
        else:
            if resp.status_code < 400:
                return resp.json()
            if resp.status_code not in RETRYABLE_STATUS:
                raise LLMError(f"HTTP {resp.status_code}: {resp.text[:500]}")
            last_err = LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            retry_after = resp.headers.get("retry-after")
            if retry_after and retry_after.replace(".", "", 1).isdigit() and attempt < max_retries:
                await asyncio.sleep(min(float(retry_after), 30))
                continue
        if attempt < max_retries:
            await asyncio.sleep(base_delay * (2**attempt) + random.uniform(0, 0.25))
    raise LLMError(f"重试 {max_retries} 次后仍失败：{last_err}")


def _accumulate_tool_calls(parts: list[dict], delta_calls: list[dict]) -> None:
    """把流式返回的 tool_call 碎片（按 index）拼回完整调用。"""
    for dc in delta_calls or []:
        idx = dc.get("index", 0)
        while len(parts) <= idx:
            parts.append({"id": "", "function": {"name": "", "arguments": ""}})
        part = parts[idx]
        if dc.get("id"):
            part["id"] = dc["id"]
        fn = dc.get("function") or {}
        if fn.get("name"):
            part["function"]["name"] += fn["name"]
        if fn.get("arguments"):
            part["function"]["arguments"] += fn["arguments"]


def parse_sse_chunk(line: str, text_parts: list[str], call_parts: list[dict],
                    usage: dict) -> bool:
    """解析一行 SSE（`data: {...}`），返回 False 表示流结束（`[DONE]`）。

    调用方按行喂，text_parts / call_parts / usage 会被原地累积。
    单独抽出来是为了可测试：不用发真实请求也能验流式解析。
    """
    line = line.strip()
    if not line.startswith("data:"):
        return True
    data = line[5:].strip()
    if data == "[DONE]":
        return False
    try:
        payload = json.loads(data)
    except json.JSONDecodeError:
        return True
    choice = (payload.get("choices") or [{}])[0]
    delta = choice.get("delta") or {}
    if delta.get("content"):
        text_parts.append(delta["content"])
    _accumulate_tool_calls(call_parts, delta.get("tool_calls") or [])
    u = payload.get("usage") or {}
    if u.get("prompt_tokens") is not None:
        usage["input_tokens"] = u["prompt_tokens"]
    if u.get("completion_tokens") is not None:
        usage["output_tokens"] = u["completion_tokens"]
    return True


def _parse_args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {"_value": val}
    except json.JSONDecodeError:
        return {"_raw": raw}


class OpenAICompatLLM:
    """OpenAI 兼容的 /chat/completions 接口：OpenAI、DeepSeek、通义千问、Ollama、vLLM 等。"""

    def __init__(self, base_url: str, api_key: str, model: str, *, temperature: float = 0.2,
                 timeout: float = 60, max_retries: int = 3, client: httpx.Client | None = None):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self.client = client or httpx.Client(timeout=timeout)
        self._aclient: httpx.AsyncClient | None = None

    @staticmethod
    def to_wire_messages(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [
                        {"id": tc.id, "type": "function",
                         "function": {"name": tc.name, "arguments": json.dumps(tc.arguments, ensure_ascii=False)}}
                        for tc in m["tool_calls"]
                    ]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    @staticmethod
    def to_wire_tools(tools: list[dict]) -> list[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                  "parameters": t["parameters"]}} for t in tools]

    @staticmethod
    def parse(data: dict) -> LLMResponse:
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"无法解析返回：{str(data)[:300]}") from e
        calls = [
            ToolCall(id=tc.get("id") or f"call_{i}", name=tc["function"]["name"],
                     arguments=_parse_args(tc["function"].get("arguments")))
            for i, tc in enumerate(msg.get("tool_calls") or [])
        ]
        u = data.get("usage") or {}
        return LLMResponse(text=msg.get("content") or "", tool_calls=calls,
                           usage={"input_tokens": u.get("prompt_tokens", 0),
                                  "output_tokens": u.get("completion_tokens", 0)})

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        payload: dict[str, Any] = {"model": self.model, "messages": self.to_wire_messages(messages),
                                   "temperature": self.temperature}
        if tools:
            payload["tools"] = self.to_wire_tools(tools)
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        return self.parse(post_with_retry(self.client, self.url, headers, payload, self.max_retries))

    def _payload(self, messages: list[dict], tools: list[dict], *, stream: bool = False) -> dict:
        payload: dict[str, Any] = {"model": self.model, "messages": self.to_wire_messages(messages),
                                   "temperature": self.temperature, "stream": stream}
        if tools:
            payload["tools"] = self.to_wire_tools(tools)
        return payload

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    async def _get_aclient(self) -> httpx.AsyncClient:
        if self._aclient is None:
            self._aclient = httpx.AsyncClient(timeout=self.timeout)
        return self._aclient

    async def aclose(self) -> None:
        """关掉复用的 AsyncClient（连接池）。服务每请求建一个 LLM 实例时，请求结束调它。"""
        if self._aclient is not None:
            await self._aclient.aclose()
            self._aclient = None

    async def achat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        """异步版 chat：同一份解析逻辑，只是不占住事件循环。"""
        client = await self._get_aclient()
        data = await apost_with_retry(client, self.url, self._headers(),
                                      self._payload(messages, tools), self.max_retries)
        return self.parse(data)

    async def achat_stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[dict]:
        """流式版 chat：每收到一个 token 碎片就 yield 一次。

        事件：{"type": "text_delta", "text": ...}，最后是
        {"type": "done", "response": LLMResponse}。
        中途断流 / 解析失败时抛 LLMError，调用方按普通失败重试或退回同步 chat。
        """
        client = await self._get_aclient()
        text_parts: list[str] = []
        call_parts: list[dict] = []
        usage: dict[str, int] = {}
        try:
            async with client.stream("POST", self.url, headers=self._headers(),
                                     json=self._payload(messages, tools, stream=True)) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise LLMError(f"HTTP {resp.status_code}: {body[:500]!r}")
                async for raw in resp.aiter_lines():
                    before_text = "".join(text_parts)
                    before_args = [(p.get("function", {}).get("name") or "",
                                    len(p.get("function", {}).get("arguments") or ""))
                                   for p in call_parts]
                    if not parse_sse_chunk(raw, text_parts, call_parts, usage):
                        break
                    new_text = "".join(text_parts)[len(before_text):]
                    if new_text:
                        yield {"type": "text_delta", "text": new_text}
                    # 工具参数也是流式来的：把新增的参数碎片也推出来，调用方才能
                    # 在 final_answer 的文本还没跑完时就开始校验引用（见 agent/stream_verify.py）。
                    for (name, prev_len), p in zip(before_args, call_parts):
                        args = p.get("function", {}).get("arguments") or ""
                        if len(args) > prev_len:
                            yield {"type": "tool_arg_delta",
                                   "name": p.get("function", {}).get("name") or name,
                                   "text": args[prev_len:]}
                    for p in call_parts[len(before_args):]:
                        args = p.get("function", {}).get("arguments") or ""
                        if args:
                            yield {"type": "tool_arg_delta",
                                   "name": p.get("function", {}).get("name") or "", "text": args}
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise LLMError(f"流式请求失败：{e}") from e
        calls = [
            ToolCall(id=p.get("id") or f"call_{i}", name=p["function"]["name"],
                     arguments=_parse_args(p["function"].get("arguments")))
            for i, p in enumerate(call_parts) if p["function"].get("name")
        ]
        yield {"type": "done", "response": LLMResponse(text="".join(text_parts), tool_calls=calls,
                                                       usage=usage)}


class AnthropicLLM:
    """Anthropic Messages 接口（/v1/messages），直接用 HTTP 调用。"""

    def __init__(self, base_url: str, api_key: str, model: str, *, max_tokens: int = 1024,
                 temperature: float = 0.2, timeout: float = 60, max_retries: int = 3,
                 client: httpx.Client | None = None):
        base = base_url.rstrip("/")
        self.url = base + ("/messages" if base.endswith("/v1") else "/v1/messages")
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.max_retries = max_retries
        self.client = client or httpx.Client(timeout=timeout)

    @staticmethod
    def to_wire(messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts: list[str] = []
        out: list[dict] = []
        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(m["content"])
            elif role == "user":
                out.append({"role": "user", "content": [{"type": "text", "text": m["content"]}]})
            elif role == "assistant":
                blocks: list[dict] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments})
                out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            elif role == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                # 连续的工具结果要合并进同一条 user 消息
                if out and out[-1]["role"] == "user" and out[-1]["content"] and \
                        out[-1]["content"][0].get("type") == "tool_result":
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return "\n\n".join(system_parts), out

    @staticmethod
    def parse(data: dict) -> LLMResponse:
        if "content" not in data:
            raise LLMError(f"无法解析返回：{str(data)[:300]}")
        texts, calls = [], []
        for b in data["content"]:
            if b.get("type") == "text":
                texts.append(b.get("text", ""))
            elif b.get("type") == "tool_use":
                calls.append(ToolCall(id=b["id"], name=b["name"], arguments=b.get("input") or {}))
        u = data.get("usage") or {}
        return LLMResponse(text="".join(texts), tool_calls=calls,
                           usage={"input_tokens": u.get("input_tokens", 0),
                                  "output_tokens": u.get("output_tokens", 0)})

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        system, wire = self.to_wire(messages)
        payload: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens,
                                   "temperature": self.temperature, "messages": wire}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [{"name": t["name"], "description": t["description"],
                                 "input_schema": t["parameters"]} for t in tools]
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        return self.parse(post_with_retry(self.client, self.url, headers, payload, self.max_retries))


def make_llm(cfg) -> LLM:
    if cfg.llm_provider == "anthropic":
        return AnthropicLLM(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
    if cfg.llm_provider == "openai":
        return OpenAICompatLLM(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
    raise ValueError(f"未知的 LLM_PROVIDER：{cfg.llm_provider}")


class OpenAICompatEmbedder:
    """OpenAI 兼容的 /embeddings 接口（bge-m3 等多语模型都可以），只用 httpx。"""

    def __init__(self, base_url: str, api_key: str, model: str, *, timeout: float = 60,
                 client: httpx.Client | None = None):
        self.url = base_url.rstrip("/") + "/embeddings"
        self.api_key = api_key
        self.model = model
        self.client = client or httpx.Client(timeout=timeout)

    def embed(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        data = post_with_retry(self.client, self.url, headers, {"model": self.model, "input": texts})
        try:
            rows = sorted(data["data"], key=lambda r: r["index"])
            return [r["embedding"] for r in rows]
        except (KeyError, TypeError) as e:
            raise LLMError(f"无法解析 embedding 返回：{str(data)[:300]}") from e
