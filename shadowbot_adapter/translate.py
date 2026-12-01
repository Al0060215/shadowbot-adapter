"""RobotSpec → 影刀原生积木流程的翻译器。"""

from __future__ import annotations

import difflib
from typing import Any

from .blocks import SUGAR_OPS, raw_block


class SpecError(ValueError):
    """规格错误，带步骤序号方便 AI 定位。"""

    def __init__(self, message: str, step_index: int | None = None):
        self.step_index = step_index
        prefix = f"第 {step_index} 步: " if step_index is not None else ""
        super().__init__(prefix + message)


def expand_step(step: dict[str, Any], index: int) -> list[dict[str, Any]]:
    """把单个 spec 步骤展开成 1..n 个原生积木。"""
    if not isinstance(step, dict):
        raise SpecError(f"步骤必须是对象，拿到 {type(step).__name__}", index)
    try:
        if "block" in step:
            return raw_block(step)
        op = step.get("op")
        if not op:
            raise SpecError("步骤需要 op（糖语法）或 block（原生积木）之一", index)
        fn = SUGAR_OPS.get(op)
        if fn is None:
            close = difflib.get_close_matches(str(op), SUGAR_OPS.keys(), n=1)
            hint = f"，是不是想写 {close[0]!r}？" if close else ""
            raise SpecError(f"未知 op {op!r}{hint}", index)
        return fn(step)
    except SpecError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise SpecError(str(exc), index) from exc


def translate_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """把完整 RobotSpec 翻译成影刀流程字典（blocks 含随机 id，粘贴前会剥离）。"""
    steps = spec.get("steps")
    if not isinstance(steps, list) or not steps:
        raise SpecError("spec 需要非空的 steps 数组")
    blocks: list[dict[str, Any]] = []
    for i, step in enumerate(steps):
        blocks.extend(expand_step(step, i))
    return {
        "name": "main",
        "memo": spec.get("description", ""),
        "kind": "visual",
        "blocks": blocks,
    }
