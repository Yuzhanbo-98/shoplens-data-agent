# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**会说“我不确定”的 [Shopify](https://www.shopify.com) 电商数据分析 Agent：结论里每个数字都有出处。**

> 30 道开发题：SQL 可执行、结果正确、无编造数字三项均为 **100%**；11 道留出题：结果正确率 **88.9%**，无编造数字 **100%**（2026-11-28 版本，deepseek-chat）。

> 姊妹项目：[es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent)，给同一家店的西语顾客用的客服 Agent。

店主用中文、英文或西班牙语提问，ShopLens 先检索指标定义和表说明，再写 SQL、在 DuckDB 上运行、发现问题自己改、画图，
最后给出结论。**结论里每个数字都是对某个查询结果单元格的引用**，没有来源的数字会被程序拦下。

手写 agent 循环，不用 LangChain / LangGraph，也不用任何厂商 SDK：模型调用只用 httpx，
OpenAI 兼容接口（DeepSeek、通义等）和 Anthropic 都能换。模型适配层最早从 [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent) 复制过来，之后这里加了异步和流式，两边已经分叉，以本仓库的 `core/llm.py` 为准。

> 状态（2026-11-30）：CLI 和 HTTP 服务可用，80 多个单元测试通过（`python -m pytest -q`，不需要 API key）；30 道评测题的标准答案和 29 条示例 SQL 均已人工审核；DeepSeek（deepseek-chat）完整评测结果见下。

## 演示视频（1 分 45 秒）

