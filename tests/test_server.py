"""HTTP 服务的测试：不发真实网络请求，模型是 ScriptedLLM。"""
import asyncio
import json
import time

from fastapi.testclient import TestClient

from agent.agent import Flags, build
from core.config import Config
from server.app import create_app
from server.config import ServerSettings
from tests.fakes import ScriptedLLM

SQL = ("SELECT ROUND(SUM(net_eur), 2) AS net_sales_eur FROM v_lines_net "
       "WHERE order_date_local >= DATE '2026-10-01' AND order_date_local < DATE '2026-11-01'")


def make_app(db_path, script=None, settings=None):
    def factory():
        return build(Config(db_path=db_path), llm=ScriptedLLM(script or [
            ("run_sql", {"sql": SQL}),
            ("final_answer", {"text": "10 月净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。",
                             "metric_ids": ["net_sales"]}),
        ]))
    return create_app(agent_factory=factory, settings=settings or ServerSettings())


def test_health_and_ask(db_path):
    with TestClient(make_app(db_path)) as client:
        assert client.get("/health").json()["status"] == "ok"
        r = client.post("/ask", json={"question": "10 月净销售额是多少？"})
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "answered"
        assert "net_sales" in body["metric_ids"]
        assert "欧元" in body["text"]


def test_ask_stream_is_sse(db_path):
    with TestClient(make_app(db_path)) as client:
        with client.stream("POST", "/ask/stream", json={"question": "10 月净销售额是多少？"}) as r:
            assert r.status_code == 200
            assert "text/event-stream" in r.headers["content-type"]
            events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    kinds = [e["type"] for e in events]
    assert "tool_start" in kinds and "tool_end" in kinds and kinds[-1] == "done"
    assert events[-1]["status"] == "answered"
    assert "欧元" in events[-1]["payload"]["text"]


def test_job_submit_and_poll(db_path):
    with TestClient(make_app(db_path)) as client:
        r = client.post("/ask/job", json={"question": "10 月净销售额是多少？"})
        assert r.status_code == 202
        job_id = r.json()["job_id"]
        for _ in range(50):
            got = client.get(f"/jobs/{job_id}").json()
            if got["status"] == "done":
                break
            time.sleep(0.1)
        assert got["status"] == "done"
        assert got["result"]["status"] == "answered"
        assert client.get("/jobs/不存在").status_code == 404


def test_queue_full_returns_429(db_path):
    """队列只有 1 个位置、1 个 worker，先占满它，再提交就应 429。"""
    class SlowAgent:
        async def aask(self, question, tool_timeout=30.0):
            await asyncio.sleep(1.0)
            from core.loop import LoopResult
            from core.trace import Trace
            return LoopResult(status="answered", payload={"text": "慢完了"},
                              trace=Trace(question=question), history=[])

        async def ask_stream(self, question, tool_timeout=30.0):
            yield {"type": "done", "result": await self.aask(question)}

    settings = ServerSettings(max_concurrent_runs=1, max_queue=1, job_timeout_s=10)
    app = create_app(agent_factory=SlowAgent, settings=settings)
    with TestClient(app) as client:
        assert client.post("/ask/job", json={"question": "一"}).status_code == 202
        assert client.post("/ask/job", json={"question": "二"}).status_code == 202  # 排队第 1 个
        r = client.post("/ask/job", json={"question": "三"})
        assert r.status_code == 429
        assert "Retry-After" in r.headers


def test_rate_limit_returns_429(db_path):
    settings = ServerSettings(rate_limit_per_min=2)
    with TestClient(make_app(db_path, settings=settings)) as client:
        assert client.post("/ask", json={"question": "10 月净销售额是多少？"}).status_code == 200
        assert client.post("/ask", json={"question": "10 月净销售额是多少？"}).status_code == 200
        r = client.post("/ask", json={"question": "10 月净销售额是多少？"})
        assert r.status_code == 429


def test_ask_stream_events_are_live_not_batched(db_path):
    """流式事件应在 done 之前就到（tool_start 先于 done），不是最后一次性给。"""
    with TestClient(make_app(db_path)) as client:
        with client.stream("POST", "/ask/stream", json={"question": "10 月净销售额是多少？"}) as r:
            first = next(line for line in r.iter_lines() if line.startswith("data: "))
    assert json.loads(first[6:])["type"] == "tool_start"
