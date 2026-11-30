"""从环境变量（和可选的 .env 文件）读取配置，不依赖第三方配置库。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


@dataclass
class Config:
    llm_provider: str = "openai"          # openai（任何 OpenAI 兼容接口）| anthropic
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    embed_base_url: str = ""              # 留空 = 只用 BM25
    embed_api_key: str = ""
    embed_model: str = "BAAI/bge-m3"
    db_path: str = str(ROOT / "data" / "shop.duckdb")
    max_steps: int = 12
    max_sql_retries: int = 3
    max_rewrites: int = 2
    pg_dsn: str = ""               # 留空 = 不用 Postgres；配好后子块向量可存 pgvector（见 agent/pgvector_store.py）
    pg_dim: int = 1024             # BAAI/bge-m3 的向量维度
    memory_path: str = str(ROOT / "data" / "memory.json")  # 长期记忆本地文件；不进 git

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv(ROOT / ".env")
        c = cls()
        env = os.environ.get
        c.llm_provider = env("LLM_PROVIDER", c.llm_provider).lower()
        c.llm_base_url = env("LLM_BASE_URL", c.llm_base_url).rstrip("/")
        c.llm_api_key = env("LLM_API_KEY", c.llm_api_key)
        c.llm_model = env("LLM_MODEL", c.llm_model)
        c.embed_base_url = env("EMBED_BASE_URL", c.embed_base_url).rstrip("/")
        c.embed_api_key = env("EMBED_API_KEY", c.embed_api_key)
        c.embed_model = env("EMBED_MODEL", c.embed_model)
        c.db_path = env("DB_PATH", c.db_path)
        c.max_steps = int(env("MAX_STEPS", str(c.max_steps)))
        c.pg_dsn = env("PG_DSN", c.pg_dsn)
        c.pg_dim = int(env("PG_DIM", str(c.pg_dim)))
        c.memory_path = env("MEMORY_PATH", c.memory_path)
        return c
