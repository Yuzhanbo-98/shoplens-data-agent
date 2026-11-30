"""按 IP 限流：令牌桶（token bucket）。

每个 IP 一个桶，每分钟补 rate_per_min 个令牌，最多攒 capacity 个；
请求先拿令牌，拿不到返回 False（服务层转 429）。
桶是内存 dict：单机够用；多副本部署时换成 Redis（令牌数放 Redis，Lua 脚本原子扣减），
接口（allow）不变。
"""
from __future__ import annotations

import time


class RateLimiter:
    def __init__(self, per_min: int = 60, capacity: int | None = None):
        self.per_min = per_min
        self.capacity = capacity or per_min
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, updated_at)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        tokens, updated = self._buckets.get(key, (float(self.capacity), now))
        tokens = min(self.capacity, tokens + (now - updated) * self.per_min / 60.0)
        if tokens < 1:
            self._buckets[key] = (tokens, now)
            return False
        self._buckets[key] = (tokens - 1, now)
        return True
