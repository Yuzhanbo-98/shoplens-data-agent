"""Skills：按需加载的能力包（Agent Skills 格式）。

Skill 和 system prompt 的区别：
- system prompt 常驻：身份、通用流程、硬规则（比如数字必须引用），每轮都在上下文里占 token。
- Skill 按需加载：平时只在系统提示里占一行（名字 + 一句话描述 + 什么时候用），
  模型判断相关时才调 load_skill 读全文。能力越多，system prompt 越不会被撑爆，
  而且 Skill 可以单独改、单独测、单独开关，不用动主提示词。

文件格式：skills/<名字>/SKILL.md，头部是 YAML frontmatter
（name / description / allowed-tools），下面是给模型看的正文（触发条件、工作流、禁区）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "skills"


@dataclass
class Skill:
    name: str
    description: str
    allowed_tools: list[str] = field(default_factory=list)
    body: str = ""
    path: str = ""


def parse_skill_file(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError(f"{path} 缺少 frontmatter（开头 --- name/description/allowed-tools ---）")
    _, front, body = text.split("---", 2)
    meta = yaml.safe_load(front) or {}
    name = str(meta.get("name") or path.parent.name)
    return Skill(name=name, description=str(meta.get("description") or ""),
                 allowed_tools=[str(t) for t in (meta.get("allowed-tools") or [])],
                 body=body.strip(), path=str(path))


def load_skills(skills_dir: Path = DEFAULT_DIR) -> dict[str, Skill]:
    """读 skills/*/SKILL.md。目录不存在返回 {}，不报错（Skills 是可选能力）。"""
    out: dict[str, Skill] = {}
    if not skills_dir.exists():
        return out
    for f in sorted(skills_dir.glob("*/SKILL.md")):
        skill = parse_skill_file(f)
        if skill.name in out:
            raise ValueError(f"Skill 重名：{skill.name}（{f} 与 {out[skill.name].path}）")
        out[skill.name] = skill
    return out


def format_inventory(skills: dict[str, Skill]) -> str:
    """给系统提示追加的一小段：只列名字和描述，不贴全文。"""
    if not skills:
        return ""
    lines = ["\n可用 Skills（按需加载：先判断相关，再调 load_skill 读全文；只用 allowed-tools 里的工具）："]
    for s in skills.values():
        tools = "、".join(s.allowed_tools) if s.allowed_tools else "通用工具"
        lines.append(f"- {s.name}：{s.description}（工具：{tools}）")
    return "\n".join(lines)
