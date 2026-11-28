"""每一步的轨迹记录：评测和（以后的）网页都从这里回看 Agent 做了什么。"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Step:
    index: int
    kind: str                      # llm | tool | intercept
    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    output: str = ""
    ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Trace:
    question: str
    steps: list[Step] = field(default_factory=list)
    started: float = field(default_factory=time.time)

    def add(self, **kw) -> Step:
        s = Step(index=len(self.steps), **kw)
        self.steps.append(s)
        return s

    @property
    def usage(self) -> dict[str, int]:
        return {"input_tokens": sum(s.input_tokens for s in self.steps),
                "output_tokens": sum(s.output_tokens for s in self.steps)}

    def tool_calls(self, name: str | None = None) -> list[Step]:
        return [s for s in self.steps if s.kind == "tool" and (name is None or s.name == name)]

    def to_json(self) -> str:
        return json.dumps({"question": self.question, "usage": self.usage,
                           "seconds": round(time.time() - self.started, 2),
                           "steps": [asdict(s) for s in self.steps]}, ensure_ascii=False, indent=1)
