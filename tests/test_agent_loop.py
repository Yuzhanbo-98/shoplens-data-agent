from agent.agent import Flags, build
from core.config import Config
from tests.fakes import ScriptedLLM

SQL = ("SELECT ROUND(SUM(net_eur), 2) AS net_sales_eur FROM v_lines_net "
       "WHERE order_date_local >= DATE '2026-10-01' AND order_date_local < DATE '2026-11-01'")


def agent_with(script, db_path, **flags):
    cfg = Config(db_path=db_path)
    llm = ScriptedLLM(script)
    return build(cfg, llm=llm, flags=Flags(**flags)), llm


def test_bare_number_is_bounced_then_cited_answer_passes(db_path):
    a, llm = agent_with([
        ("retrieve_context", {"query": "净销售额"}),
        ("run_sql", {"sql": SQL, "purpose": "10 月净销售额"}),
        ("final_answer", {"text": "10 月净销售额约 79810 欧元。"}),  # 裸数字，应被退回
        ("final_answer", {"text": "10 月净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。", "metric_ids": ["net_sales"]}),
    ], db_path)
    res = a.ask("10 月净销售额是多少？")
    assert res.status == "answered"
    expected = a.session.db.scalar(SQL)
    assert f"{expected:,.2f}" in res.payload["text"]
    assert "没有通过引用校验" in llm.calls[3]["messages"][-1]["content"]


def test_gives_up_after_two_rewrites(db_path):
    bad = ("final_answer", {"text": "大约 80000 欧元。"})
    a, _ = agent_with([("run_sql", {"sql": SQL}), bad, bad, bad], db_path)
    res = a.ask("10 月净销售额是多少？")
    assert res.status == "gave_up" and "80000" not in res.payload["text"]


def test_sql_error_is_returned_to_model_and_retry_works(db_path):
    a, llm = agent_with([
        ("run_sql", {"sql": "SELECT SUM(net) FROM v_lines_net"}),
        ("run_sql", {"sql": SQL}),
        ("final_answer", {"text": "{{cell:q1.r0.net_sales_eur}}"}),
    ], db_path)
    res = a.ask("10 月净销售额？")
    assert res.status == "answered"
    assert "SQL 报错" in llm.calls[1]["messages"][-1]["content"]


def test_clarification_ends_turn_and_multi_turn_keeps_history(db_path):
    a, llm = agent_with([
        ("ask_clarification", {"question": "“最近”指多久？", "options": ["最近 7 天", "本月"]}),
        ("run_sql", {"sql": SQL}),
        ("final_answer", {"text": "{{cell:q1.r0.net_sales_eur}}"}),
    ], db_path)
    assert a.ask("最近卖得怎么样？").status == "clarify"
    assert a.ask("本月").status == "answered"
    assert any(m.get("content") == "最近卖得怎么样？" for m in llm.calls[-1]["messages"])


def test_retrieval_flag_removes_tool(db_path):
    a, llm = agent_with([("final_answer", {"text": "数据里没有广告花费。"})], db_path, retrieval=False)
    a.ask("Which ad channel has the highest ROI?")
    assert "retrieve_context" not in [t["name"] for t in llm.calls[0]["tools"]]
