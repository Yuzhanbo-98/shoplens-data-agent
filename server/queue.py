"""任务队列：内存版（asyncio.Queue + 固定数量的 worker）。

为什么先做内存版而不是直接上 Redis：
- 语义一样（入队、排队上限、超时、查状态），换 Redis 时只换这个类，
  接口（submit / get / pending_count）不变，服务层代码不用动。
- 本地测试不用起 Redis；上云后把 InMemoryJobQueue 换成 RedisJobQueue
  （Redis Streams / RPOPLPUSH + 认领超时），再把状态从 dict 换成 Redis Hash。

背压规则：排队中的任务数 >= max_queue 时 submit() 抛 QueueFull，
服务层转成 429 + Retry-After，而不是让队列无限增长把内存吃光。
"""
from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field


class QueueFull(RuntimeError):
    pass


@dataclass
class Job:
    id: str
    question: str
    status: str = "queued"         # queued | running | done | failed | timeout
    result: dict | None = None
    error: str = ""
    created_at: float = field(default_factory=time.time)


class InMemoryJobQueue:
    def __init__(self, run_fn: Callable[[str], Awaitable[dict]], *,
                 max_concurrent: int = 4, max_queue: int = 100, job_timeout_s: float = 180.0):
        self.run_fn = run_fn
        self.max_concurrent = max_concurrent
        self.max_queue = max_queue
        self.job_timeout_s = job_timeout_s
        self.jobs: dict[str, Job] = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []
        self._running = False

    def pending_count(self) -> int:
        return self._queue.qsize()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._workers = [asyncio.create_task(self._worker()) for _ in range(self.max_concurrent)]

    async def stop(self) -> None:
        self._running = False
        for w in self._workers:
            w.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers = []

    def submit(self, question: str) -> Job:
        if self.pending_count() >= self.max_queue:
            raise QueueFull(f"队列已满（{self.max_queue}），请稍后再试。")
        job = Job(id=uuid.uuid4().hex[:12], question=question)
        self.jobs[job.id] = job
        self._queue.put_nowait(job.id)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    async def _worker(self) -> None:
        while self._running:
            try:
                job_id = await self._queue.get()
            except asyncio.CancelledError:
                return
            job = self.jobs.get(job_id)
            if job is None:
                continue
            job.status = "running"
            try:
                job.result = await asyncio.wait_for(self.run_fn(job.question),
                                                    timeout=self.job_timeout_s)
                job.status = "done"
            except asyncio.TimeoutError:
                job.status = "timeout"
                job.error = f"任务超过 {self.job_timeout_s:g} 秒，已取消。"
            except asyncio.CancelledError:
                job.status = "failed"
                job.error = "服务关闭，任务被取消。"
                raise
            except Exception as e:  # 任务内部错误只记在任务上，不让 worker 崩掉
                job.status = "failed"
                job.error = f"{type(e).__name__}: {e}"
            finally:
                self._queue.task_done()