[![ShopLens 演示视频](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

点图片播放（[直接下载 mp4](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)）。中文配音，画面内嵌中英双语字幕，另有单独的字幕文件：[中文](docs/demo/shoplens-demo.zh.srt) / [English](docs/demo/shoplens-demo.en.srt)。
演示了三个问题：普通问题（10 月净销售额）、模糊问题（它会反问）、陷阱题（直接对原始订单表求和，它会指出测试单、取消单和没换汇的外币订单）。最后展示评测成绩。
终端画面是真实运行结果的回放，用 `python cli.py --steps "问题"` 可以自己复现。

## 它和普通 Text-to-SQL 的区别

| | 怎么做 | 代码 |
|---|---|---|
| RAG 检索 | 写 SQL 前检索指标定义、表说明、已验证的问题→SQL 例子（29 条，带 `uses` 链接到口径）。手写 BM25 + 可选向量检索，RRF 融合；向量存在 DuckDB 里，不需要向量库 | `agent/retrieval.py` |
| 指标口径 | 8 个指标的定义写成 YAML（GMV ≠ 净销售额，复购率不算游客……） | `metrics/` |
| 反编造 | 数字必须写成 `{{cell:q2.r0.net_sales_eur}}`，程序取值渲染；裸数字退回重写，最多 2 次 | `agent/claims.py` |
| 合理性检查 | 每次查询后自动检查：空结果、join 行爆炸、数量级超过全店总额、比例越界、日期越界、查原始表没去测试单/没换汇 | `agent/sanity.py` |
| 主动澄清 | “最近”“最好”这类含糊问题先反问，给 2–3 个选项 | `ask_clarification` |
| 只读安全 | SQL 守卫 + 只读连接 + 10 秒超时 + 200 行上限 | `agent/sql_guard.py`、`agent/db.py` |

```
用户提问 → RAG 检索 → 写 SQL 并运行 → 合理性检查 ──有警告──→ 改 SQL 重跑（≤3 次）
               │                          │
            有歧义→反问用户               画图 → 写结论（单元格引用）→ 引用校验 ──不通过──→ 重写（≤2 次）
                                                                            │
                                                                        回答用户
```

## 数据

商品结构来自 Shopify 开发店 lumi-es-test（Admin GraphQL 导出，`data/export_shopify.py`）。
订单、客户、退款在本地按同一 schema 生成（`data/generate.py`，seed=42，约 2,000 单、3,000 个注册客户），**不写入真实店铺**，
并故意埋了脏数据：测试单、重复提交、部分退款、零元赠品行、USD/GBP 订单、UTC 与马德里跨天、游客下单、已归档商品、取消单。

> Data exported from a Shopify dev store (lumi-es-test) via Admin GraphQL API; orders simulated locally in DuckDB using the same schema, with dirty-data traps intentionally injected.

数据窗口 2026-09-01 至 2026-11-15，“今天”冻结为 2026-11-15。

## 评测

30 道题（中文 22、英文 5、西语 3），分 9 类：基础聚合、指标口径、时间趋势、join 行爆炸、脏数据陷阱、应澄清、不应澄清、无法回答、多轮追问。

| 指标 | 含义 | 第一次完整评测 | 当前 |
|---|---|---|---|
| L1 | SQL 可执行 | 100% | **100%** |
| L2 | 结果与 gold SQL 一致（忽略行序列名，容差 0.5%） | 80.8% | **100%** |
| L3 | 结论无编造数字（程序判定） | 约 85% | **100%** |
| 行为 | 该反问的反问、该拒答的不给数字 | 25% | **100%** |
| 检索 recall@3 | 应召回的指标/表在前 3 名 | 约 68% | **87.0%** |
| 成本 | 每题平均耗时 / token | 7.4 秒 / 约 1.35 万 | 4.1 秒 / 约 9,000 |

模型 deepseek-chat，30 题 × 3 次，结果文件 `evals/results/20261128-2133_deepseek-chat.json`（第一次评测在 `evals/results/history/`）。

从第一次到现在改了什么：
- **评分脚本误判**（大部分扣分来自这里）：“1–7 November”“30L 背包”里的数字被当成编造；“2026-09”和“2026-09-01”被当成不同月份。修完后又加了按行核对，防止“每列的值都对、但配错了行”也判对。
- **Agent 真问题**：含糊问题不反问、直接给数。加强提示词后，应澄清类 9/9。
- **检索**：71% → 87%。例子多了以后会把口径定义挤出前 3 名，所以改成定义和例子分开占名额，并让例子通过 `uses` 链接带出它依赖的口径。离线消融：链接贡献约 +13 个点，示例从 12 条加到 29 条约 +4 个点（`python -m evals.retrieval_eval`）。

> 说明：30 道题是我自己写的，开发中也按失败情况修过评分脚本，所以 100% 说明它是一套能防退化的回归测试，不代表在陌生问题上也能 100%。

### 留出测试

另写了 11 道开发时没见过的新题（`evals/holdout.yaml`，中 7 / 英 3 / 西 1，含 1 道应反问、1 道应拒答）。写题前先冻结 Agent，只跑、不调；标准答案已人工审核。

| 指标 | 30 道开发题 | 11 道留出题 |
|---|---|---|
| L1 SQL 可执行 | 100% | 100% |
| L2 结果正确 | 100% | **88.9%** |
| L3 无编造数字 | 100% | 100% |
| 行为（反问 / 拒答） | 100% | 100% |
| 检索 recall@3 | 87.0% | **76.7%** |

结果文件 `evals/results/20261128-2139_deepseek-chat_holdout.json`。

- 检索在新题上掉了约 10 个点，说明调检索时对开发题有一定过拟合。
- 唯一扣分的是 X07（10 月净销售额里西班牙占比）。56.81% 这个数是对的，但 Agent 返回的是整张国家表，评分脚本没法和单个数字比对。
- X07 还暴露了一个真问题：3 次里有 2 次，结论里出现了“wait, that's Mexico…”这样的自我纠正，还把墨西哥的数字说成了总额。单元格引用只能保证数字有真实来源，保证不了“引用对了、但说错了意思”。这是下一步要补的（例如再加一层让模型核对每个引用对应的列名和语义）。

每题跑 3 次取平均。消融（关掉检索 / 合理性检查 / 引用校验）用 `--no-retrieval` 等开关。

> **这些数字对应哪个版本**：上面两张表都是 2026-11-28 的代码跑出来的。11-29 起 `final_answer` 在默认路径里多了一层语义校验（`agent/stream_verify.py`，针对 X07），默认行为变了，新版本**还没有重跑评测**。
> 下面几节的流式、父子分块、Skills、长期记忆、HTTP 服务都是可选开关，默认关闭，评测数字不包含它们。

## 运行

```bash
pip install -r requirements.txt
cp .env.example .env            # 填 LLM_API_KEY
python -m data.generate         # 生成 data/shop.duckdb
python cli.py                   # 交互模式；python cli.py --trace "10 月净销售额是多少？"
python cli.py --stream "10 月净销售额是多少？"   # 流式模式：工具开始/结束边跑边打印
python -m pytest -q             # 单元测试，不需要 API key
python -m evals.run_evals --runs 3
```

## 流式与异步（`core/loop.py: arun / arun_stream`，`core/llm.py: achat / achat_stream`）

同步 `run()` 原样保留，评测继续走它；新路径是异步的，解决“跑完才给结果、工具串行等、一个工具卡死整轮”三个问题：

- **流式事件**：`ask_stream()` 边跑边 yield `tool_start` / `tool_end` / `llm_text` / `done`，CLI `--stream` 直接打印，将来 HTTP 服务可以转成 SSE 推给前端。OpenAI 兼容模型有原生 token 流（`achat_stream`，SSE 解析见 `parse_sse_chunk`）；同步模型则没有 `llm_text`，只有步骤事件。
- **并行工具调用**：同一轮模型一次要调多个非终止工具时用 `asyncio.gather` 并行跑；终止工具（`final_answer` / `ask_clarification`）仍按原顺序串行，第一个 terminal 结果即结束，和同步版一致。
- **单个工具超时**：默认 30 秒，超时即取消，把“超时”当成一条工具结果交还给模型决定重试还是如实放弃，而不是整轮崩掉；同步工具函数用 `asyncio.to_thread` 跑，不阻塞事件循环。

## 父子分块 + pgvector（`agent/chunking.py`，`agent/pgvector_store.py`）

长文档（`knowledge/long_docs/`，如店铺退货政策）按父块约 800 字、子块约 200 字切：
子块用来召回（关键词不被整段稀释），父块交给模型（例外条款和前提条件都在同一段里）。
`Retriever.search_docs()` 按子块 BM25 打分、按父块去重、返回整段父块文本。
开启方式：`python cli.py --long-docs "定制商品能退吗？"`，对应工具 `retrieve_long_doc`；
默认关闭，不影响现有评测。向量后端可选 Postgres + pgvector：
子块向量存 `doc_chunks` 表，结构化过滤（`source`）走 B-tree 索引，
向量近似最近邻走 HNSW 索引（`vector_cosine_ops`，m=16），查库用 `<=>` 余弦距离；
配 `PG_DSN` 后用 `PgVectorStore.connect()`，不配则默认走内存 DuckDB + BM25。

## Skills + 长期记忆（`agent/skills.py`，`agent/memory.py`）

- **Skills**：`skills/<名字>/SKILL.md`，头部是 frontmatter（name / description / allowed-tools），
  下面是触发条件、工作流、禁区。平时系统提示里只贴一行清单，模型判断相关才调 `load_skill` 读全文——
  Skill 和 system prompt 的区别就在这：前者按需加载，后者常驻。
  现有 3 个：`metric-lookup`（查口径再写 SQL）、`dirty-data-check`（交付数字前的脏数据清单）、
  `policy-answer`（政策问题先读长文档）。开启：`python cli.py --skills …`。
- **长期记忆**：三层。工作记忆是当前轮次的 history；情景记忆是每轮一句话摘要（本地 JSON，上限 50 条）；
  语义记忆只存用户明确说过的话（规则 / 偏好 / 纠正），规则式抽取，不用 LLM 猜。
  冲突规则：用户最新明确纠正 > 旧记忆，旧的标记 superseded 保留可审计；回答时以新为准。
  开启：`python cli.py --memory …`，记忆存 `data/memory.json`（不进 git）；`--skills --memory` 可以一起开。

## HTTP 服务（`server/`，细则见 `docs/concurrency.md`）

```bash
python -m uvicorn server.app:app --host 0.0.0.0 --port 8000
```

端点：`GET /health`、`POST /ask`（同步）、`POST /ask/stream`（SSE 流式）、
`POST /ask/job`（入队返回 job_id，202）+ `GET /jobs/{job_id}`（轮询）。
并发设计：每次请求现建一个 Agent（无状态，可水平扩展）；信号量限流（默认同时 4 轮，
`/ask` 等名额 10 秒拿不到返回 503）；队列满了返回 429 + `Retry-After`（背压）；
每 IP 每分钟 60 次 POST；单个工具 30 秒、单个任务 180 秒超时。
任务队列和限流目前是内存版，上云换 Redis 时只换 `server/queue.py` / `server/rate_limit.py`，接口不变。

## 实时校验（`agent/stream_verify.py`）

`claims.verify()` 只查引用存在不存在、数字有没有来源，查不出“数对、意思错”
（留出集 X07：56.81% 这个数是对的，但结论把它说成了另一行的数）。
这一层是规则式语义检查，不调模型：引用指向的行和句子里写的维度对不上、
句子说的指标和引用那一列不是同一个、把某一行说成“总/合计”、结论里出现
自我纠正（wait / 让我重新）。检查分两处跑：流式时，`final_answer` 的参数文本
边流边喂 `StreamVerifier`，引用一完整就查，一发现问题就以 `verify_warning`
事件推出去（CLI `--stream` 会当场打印）；事后，`Session.final_answer` 也跑
同一套检查，不过就退回模型重写。保守原则：证据不足不拦，句子同时提了引用
那一列自己的关键词就不判——宁可漏拦，不要误拦。

## Harness 架构（细则见 `docs/harness.md`）

模型只决定“下一步调哪个工具”，其余由程序接管，分六层：入口（CLI / FastAPI，限流
+ 队列）→ 规划（`DataAgent` 拼系统提示）→ 执行（`core/loop.py` 手写循环，最多 12 步，
终止工具串行、其余并行、单工具超时 30 秒）→ 工具（`Session.tools()`，7 个核心 + 2 个按需）
→ 数据（只读 DuckDB + BM25 / 向量检索）→ 模型（OpenAI 兼容，SSE 流式）。横切三件套：
护栏（`sql_guard`、`sanity`、`claims.verify`、`stream_verify`）、状态（`Session`、`history`、
`MemoryStore`）、可观测（`Trace`、`--steps`）。架构图见 `docs/harness.md`（Mermaid 版；PNG 可用 `docs/harness_fig.py` 本地生成）。

## 目录

```
core/      模型适配层（httpx）、手写循环、轨迹记录
agent/     工具、检索、合理性检查、引用校验、画图、提示词
server/    HTTP 服务（FastAPI）
docs/      并发、Harness 架构等说明文档
data/      schema、本地数据生成、Shopify 商品导出
metrics/   8 个指标定义
knowledge/ 表说明 + 问题→SQL 例子（RAG 知识库）
evals/     30 道题、比对、评测脚本
tests/     单元测试
```
