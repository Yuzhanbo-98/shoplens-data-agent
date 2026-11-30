# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**A data-analysis agent for [Shopify](https://www.shopify.com) stores that says "I'm not sure" instead of making numbers up: every figure in its answers is cited.**

> 30 dev questions: executable SQL, correct results and no fabricated numbers all at **100%**; 11 held-out questions: **88.9%** correct results, **100%** no fabricated numbers (2026-11-28 version, deepseek-chat).

> Sister project: [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent), the customer-service agent for the same store's Spanish-speaking shoppers.

Ask a question about a Shopify store in English, Chinese or Spanish. ShopLens retrieves metric definitions and
table docs, writes SQL, runs it on DuckDB, fixes its own mistakes, draws a chart and answers — and **every number
in the answer is a reference to a query-result cell**, so the agent cannot state a number it did not compute.

Hand-written tool loop; no LangChain/LangGraph and no vendor SDKs (raw httpx; OpenAI-compatible or Anthropic models).

> Status (2026-11-30): CLI and HTTP service work, 80+ unit tests pass (`python -m pytest -q`, no API key); all 30 gold answers and 29 example SQLs reviewed by hand; full DeepSeek eval below.

**Demo video (1:45)**

[![ShopLens demo video](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

Click to play ([download mp4](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)). Chinese voiceover with burned-in Chinese and English subtitles; separate subtitle files: [English](docs/demo/shoplens-demo.en.srt) / [中文](docs/demo/shoplens-demo.zh.srt). It shows a plain question (October net sales), a vague one (the agent asks back) and a trap (summing the raw orders table, where it flags test orders, cancellations and unconverted USD/GBP orders), then the eval results. The terminal is a replay of real runs; reproduce with `python cli.py --steps "<question>"`.

**Design**
- **RAG before SQL** — hand-written BM25 + optional embeddings fused with RRF, vectors stored in DuckDB (no vector DB for 54 chunks); examples carry `uses` links that pull in the metric definitions they rely on; knowledge base = metric YAML, table docs, verified question→SQL examples.
- **Metric layer** — 8 metrics with explicit definitions (`metrics/*.yaml`).
- **Cell-level citations** — `{{cell:q2.r0.net_sales_eur}}`; uncited numbers are bounced back (max 2 rewrites).
- **Sanity checks** — empty results, join row-explosion, values larger than the whole store, out-of-range rates/dates, raw tables without test-order or FX handling.
- **Clarifying questions** for ambiguous requests; read-only SQL guard with timeout and row cap.

**Data** — exported from a Shopify dev store (lumi-es-test) via Admin GraphQL API; orders simulated locally in DuckDB using the same schema, with dirty-data traps intentionally injected (test orders, duplicate submissions, partial refunds, €0 gift lines, USD/GBP orders, UTC vs Madrid day boundaries, guest checkouts, archived product, cancellations).

**Eval** — 30 cases (22 zh / 5 en / 3 es) in 9 categories; L1 executable / L2 result matches gold / L3 no fabricated numbers, plus behaviour accuracy, retrieval recall@3, ablations.

| | first full run | now |
|---|---|---|
| L1 SQL executes | 100% | **100%** |
| L2 result matches gold | 80.8% | **100%** |
| L3 no fabricated numbers | ~85% | **100%** |
| Clarify / refuse correctly | 25% | **100%** |
| Retrieval recall@3 | ~68% | **87.0%** |
| Avg time / tokens per case | 7.4 s / ~13.5k | 4.1 s / ~9k |

deepseek-chat, 30 cases × 3 runs (`evals/results/20261128-2133_deepseek-chat.json`). Most early failures were grader false positives (date ranges, numbers in product names, month-key formats); the real agent fix was asking instead of guessing on vague questions. Retrieval went from 71% to 87% mainly by giving definitions and examples separate slots and linking examples to their definitions (+13 pt in an offline ablation; growing examples 12 → 29 added ~4 pt).

Caveat: I wrote the 30 cases and fixed the grader during development, so 100% means a passing regression suite, not 100% on unseen questions.

**Held-out set** — 11 new questions (`evals/holdout.yaml`; 7 zh / 3 en / 1 es, incl. one clarify and one refuse) written after freezing the agent, run once, not tuned on, gold answers reviewed by hand: L1 100%, **L2 88.9%**, L3 100%, behaviour 100%, **recall@3 76.7%** (vs 87.0% on the dev set, i.e. some retrieval overfitting). The one L2 miss (X07, Spain's share of October net sales) had the right number, 56.81%, but returned a per-country table the grader could not match. It also exposed a real gap: in 2 of 3 runs the answer contained "wait, that's Mexico…" and labelled Mexico's cell as the total. Cell citations guarantee every number exists in a result, not that it is described correctly; checking each citation's meaning is next.

**Which version these numbers describe:** both tables come from the 2026-11-28 code. Since 11-29, `final_answer` also runs a rule-based semantic check on citations (`agent/stream_verify.py`, aimed at X07), which changes default behaviour; the evals have **not been rerun** on that version yet. Streaming, parent-child chunking, Skills, long-term memory and the HTTP service are opt-in and off by default, so the numbers above do not cover them.

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
