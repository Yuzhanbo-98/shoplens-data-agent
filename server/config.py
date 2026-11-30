"""服务配置：全部从环境变量读，有默认值，本地跑和上云跑同一份代码。"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class ServerSettings:
    host: str = "0.0.0.0"
    port: int = 8000
    max_concurrent_runs: int = 4   # 同时跑的 Agent 轮次（信号量）；模型调用是主要瓶颈
    max_queue: int = 100           # 排队上限，满了返回 429（背压），而不是无限积压
    rate_limit_per_min: int = 60   # 每个 IP 每分钟最多请求数
    job_timeout_s: float = 180.0   # 单个任务（/ask/job）最长跑多久
    tool_timeout_s: float = 30.0   # 单个工具最长跑多久（和 loop.arun 的默认值一致）

    @classmethod
    def from_env(cls) -> "ServerSettings":
        env = os.environ.get
        return cls(
            host=env("HOST", "0.0.0.0"),
            port=int(env("PORT", "8000")),
            max_concurrent_runs=int(env("MAX_CONCURRENT_RUNS", "4")),
            max_queue=int(env("MAX_QUEUE", "100")),
            rate_limit_per_min=int(env("RATE_LIMIT_PER_MIN", "60")),
            job_timeout_s=float(env("JOB_TIMEOUT_S", "180")),
            tool_timeout_s=float(env("TOOL_TIMEOUT_S", "30")),
        )
