"""Render docs/harness.png: ShopLens Harness architecture diagram.

Run: python3 docs/harness_fig.py  (from repo root)
Output: docs/harness.png
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

FP = font_manager.FontProperties(fname="/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
FPB = font_manager.FontProperties(fname="/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")

INK = "#1b2430"
MUTED = "#5a6673"
BLUE = "#2c4b70"
TEAL = "#0e7c86"
LIGHT = "#eef4fa"
LIGHT2 = "#eaf6f4"
EDGE = "#b9c7d6"

fig, ax = plt.subplots(figsize=(14, 10.2))
ax.set_xlim(0, 100)
ax.set_ylim(0, 100)
ax.axis("off")
fig.patch.set_facecolor("white")

ax.text(50, 97.5, "ShopLens Harness 架构 — 一次提问走过的路",
        ha="center", va="center", fontsize=19, color=INK, fontproperties=FPB)
ax.text(50, 94.0, "模型只决定“下一步调哪个工具”，其余全部由程序接管（core/loop.py 手写循环，不用 LangGraph）",
        ha="center", va="center", fontsize=11.5, color=MUTED, fontproperties=FP)

LX, LW = 3, 58          # main column
RX, RW = 68, 29         # side column


def box(x, y, w, h, title, lines, face=LIGHT, title_color=BLUE, fs=10.5):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.6,rounding_size=1.2",
                                facecolor=face, edgecolor=EDGE, linewidth=1.2))
    ax.text(x + 2, y + h - 3.0, title, ha="left", va="top",
            fontsize=13.5, color=title_color, fontproperties=FPB)
    ax.text(x + 2, y + h - 7.2, "\n".join(lines), ha="left", va="top",
            fontsize=fs, color=INK, linespacing=1.45, fontproperties=FP)


def down_arrow(x, y_top, y_bot):
    ax.add_patch(FancyArrowPatch((x, y_top), (x, y_bot), arrowstyle="-|>",
                                 mutation_scale=16, color=BLUE, linewidth=1.6))

# ---- main column: 5 layers ----
layers = [
    ("1 · 入口层  Entry",
     ["CLI（--stream / --skills / --memory）· FastAPI：/ask · /ask/stream · /ask/job",
      "并发：信号量最多 4 路 · 队列满 100 → 429 + Retry-After · 每 IP 60 次/分钟",
      "server/app.py · server/queue.py · server/rate_limit.py · cli.py"]),
    ("2 · 规划层  Planner",
     ["DataAgent 拼系统提示 = 常驻规则 + Skill 清单（只列名）+ 本轮相关长期记忆",
      "模型每步只输出一件事：调哪个工具、参数是什么",
      "agent/agent.py · agent/prompts.py · agent/skills.py · agent/memory.py"]),
    ("3 · 执行层  Executor",
     ["手写循环 run / arun_stream：最多 12 步；终止工具串行，其余并行（asyncio.gather）",
      "单个工具超时 30 秒 → 取消并把“超时”当工具结果交还模型，不崩",
      "core/loop.py · core/trace.py"]),
    ("4 · 工具层  Tools",
     ["Session.tools()：retrieve_context · list_tables · describe_table · run_sql",
      "make_chart · ask_clarification · final_answer（+ load_skill · retrieve_long_doc 按需开启）",
      "agent/session.py"]),
    ("5 · 数据层  Data",
     ["DuckDB：5 张表 + clean views（v_orders_clean / v_lines_net）· 只读",
      "Retriever：BM25 + 可选向量，RRF 融合；父子分块召回长文档",
      "agent/db.py · agent/retrieval.py · agent/chunking.py · metrics/*.yaml"]),
]
top, h, gap = 91.5, 14.4, 2.8
for i, (title, lines) in enumerate(layers):
    y = top - i * (h + gap) - h
    box(LX, y, LW, h, title, lines)
    if i < len(layers) - 1:
        down_arrow(LX + LW / 2, y - 0.4, y - gap + 0.4)

# dashed return arrow in the gap between the columns, with a vertical label
ax.annotate("", xy=(64.6, top - 1), xytext=(64.6, top - 4 * (h + gap) - h + 1),
            arrowprops=dict(arrowstyle="-|>", color=TEAL, linewidth=1.4,
                            linestyle="dashed", mutation_scale=14))
ax.text(66.2, 50, "工具结果回流，继续循环", rotation=90,
        ha="center", va="center", fontsize=10, color=TEAL, fontproperties=FP)

# ---- side column: cross-cutting concerns ----
box(RX, 63.0, RW, 28.5, "护栏  Guardrails", [
    "· sql_guard：拦截 DDL/DML，只读",
    "· sanity：每次 run_sql 后合理性检查",
    "· claims.verify：裸数字 / 缺引用拦截",
    "· stream_verify：流式实时语义校验",
    "不通过 → 退回模型重写（最多 2 次）",
    "agent/sql_guard.py · sanity.py",
    "claims.py · stream_verify.py",
], face=LIGHT2, title_color=TEAL, fs=10.5)

box(RX, 34.5, RW, 26.0, "状态  State", [
    "· Session：结果登记表 q1…、图表、",
    "  SQL 失败 / 重写计数器（每轮重置）",
    "· history：多轮上下文（工作记忆）",
    "· MemoryStore：情景摘要 + 语义事实",
    "  只记用户原话，最新纠正胜出",
    "agent/session.py · agent/memory.py",
], face=LIGHT2, title_color=TEAL, fs=10.5)

box(RX, 6.0, RW, 26.0, "可观测  Observability", [
    "· Trace：每步记耗时与 token",
    "· CLI --steps：回放整轮轨迹",
    "· 评测：L1 可执行 / L2 结果对 /",
    "  L3 无编造 + 行为分",
    "core/trace.py · evals/",
], face=LIGHT2, title_color=TEAL, fs=10.5)

# model layer strip
ax.add_patch(FancyBboxPatch((LX, 0.8), LW + RW, 4.2, boxstyle="round,pad=0.6,rounding_size=1.2",
                            facecolor="white", edgecolor=EDGE, linewidth=1.2))
ax.text(LX + 2, 3.0, "模型层 core/llm.py：LLM / AsyncLLM 协议，OpenAI 兼容；achat_stream 推 SSE 事件；同步模型走 to_thread。",
        ha="left", va="center", fontsize=10.5, color=MUTED, fontproperties=FP)

plt.savefig("docs/harness.png", dpi=150, bbox_inches="tight", facecolor="white")
print("saved docs/harness.png")
