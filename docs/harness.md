# ShopLens Harness 架构

> PNG 版架构图可用 `docs/harness_fig.py` 本地生成（`python3 docs/harness_fig.py`，需要中文字体 Noto Sans CJK）——二进制图片不进 git，仓库内渲染由下面的 Mermaid 图承担。

```mermaid
flowchart TB
    U[用户问题] --> E[1 入口层\nCLI / FastAPI\nserver/app.py · cli.py]
    E --> P[2 规划层\nDataAgent 拼系统提示\nagent/agent.py]
    P --> L[3 执行层\n手写循环 run / arun_stream\ncore/loop.py]
    L --> T[4 工具层\nSession.tools()\nagent/session.py]
    T --> D[5 数据层\nDuckDB · Retriever · metrics/*.yaml\nagent/db.py · agent/retrieval.py]
    T -.->|工具结果 / 拒绝原因交还模型| P
    L --- G[护栏\nsql_guard · sanity\nclaims.verify · stream_verify]
    L --- S[状态\nSession · history · MemoryStore]
    L --- O[可观测\nTrace · --steps · L1/L2/L3 评测]
```

## 一、Harness 是什么

一句话：**Harness 是 Agent 的骨架——模型只决定“下一步调哪个工具”，循环、工具注册、状态、护栏、可观测性全部由程序接管。** ShopLens 没用 LangGraph，六层都是手写代码，每一层都能在面试里指着文件讲。

| 层 | 职责 | 代码 | 关键规则 |
| --- | --- | --- | --- |
| 入口 | 接请求、限流、排队 | `server/app.py`、`cli.py` | 信号量最多 4 路；队列满 100 → 429；每 IP 60 次/分钟 |
| 规划 | 拼系统提示，选下一步 | `agent/agent.py`、`agent/prompts.py` | 提示 = 常驻规则 + Skill 清单（只列名）+ 本轮相关记忆 |
| 执行 | 跑循环，调工具 | `core/loop.py` | 最多 12 步；终止工具串行，其余并行；单工具超时 30s |
| 工具 | 注册与执行 7+2 个工具 | `agent/session.py` | `Tool(name, description, parameters, fn)`，按名查表 |
| 数据 | 只读查询与检索 | `agent/db.py`、`agent/retrieval.py` | DuckDB 只读；BM25 + 可选向量，RRF 融合 |
| 模型 | 调模型、流式、重试 | `core/llm.py` | `LLM` / `AsyncLLM` 协议；`achat_stream` 推 SSE 事件 |

横切三件套（不属于某一层，服务所有层）：**护栏**（`sql_guard`、`sanity`、`claims.verify`、`stream_verify`）、**状态**（`Session` 结果登记表、`history`、`MemoryStore` 三层记忆）、**可观测**（`core/trace.py`，`--steps` 回放）。

## 二、一次提问走过的路

1. **入口**：CLI 或 `POST /ask` 接到问题；HTTP 层先过限流和信号量，排队则走 `/ask/job` 异步。
2. **规划**：`DataAgent.system_prompt_for()` 拼出本轮系统提示（常驻规则 + Skill 清单 + 相关长期记忆）。
3. **执行**：`loop.run` / `arun_stream` 开始循环；模型每步返回要调的工具和参数。
4. **工具**：按名查表执行——`retrieve_context` 找指标定义和例库，`run_sql` 查数（只读，带 sanity 检查），`make_chart` 出图。
5. **回流**：工具结果（或超时、报错、校验拒绝）以 `ToolResult` 交还模型，继续循环；`final_answer` / `ask_clarification` 是终止工具，一到即结束本轮。
6. **交付**：`final_answer` 先过 `claims.verify`（裸数字、缺引用拦截）再过 `stream_verify`（引用语义对不对）；不通过退回模型重写，最多 2 次，仍不通过就 `gave_up`，不交付有问题的数字。流式路径上，`verify_warning` 在引用一完整就推出去，不用等整轮跑完。

## 三、三个刻意的设计决定

1. **手写循环，不用 LangGraph。** 评测要的是确定性：同步 `run()` 原样保留给评测，异步流式是新增路径，不改旧行为。框架的图、节点、边在这里没有带来信息，只有成本。
2. **终止工具按名字判断，不改 `Tool` 结构。** `_is_terminal_tool()` 只认 `final_answer` / `ask_clarification`，旧工具定义原样兼容；并行规则也因此简单：同批非终止工具 `asyncio.gather` 并行，终止工具串行、第一个 terminal 结果即停。
3. **失败退回模型，而不是让循环崩掉。** 工具超时、SQL 报错、校验不通过，统一变成一条工具结果交还模型，让模型决定重试、换方法还是如实说做不到。这是 Q8（最终汇总慢怎么办）和 Q21（工具跑很久模型怎么办）的同一个答案。

## 四、面试 30 秒怎么答（Q3：Harness 框架主要组件）

> “我的 Harness 是手写的，分六层：入口是 CLI 和 FastAPI，带限流和队列；规划层是 DataAgent，负责拼系统提示；执行层是 `core/loop.py` 的循环，最多 12 步，终止工具串行、其余并行，单工具超时 30 秒；工具层是 `Session.tools()` 注册的 7 个核心工具加 2 个按需工具；数据层是只读 DuckDB 加 BM25 + 向量检索；模型层是 OpenAI 兼容协议，支持 SSE 流式。横切的是护栏、状态和可观测性三件套——护栏四层，引用校验不通过就退回重写。”

同一张图还能接住的其他问题：

| 面试题 | 落点 |
| --- | --- |
| Q2 高并发 | 入口层：无状态 per-request Agent + 信号量 + 队列背压 + 限流，见 `docs/concurrency.md` |
| Q6 / Q7 / Q8 流式与延迟 | `achat_stream` 推 `text_delta` / `tool_arg_delta`；`arun_stream` 边跑边推事件；工具并行 + 超时交还模型 |
| Q10 / Q13–Q16 状态与记忆 | `Session`（本轮）+ `history`（多轮）+ `MemoryStore`（情景/语义长期记忆，最新显式纠正胜出） |
| Q20 Skills 和系统提示的区别 | 常驻规则进 `SYSTEM_PROMPT`；Skill 是按需加载的能力包，清单常驻、全文按需，见 `skills/` |
| Q22 校验是不是实时的 | `stream_verify.py`：`final_answer` 参数流式到达时即校验，`verify_warning` 立刻推出 |
