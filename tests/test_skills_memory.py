"""Skills + 长期记忆的测试：都不需要真实模型。"""
from agent.agent import Flags, build
from agent.memory import MemoryStore, extract_facts
from agent.skills import format_inventory, load_skills
from core.config import Config
from tests.fakes import ScriptedLLM


def test_skills_load_and_inventory():
    skills = load_skills()
    assert {"metric-lookup", "dirty-data-check", "policy-answer"} <= set(skills)
    assert skills["metric-lookup"].allowed_tools == ["retrieve_context", "run_sql", "final_answer"]
    assert "先调 `retrieve_context`" in skills["metric-lookup"].body
    inv = format_inventory(skills)
    assert "metric-lookup" in inv and "先调 `retrieve_context`" not in inv  # 清单只贴名字和描述，不贴正文
    assert len(inv) < len("".join(s.body for s in skills.values()))
    assert format_inventory({}) == ""


def test_load_skill_tool_roundtrip(db_path):
    a = build(Config(db_path=db_path), llm=ScriptedLLM([]), flags=Flags(skills=True))
    assert "load_skill" in [t.name for t in a.session.tools()]
    res = a.session.load_skill("dirty-data-check")
    assert "测试单" in res.content and "run_sql" in res.content
    assert "没有这个 Skill" in a.session.load_skill("不存在").content
    b = build(Config(db_path=db_path), llm=ScriptedLLM([]))
    assert "load_skill" not in [t.name for t in b.session.tools()]


def test_skill_used_in_a_turn(db_path):
    a = build(Config(db_path=db_path), llm=ScriptedLLM([
        ("load_skill", {"name": "metric-lookup"}),
        ("final_answer", {"text": "数据里没有广告花费。"}),
    ]), flags=Flags(skills=True))
    res = a.ask("10 月净销售额是多少？")
    assert res.status == "answered"
    # 模型第一步调了 load_skill：Skill 清单确实拼进了系统提示
    assert "metric-lookup" in a.llm.calls[0]["messages"][0]["content"]


def test_extract_facts_only_explicit_statements():
    f = extract_facts("以后都按净销售额算，不要用 GMV")[0]
    assert f.kind == "rule" and f.topic == "口径·算"  # 规则按“框”定 topic，不是按值
    assert extract_facts("我喜欢看柱状图")[0].kind == "preference"
    assert extract_facts("不对，复购率应该按注册客户算")[0].kind == "correction"
    assert extract_facts("记住：我每周一看报表")[0].kind == "preference"
    assert extract_facts("10 月净销售额是多少？") == []  # 普通问题不进长期记忆
    assert extract_facts("最近卖得怎么样？") == []


def test_correction_supersedes_old_fact(tmp_path):
    store = MemoryStore(path=tmp_path / "m.json")
    old = store.remember(extract_facts("以后都按净销售额算")[0])
    assert old.status == "active"
    new = store.remember(extract_facts("不对，以后都按 GMV 算")[0])
    assert new.supersedes == old.id
    assert old.status == "superseded"
    assert [f.topic for f in store.active_facts()] == [new.topic]
    # 持久化后 superseded 链还在
    reloaded = MemoryStore.load(tmp_path / "m.json")
    assert reloaded.facts[0].status == "superseded"
    assert reloaded.facts[1].supersedes == old.id


def test_recall_ranks_by_overlap_and_ignores_irrelevant(tmp_path):
    store = MemoryStore(path=tmp_path / "m.json")
    store.remember(extract_facts("以后都按净销售额算")[0])
    store.remember(extract_facts("我喜欢看柱状图")[0])
    hits = store.recall("净销售额怎么算")
    assert hits and "净销售额" in hits[0].text
    assert store.recall("完全不相关 xyz") == []
    ctx = store.format_context("净销售额怎么算")
    assert "长期记忆" in ctx and "以这次的为准" in ctx
    assert store.format_context("完全不相关 xyz") == ""


def test_memory_recorded_across_turns(db_path, tmp_path):
    from pathlib import Path
    mem = MemoryStore(path=tmp_path / "m.json")
    a = build(Config(db_path=db_path), llm=ScriptedLLM([
        ("final_answer", {"text": "好的，以后都按净销售额算。"}),
        ("final_answer", {"text": "10 月净销售额为 {{cell:q1.r0.net_sales_eur}} 欧元。"}),
    ]), flags=Flags(memory=True), memory=mem)
    a.ask("以后都按净销售额算")
    a.ask("10 月净销售额是多少？")
    assert len(mem.episodes) == 2  # 两轮都有摘要
    assert any("净销售额" in f.text for f in mem.active_facts())
    # 第二轮的系统提示里带上了第一轮记住的事实
    assert "净销售额" in a.llm.calls[1]["messages"][0]["content"]
