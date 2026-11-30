"""HTTP 服务：把 ShopLens 从单机 CLI 变成可多并发调用的服务。

启动：python -m uvicorn server.app:app --host 0.0.0.0 --port 8000
（Docker：docker run --entrypoint python shoplens -m uvicorn server.app:app --host 0.0.0.0 --port 8000）

端点：
- GET  /health          健康检查
- POST /ask             同步问答：等整轮跑完再返回（短问题用它）
- POST /ask/stream      流式问答：SSE，边跑边推 tool_start / tool_end / llm_text / done
- POST /ask/job         异步任务：入队即返回 job_id（202），长工具/慢问题用它
- GET  /jobs/{job_id}   查任务状态和结果

并发设计（细则见 docs/concurrency.md）：
- 无状态：每次请求现建一个 DataAgent（自己的 DuckDB 只读连接、自己的 Session），
  请求之间不共享可变状态，服务可以水平扩展、随时重启。
- 信号量：/ask 和 /ask/stream 同时跑的轮次不超过 max_concurrent_runs，超了等 10 秒，
  还拿不到就 503（而不是无限排队）。
- 背压：/ask/job 的队列满了返回 429 + Retry-After，不无限积压。
- 限流：每个 IP 每分钟最多 rate_limit_per_min 次 POST，超了 429。
- 超时：单个工具 30 秒（loop 层），单个任务 180 秒（队列层），整轮有 max_steps 兜底。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from agent.agent import build
from core.llm import LLMError
from server.config import ServerSettings
from server.queue import InMemoryJobQueue, QueueFull
from server.rate_limit import RateLimiter


class AskRequest(BaseModel):
    question: str


class AskResponse(BaseModel):
    status: str
    text: str
    metric_ids: list[str] = []
    charts: dict = {}


async def _close_llm(agent) -> None:
    llm = getattr(agent, "llm", None)
    aclose = getattr(llm, "aclose", None)
    if callable(aclose):
        await aclose()


async def _run_agent(agent_factory, question: str, settings: ServerSettings) -> dict:
    """跑一轮 Agent，返回可直接当任务结果 /ask 响应的 dict。每次现建 Agent（无状态）。"""
    agent = agent_factory()
    try:
        res = await agent.aask(question, tool_timeout=settings.tool_timeout_s)
        return {"status": res.status, "text": res.payload.get("text", ""),
                "metric_ids": res.payload.get("metric_ids", []),
                "charts": res.payload.get("charts", {})}
    finally:
        await _close_llm(agent)


def create_app(agent_factory=None, settings: ServerSettings | None = None) -> FastAPI:
    settings = settings or ServerSettings.from_env()
    factory = agent_factory or (lambda: build())
    limiter = RateLimiter(settings.rate_limit_per_min)
    semaphore = asyncio.Semaphore(settings.max_concurrent_runs)

    async def _job_runner(question: str) -> dict:
        async with semaphore:
            return await _run_agent(factory, question, settings)

    queue = InMemoryJobQueue(_job_runner, max_concurrent=settings.max_concurrent_runs,
                             max_queue=settings.max_queue, job_timeout_s=settings.job_timeout_s)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await queue.start()
        yield
        await queue.stop()

    app = FastAPI(title="ShopLens", lifespan=lifespan)
    app.state.settings = settings
    app.state.queue = queue
    app.state.limiter = limiter
    app.state.semaphore = semaphore

    def _client_key(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _rate_limited(request: Request) -> JSONResponse | None:
        if not limiter.allow(_client_key(request)):
            return JSONResponse({"detail": "请求太频繁，请稍后再试。"}, status_code=429,
                                headers={"Retry-After": "60"})
        return None

    @app.get("/health")
    async def health():
        return {"status": "ok", "queued": queue.pending_count()}

    @app.post("/ask", response_model=AskResponse)
    async def ask(req: AskRequest, request: Request):
        if (resp := _rate_limited(request)) is not None:
            return resp
        try:
            # 10 秒只卡“等空闲名额”，不卡 Agent 本身跑多久（模型调用慢是正常的）。
            async with asyncio.timeout(10):
                await semaphore.acquire()
        except TimeoutError:
            return JSONResponse({"detail": "服务正忙，请用 POST /ask/job 提交异步任务。"},
                                status_code=503)
        try:
            return await _run_agent(factory, req.question, settings)
        except LLMError as e:
            return JSONResponse({"detail": f"模型调用失败：{e}"}, status_code=502)
        finally:
            semaphore.release()

    @app.post("/ask/stream")
    async def ask_stream(req: AskRequest, request: Request):
        if (resp := _rate_limited(request)) is not None:
            return resp

        async def events():
            agent = factory()
            try:
                async with semaphore:
                    async for ev in agent.ask_stream(req.question,
                                                     tool_timeout=settings.tool_timeout_s):
                        if ev["type"] == "done":
                            # LoopResult 不是 JSON 序列化的：只推 status + payload。
                            ev = {"type": "done", "status": ev["status"], "payload": ev["payload"]}
                        yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
            except LLMError as e:
                yield f"data: {json.dumps({'type': 'error', 'detail': str(e)}, ensure_ascii=False)}\n\n"
            finally:
                await _close_llm(agent)

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/ask/job", status_code=202)
    async def ask_job(req: AskRequest, request: Request):
        if (resp := _rate_limited(request)) is not None:
            return resp
        try:
            job = queue.submit(req.question)
        except QueueFull as e:
            return JSONResponse({"detail": str(e)}, status_code=429, headers={"Retry-After": "30"})
        return {"job_id": job.id, "status": job.status}

    @app.get("/jobs/{job_id}")
    async def get_job(job_id: str):
        job = queue.get(job_id)
        if job is None:
            return JSONResponse({"detail": f"没有这个任务：{job_id}"}, status_code=404)
        return {"job_id": job.id, "status": job.status, "result": job.result, "error": job.error}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = ServerSettings.from_env()
    uvicorn.run("server.app:app", host=settings.host, port=settings.port)
