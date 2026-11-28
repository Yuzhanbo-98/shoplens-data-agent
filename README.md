# ShopLens：会说“我不确定”的电商数据分析 Agent

[English](README.en.md)

店主用中文、英文或西班牙语提问，ShopLens 先检索指标定义和表说明，再写 SQL、在 DuckDB 上运行、发现问题自己改、画图，
最后给出结论。**结论里每个数字都是对某个查询结果单元格的引用**，没有来源的数字会被程序拦下。

手写 agent 循环，不用 LangChain / LangGraph，也不用任何厂商 SDK：模型调用只用 httpx，
OpenAI 兼容接口（DeepSeek、通义等）和 Anthropic 都能换。模型适配层与 [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent) 同源。

> 状态（2026-11-28）：骨架可运行，单元测试通过，用 DeepSeek 冒烟跑通；30 道题的 gold SQL 已人工审核。正式评测数字跑完后发布，下表暂为 [X]。

## 它和普通 Text-to-SQL 的区别

| | 怎么做 | 代码 |
|---|---|---|
| RAG 检索 | 写 SQL 前检索指标定义、表说明、已验证的问题→SQL 例子。手写 BM25 + 可选向量检索，RRF 融合；向量存在 DuckDB 里，不需要向量库 | `agent/retrieval.py` |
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

| 指标 | 含义 | 结果 |
|---|---|---|
| L1 | SQL 可执行 | [X]% |
| L2 | 结果与 gold SQL 一致（忽略行序列名，容差 0.5%） | [X]% |
| L3 | 结论无编造数字（程序判定） | [X]% |
| 行为 | 该反问的反问、该拒答的不给数字 | [X]% |
| 检索 recall@3 | 应召回的指标/表在前 3 名 | [X]% |

每题跑 3 次取平均。消融（关掉检索 / 合理性检查 / 引用校验）用 `--no-retrieval` 等开关。

## 运行

```bash
pip install -r requirements.txt
cp .env.example .env            # 填 LLM_API_KEY
python -m data.generate         # 生成 data/shop.duckdb
python cli.py                   # 交互模式；python cli.py --trace "10 月净销售额是多少？"
python -m pytest -q             # 单元测试，不需要 API key
python -m evals.run_evals --runs 3
```

## 目录

```
core/      模型适配层（httpx）、手写循环、轨迹记录
agent/     工具、检索、合理性检查、引用校验、画图、提示词
data/      schema、本地数据生成、Shopify 商品导出
metrics/   8 个指标定义
knowledge/ 表说明 + 问题→SQL 例子（RAG 知识库）
evals/     30 道题、比对、评测脚本
tests/     单元测试
```
