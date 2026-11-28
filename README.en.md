# ShopLens — an analytics agent that says "I'm not sure"

[中文](README.md)

Ask a question about a Shopify store in English, Chinese or Spanish. ShopLens retrieves metric definitions and
table docs, writes SQL, runs it on DuckDB, fixes its own mistakes, draws a chart and answers — and **every number
in the answer is a reference to a query-result cell**, so the agent cannot state a number it did not compute.

Hand-written tool loop; no LangChain/LangGraph and no vendor SDKs (raw httpx; OpenAI-compatible or Anthropic models).

> Status (2026-11-28): runnable skeleton, unit tests pass, smoke-tested with DeepSeek. Eval numbers will be published after the gold SQL is reviewed by hand.

**Design**
- **RAG before SQL** — hand-written BM25 + optional embeddings fused with RRF, vectors stored in DuckDB (no vector DB for ~70 chunks); knowledge base = metric YAML, table docs, verified question→SQL examples.
- **Metric layer** — 8 metrics with explicit definitions (`metrics/*.yaml`).
- **Cell-level citations** — `{{cell:q2.r0.net_sales_eur}}`; uncited numbers are bounced back (max 2 rewrites).
- **Sanity checks** — empty results, join row-explosion, values larger than the whole store, out-of-range rates/dates, raw tables without test-order or FX handling.
- **Clarifying questions** for ambiguous requests; read-only SQL guard with timeout and row cap.

**Data** — exported from a Shopify dev store (lumi-es-test) via Admin GraphQL API; orders simulated locally in DuckDB using the same schema, with dirty-data traps intentionally injected (test orders, duplicate submissions, partial refunds, €0 gift lines, USD/GBP orders, UTC vs Madrid day boundaries, guest checkouts, archived product, cancellations).

**Eval** — 30 cases (22 zh / 5 en / 3 es) in 9 categories; L1 executable / L2 result matches gold / L3 no fabricated numbers, plus behaviour accuracy, retrieval recall@3, ablations. Results: [X].

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
