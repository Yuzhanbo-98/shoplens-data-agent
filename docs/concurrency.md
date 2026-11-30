# ShopLens 高并发设计（一页纸）

> 面试问题：“Agent 跑在云服务器上，怎么处理高并发？”
> 这一页是答案的提纲；实现在 `server/`（`app.py` / `queue.py` / `rate_limit.py` / `config.py`）。

## 架构图

```
客户端 ──► 负载均衡 ──► FastAPI 实例 × N（无状态，可水平扩展）
                              │
                              ├─ POST /ask         同步问答（短问题）
                              ├─ POST /ask/stream  SSE 流式（边跑边推）
                              ├─ POST /ask/job     入队即返回 job_id（长任务）
                              └─ GET  /jobs/{id}   轮询任务结果
                                        │
                              内存任务队列（asyncio.Queue + worker）
                              换 Redis 时只换 server/queue.py，接口不变
                                        │
                              Agent（每次请求现建一个）
                              DuckDB 只读连接 / Session / 工具
                                        │
                              模型接口（httpx AsyncClient，连接复用）
```

## 五个决策，每个一句话

1. **无状态**：每次请求现建一个 `DataAgent`（自己的 DuckDB 只读连接、自己的
   Session、自己的工具登记表），请求之间不共享可变状态。所以实例可以随便加、
   随时重启、前面挂负载均衡——这是能水平扩展的前提。
2. **信号量限流**：同时跑的 Agent 轮次不超过 `MAX_CONCURRENT_RUNS`（默认 4）。
   `/ask` 等空闲名额最多 10 秒，拿不到返回 503 并提示走 `/ask/job`；
   模型调用是主要瓶颈，数不能设得比模型配额大。
3. **背压，不无限排队**：`/ask/job` 的队列上限 `MAX_QUEUE`（默认 100），
   满了返回 429 + `Retry-After: 30`。队列无限增长只会把内存吃光、让所有请求都变慢。
4. **分层超时**：单个工具 30 秒（`loop.arun`，超时当工具结果交还模型）、
   单个任务 180 秒（队列层，超时取消）、整轮 `max_steps=12` 兜底。
   超时不等于崩溃：超时是交给模型处理的一个结果，不是 500。
5. **按 IP 限流 + 连接复用**：每个 IP 每分钟 `RATE_LIMIT_PER_MIN` 次 POST，
   超了 429；模型调用走同一个 `httpx.AsyncClient`（`achat` 内复用，请求结束 `aclose`），
   不每次建连接。

## 数字（默认配置，环境变量可调）

| 参数 | 默认 | 改哪里 |
| --- | --- | --- |
| 同时跑的轮次 | 4 | `MAX_CONCURRENT_RUNS` |
| 排队上限 | 100 | `MAX_QUEUE` |
| 每 IP 每分钟请求 | 60 | `RATE_LIMIT_PER_MIN` |
| 单个工具超时 | 30 秒 | `TOOL_TIMEOUT_S` |
| 单个任务超时 | 180 秒 | `JOB_TIMEOUT_S` |

## 上云后要换的三样东西（现在是内存版，接口已留好）

- 任务队列 → Redis Streams（认领超时 + 失败重试），状态从 dict 换成 Redis Hash。
- 限流 → Redis 令牌桶（Lua 脚本原子扣减），多副本之间共享计数。
- 会话/记忆 → `data/memory.json` 目前是本地文件，多副本要放 Redis 或 Postgres；
  DuckDB 数据文件本身是只读的，多副本各读一份没问题。

## 压测思路（面试常问的下一句）

先测单实例：并发从 1 加到 32，看 `/ask` 的 p50/p95 延迟和 503 比例，
找到信号量为 4 时的拐点；再加实例，看延迟是否随实例数线性下降。
瓶颈大概率在模型接口（配额 / 延迟），不在 ShopLens 自己这一层——
这正是信号量要卡住的原因：别让排队的请求把模型配额打爆。
