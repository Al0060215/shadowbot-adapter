"""RobotSpec 加载与离线校验（不触碰影刀客户端）。

校验三件事：

1. **结构配对**：if/endif、forin/endloop、try/catch/finally/endtry、region/endregion 等
   开启/中间/收尾块必须正确嵌套，借鉴 herouu/shadowbot-visual-flow 的栈式配对法，
   并覆盖 macOS 工具箱中的全部条件/循环/异常/分区积木。
2. **变量先定义后使用**：``{"var": "x"}`` 引用的变量必须有积木输出过它。
   macOS 剪贴板路线的编译产物是普通 Python（无块级作用域），
   已验证跨 try/for 边界引用变量可以正常工作，因此**不做作用域逃逸检查**。
3. **积木原型与字段提示**：结合本机影刀积木目录（``catalog``）与已验证清单，
   对未知积木名、未端到端验证积木、以及未知输入/输出参数给出 warning（不阻断）。
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

from .blocks import (
    CLOSERS,
    IF_MIDDLES,
    IF_OPENERS,
    LOOP_CTRL,
    LOOP_OPENERS,
    PROVEN_BLOCKS,
    REGION_OPENERS,
    TRY_MIDDLES,
    TRY_OPENERS,
)
from .catalog import load_catalog
from .translate import SpecError, translate_spec
from .values import decode_value


class Issue(dict):
    def __init__(self, level: str, code: str, message: str, block_index: int | None = None):
        super().__init__(level=level, code=code, message=message, block_index=block_index)


def check_structure(names: list[str]) -> list[Issue]:
    issues: list[Issue] = []
    stack: list[tuple[str, int]] = []
    openers = IF_OPENERS | LOOP_OPENERS | TRY_OPENERS | REGION_OPENERS
    for i, n in enumerate(names):
        if n in LOOP_CTRL:
            if not any(s in LOOP_OPENERS for s, _ in stack):
                issues.append(Issue("error", "loop_control_outside_loop", f"{n} 不在任何循环内", i))
        elif n in CLOSERS:
            if not stack or stack[-1][0] not in CLOSERS[n]:
                top = stack[-1] if stack else None
                issues.append(Issue("error", "unmatched_closer", f"{n} 配对失败，当前栈顶={top}", i))
            else:
                stack.pop()
        elif n in IF_MIDDLES:
            if not stack or stack[-1][0] not in IF_OPENERS:
                issues.append(Issue("error", "middle_outside_if", f"{n} 不在 if 分支内", i))
        elif n in TRY_MIDDLES:
            if not stack or stack[-1][0] not in TRY_OPENERS:
                issues.append(Issue("error", "catch_outside_try", f"{n} 不在 try 内", i))
        elif n in openers:
            stack.append((n, i))
    for n, i in stack:
        issues.append(Issue("error", "unclosed_block", f"{n} 没有对应的收尾块", i))
    return issues


def _iter_var_refs(block: dict[str, Any]) -> list[str]:
    refs = []
    for encoded in (block.get("inputs") or {}).values():
        try:
            sem = decode_value(encoded)
        except Exception:
            continue
        if "var" in sem:
            refs.append(str(sem["var"]))
    return refs


def check_variables(blocks: list[dict[str, Any]]) -> list[Issue]:
    """线性扫描：输出先于引用定义。点路径取基名（resp.content → resp）。"""
    issues: list[Issue] = []
    defined: set[str] = set()
    reported: set[str] = set()
    for i, block in enumerate(blocks):
        for ref in _iter_var_refs(block):
            base = ref.split(".", 1)[0].strip()
            if base and base not in defined and base not in reported:
                reported.add(base)
                issues.append(Issue(
                    "error", "var_used_before_definition",
                    f"变量 {base!r} 在引用前没有被任何积木输出定义（完整引用 {ref!r}）", i,
                ))
        for out in (block.get("outputs") or {}).values():
            if isinstance(out, dict) and out.get("name") and out.get("isEnable", True) is not False:
                defined.add(str(out["name"]))
    return issues


def check_prototypes(
    blocks: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]] | None = None,
) -> list[Issue]:
    if catalog is None:
        catalog = load_catalog()
    issues: list[Issue] = []
    seen: set[str] = set()
    for i, block in enumerate(blocks):
        name = block.get("name", "")
        schema = catalog.get(name) if catalog else None
        if name not in seen:
            if catalog and schema is None:
                seen.add(name)
                close = difflib.get_close_matches(name, set(catalog) | set(PROVEN_BLOCKS), n=1, cutoff=0.7)
                hint = f"（是不是想写 {close[0]!r}？）" if close else ""
                issues.append(Issue(
                    "warning", "unknown_block",
                    f"积木 {name!r} 未在本机影刀积木目录中找到{hint}，请先运行 catalog 搜索确认积木名", i,
                ))
            elif name not in PROVEN_BLOCKS:
                seen.add(name)
                close = difflib.get_close_matches(name, PROVEN_BLOCKS, n=1, cutoff=0.75)
                hint = f"（是不是想写 {close[0]!r}？）" if close else ""
                if schema is not None:
                    title = schema.get("title") or ""
                    title_note = f"（{title}）" if title else ""
                    issues.append(Issue(
                        "warning", "unverified_block",
                        f"积木 {name!r}{title_note} 存在于本机影刀目录中，但尚未在 macOS 上端到端验证{hint}，请试跑确认", i,
                    ))
                else:
                    issues.append(Issue(
                        "warning", "unverified_block",
                        f"积木 {name!r} 不在 macOS 已验证清单中{hint}，字段名请以影刀 Studio 画布为准并先试跑", i,
                    ))

        if schema is not None:
            valid_inputs = [inp["name"] for inp in (schema.get("inputs") or []) if inp.get("name")]
            valid_input_set = set(valid_inputs)
            for key in block.get("inputs") or {}:
                if key not in valid_input_set:
                    close = difflib.get_close_matches(key, valid_inputs, n=1, cutoff=0.6)
                    hint = f"（是不是想写 {close[0]!r}？）" if close else ""
                    issues.append(Issue(
                        "warning", "unknown_input",
                        f"积木 {name!r} 不存在输入参数 {key!r}{hint}；可用输入: {valid_inputs}", i,
                    ))

            valid_outputs = [
                out.get("id") or out.get("default_name")
                for out in (schema.get("outputs") or [])
                if out.get("id") or out.get("default_name")
            ]
            valid_output_set = set(valid_outputs)
            for key in block.get("outputs") or {}:
                if key not in valid_output_set:
                    close = difflib.get_close_matches(key, valid_outputs, n=1, cutoff=0.6)
                    hint = f"（是不是想写 {close[0]!r}？）" if close else ""
                    issues.append(Issue(
                        "warning", "unknown_output",
                        f"积木 {name!r} 不存在输出参数 {key!r}{hint}；可用输出: {valid_outputs}", i,
                    ))
    return issues


def validate_blocks(
    blocks: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]] | None = None,
) -> list[Issue]:
    names = [b.get("name", "") for b in blocks]
    return check_structure(names) + check_variables(blocks) + check_prototypes(blocks, catalog=catalog)


def load_spec(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    try:
        spec = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SpecError(f"spec 不是合法 JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise SpecError("spec 顶层必须是对象")
    if not spec.get("name") or not isinstance(spec.get("name"), str):
        raise SpecError("spec 需要非空的字符串字段 name（机器人名称）")
    return spec


def validate_spec(
    spec: dict[str, Any],
    catalog: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[Issue], dict[str, Any] | None]:
    """返回 (issues, flow)。翻译失败时 flow 为 None。"""
    try:
        flow = translate_spec(spec)
    except SpecError as exc:
        return [Issue("error", "spec_error", str(exc), exc.step_index)], None
    return validate_blocks(flow["blocks"], catalog=catalog), flow
