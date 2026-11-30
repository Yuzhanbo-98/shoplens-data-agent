"""流式实时校验的测试：X07 那类“数对、意思错”要在流式中途就被拦住。"""
import asyncio
import json

from agent.agent import Flags, build
from agent.db import QueryResult
from agent.stream_verify import StreamVerifier, check_text
from core.config import Config
from core.llm import LLMResponse, ToolCall
from tests.fakes import ScriptedLLM


def country_results():
    return {"q1": QueryResult("q1", "", ["country", "net_sales_eur", "share"],
                              [["Spain", 50000.0, 0.5681], ["Mexico", 30000.0, 0.3409]], 2, False)}


def kinds(issues):
    return [i["kind"] for i in issues]


def test_wrong_dimension_in_sentence():
    # X07 的原型：引用指向西班牙行，句子写的却是墨西哥
    issues = check_text("墨西哥的占比为 {{cell:q1.r0.share|pct}}。", country_results())
    assert "wrong_dimension" in kinds(issues)


def test_correct_dimension_is_ok():
    assert check_text("西班牙的占比为 {{cell:q1.r0.share|pct}}。", country_results()) == []


def test_question_anchored_dimension():
    # 句子没点名，但问题问的是西班牙，引用却指向墨西哥行
    issues = check_text("占比为 {{cell:q1.r1.share|pct}}。", country_results(),
                        "西班牙 10 月净销售额占比是多少？")
    assert "wrong_dimension" in kinds(issues)
    # 问墨西哥时引用墨西哥行就是对的
    assert check_text("占比为 {{cell:q1.r1.share|pct}}。", country_results(),
                      "墨西哥 10 月净销售额占比是多少？") == []


def test_wrong_metric_and_own_keyword_saves_it():
    issues = check_text("退款率是 {{cell:q1.r0.net_sales_eur}}。", country_results())
    assert "wrong_metric" in kinds(issues)
    # 句子同时提了引用那一列自己的关键词（占比），就不判
    assert check_text("西班牙净销售额占比为 {{cell:q1.r0.share|pct}}。", country_results()) == []


def test_described_as_total():
    issues = check_text("10 月总净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。", country_results())
    assert "described_as_total" in kinds(issues)
    # 占比列说“占总净销售额的”不算——占比本来就是对总数的份额
    assert check_text("西班牙占总净销售额的 {{cell:q1.r0.share|pct}}。", country_results()) == []


def test_summary_phrases_are_not_totals():
    # “总的来说 / 总结 / 整体来看”是话术，不是把这一行说成总数，不能退回
    for text in ("总的来说，西班牙净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。",
                 "总结：西班牙净销售额 {{cell:q1.r0.net_sales_eur}} 欧元。",
                 "整体来看，西班牙净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。"):
        assert "described_as_total" not in kinds(check_text(text, country_results())), text
    # 话术之外真的说了“总”，仍然要拦
    issues = check_text("总的来说，10 月总净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。", country_results())
    assert "described_as_total" in kinds(issues)


def test_self_correction_flagged():
    issues = check_text("wait, that's Mexico… 西班牙的占比为 {{cell:q1.r0.share|pct}}。",
                        country_results())
    assert "self_correction" in kinds(issues)
    assert "wrong_dimension" not in kinds(issues)  # 句子里同时写了西班牙，不误判维度


def test_stream_verifier_reports_only_when_ref_complete():
    v = StreamVerifier("西班牙占比是多少？")
    assert v.feed("墨西哥的占比为 {{cell:q1.r0.sh", country_results()) == []  # 引用还没完整
    new = v.feed("are|pct}}。", country_results())
    assert kinds(new) == ["wrong_dimension"]
    assert v.feed("墨西哥的占比为 {{cell:q1.r0.share|pct}}。", country_results()) == []  # 去重


def test_final_answer_rejects_semantic_mismatch(db_path):
    a = build(Config(db_path=db_path), llm=ScriptedLLM([]))
    a.session.results["q1"] = country_results()["q1"]
    a.session.question = "西班牙占比是多少？"
    bad = a.session.final_answer("墨西哥的占比为 {{cell:q1.r0.share|pct}}。")
    assert not bad.terminal and "对不上" in bad.content
    assert a.session.rewrites == 1
    good = a.session.final_answer("西班牙的占比为 {{cell:q1.r0.share|pct}}。")
    assert good.terminal and good.payload["status"] == "answered"
    assert good.payload["verdict"]["semantic_issues"] == []


def test_ask_stream_emits_verify_warning_before_done(db_path):
    """流式假模型：先跑 SQL，再流式吐 final_answer 的参数（引用错行）。"""
    sql = "SELECT country, SUM(net_eur) AS net_sales_eur FROM v_lines_net GROUP BY country"

    class FakeStreamLLM:
        def __init__(self):
            self.n = 0

        async def achat(self, messages, tools):
            resp = None
            async for ev in self.achat_stream(messages, tools):
                if ev["type"] == "done":
                    resp = ev["response"]
            return resp

        async def achat_stream(self, messages, tools):
            self.n += 1
            if self.n == 1:
                yield {"type": "done", "response": LLMResponse(text="", tool_calls=[
                    ToolCall(id="c1", name="run_sql", arguments={"sql": sql})])}
                return
            if self.n == 2:
                bad = json.dumps({"text": "墨西哥的占比为 {{cell:q1.r0.share|pct}}。",
                                  "metric_ids": []}, ensure_ascii=False)
                yield {"type": "tool_arg_delta", "name": "final_answer", "text": bad[:20]}
                yield {"type": "tool_arg_delta", "name": "final_answer", "text": bad[20:]}
                yield {"type": "done", "response": LLMResponse(text="", tool_calls=[
                    ToolCall(id="c2", name="final_answer",
                             arguments={"text": "墨西哥的占比为 {{cell:q1.r0.share|pct}}。"})])}
                return
            # 第三轮：模型被退回后重写，用对的行
            yield {"type": "done", "response": LLMResponse(text="", tool_calls=[
                ToolCall(id="c3", name="final_answer",
                         arguments={"text": "西班牙的占比为 {{cell:q1.r0.share|pct}}。"})])}

    a = build(Config(db_path=db_path), llm=FakeStreamLLM(), flags=Flags())
    # 手动给 session 准备 q1（流式假模型跑的 SQL 是 GROUP BY country，真跑也行，
    # 但为了测试稳定，直接注入和 check_text 一致的两行结果）
    orig_run_sql = a.session.run_sql

    def run_sql_patched(sql, purpose=""):
        r = orig_run_sql(sql, purpose)
        a.session.results["q1"] = country_results()["q1"]
        return r

    a.session.run_sql = run_sql_patched
    events = []

    async def collect():
        async for ev in a.ask_stream("西班牙占比是多少？"):
            events.append(ev)

    asyncio.run(collect())
    warnings = [e for e in events if e["type"] == "verify_warning"]
    assert warnings and warnings[0]["issue"]["kind"] == "wrong_dimension"
    # 警告在 done 之前就到（实时），不是最后才补
    assert events.index(warnings[0]) < len(events) - 1
    assert events[-1]["type"] == "done" and events[-1]["status"] == "answered"
