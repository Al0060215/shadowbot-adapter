"""积木构造：原生积木工厂 + 高频糖语法（sugar ops）。

糖语法只是写法上的简写，最终都展开成原生积木字典::

    {"id": ..., "name": "programing.log", "isEnabled": True, "inputs": {...}, "outputs": {...}}

这里收录的糖语法全部来自**已在 macOS 影刀上端到端跑通过的积木**
（见科大讯飞十年杜邦双机器人）。除此之外的积木请用 ``{"block": ...}``
原生步骤写法，字段名以影刀 Studio 画布为准。
"""

from __future__ import annotations

import uuid
from typing import Any

from .values import encode_value, infer_type


def blk(name: str, inputs: dict[str, Any] | None = None, outputs: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "name": name,
        "isEnabled": True,
        "inputs": inputs or {},
        "outputs": outputs or {},
    }


def encode_inputs(raw_inputs: dict[str, Any]) -> dict[str, Any]:
    return {k: encode_value(v) for k, v in raw_inputs.items()}


def encode_outputs(raw_outputs: dict[str, Any]) -> dict[str, Any]:
    """outputs 支持两种简写：``{"http_response": "resp"}`` 或完整 ``{"http_response": {"name": "resp"}}``。"""
    out: dict[str, Any] = {}
    for key, val in raw_outputs.items():
        if isinstance(val, str):
            out[key] = {"name": val}
        elif isinstance(val, dict):
            merged = dict(val)
            if "name" not in merged:
                raise ValueError(f"输出 {key} 缺少 name: {val!r}")
            out[key] = merged
        elif val is None:
            continue
        else:
            raise ValueError(f"输出 {key} 必须是变量名字符串或 {{'name': ...}} 对象: {val!r}")
    return out


def raw_block(step: dict[str, Any]) -> list[dict[str, Any]]:
    """原生积木步骤：``{"block": "x.y", "inputs": {...}, "outputs": {...}}``。"""
    name = step.get("block")
    if not isinstance(name, str) or "." not in name:
        raise ValueError(f"原生积木步骤缺少合法的 block 名称: {step!r}")
    return [blk(name, encode_inputs(step.get("inputs") or {}), encode_outputs(step.get("outputs") or {}))]


# ---------------------------------------------------------------------------
# 糖语法实现。每个函数接收 step 字典，返回积木列表。
# ---------------------------------------------------------------------------

def _op_comment(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.comment", encode_inputs({"content": step.get("text", "")}))]


def _op_log(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.log", encode_inputs({
        "type": step.get("level", "info"),
        "text": step.get("text", ""),
    }))]


def _op_set(step: dict[str, Any]) -> list[dict[str, Any]]:
    name = step.get("name")
    if not name:
        raise ValueError(f"set 步骤缺少变量名 name: {step!r}")
    value = step.get("value", "")
    value_type = step.get("type") or infer_type(value)
    return [blk(
        "programing.variable",
        encode_inputs({"value_type": value_type, "value": value}),
        encode_outputs({"variable": name}),
    )]


def _op_region(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.region", encode_inputs({"content": step.get("title", "")}))]


def _op_endregion(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.endregion")]


def _op_notify(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("dialog.show_notifycation", encode_inputs({
        "operation_kind": "show",
        "level": step.get("level", "info"),
        "placement": "rightBottom",
        "message": step.get("message", ""),
        "timeout": str(step.get("timeout", 5)),
    }))]


def _cond_inputs(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "operand1": step.get("left", ""),
        "operator": step.get("operator", "=="),
        "operand2": step.get("right", ""),
        "operator_options": "{}",
    }


def _op_if(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("workflow.if", encode_inputs(_cond_inputs(step)))]


def _op_elseif(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("workflow.elseif", encode_inputs(_cond_inputs(step)))]


def _op_else(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("workflow.else")]


def _op_endif(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("workflow.endif")]


def _op_forin(step: dict[str, Any]) -> list[dict[str, Any]]:
    item = step.get("item")
    if not item:
        raise ValueError(f"forin 步骤缺少循环变量名 item: {step!r}")
    index = step.get("index")
    outputs: dict[str, Any] = {"loop_item": item}
    if index:
        outputs["loop_index"] = index
    return [blk(
        "workflow.forin",
        encode_inputs({
            "list": step.get("list", []),
            "loop_start_index": str(step.get("start", 0)),
            "loop_end_index": str(step.get("end", -1)),
            "output_with_index": bool(index),
        }),
        encode_outputs(outputs),
    )]


def _op_endloop(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("workflow.endloop")]


def _op_try(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.try")]


def _op_catch(step: dict[str, Any]) -> list[dict[str, Any]]:
    outputs = encode_outputs({"exception": step["exception"]}) if step.get("exception") else {}
    return [blk("programing.catch", outputs=outputs)]


def _op_endtry(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.endtry")]


def _op_raise(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("programing.raise", encode_inputs({"reason": step.get("reason", "")}))]


def _op_exit(_step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("process.exit")]


def _op_http(step: dict[str, Any]) -> list[dict[str, Any]]:
    out = step.get("out")
    if not out:
        raise ValueError(f"http 步骤缺少输出变量名 out: {step!r}")
    return [blk(
        "web_service.rest_request",
        encode_inputs({
            "url": step.get("url", ""),
            "method": step.get("method", "GET"),
            "headers": step.get("headers", "User-Agent: Mozilla/5.0"),
            "body": step.get("body", ""),
            "save_to_file": bool(step.get("save_to_file", False)),
            "save_folder": step.get("save_folder", ""),
            "save_filename": step.get("save_filename", ""),
            "connect_timeout_seconds": str(step.get("timeout", 20)),
            "send_by_web": False,
        }),
        encode_outputs({"http_response": out}),
    )]


def _op_json_parse(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk(
        "json.to_json",
        encode_inputs({"text": step.get("text", "")}),
        encode_outputs({"json_instance": step.get("out", "json_obj")}),
    )]


def _op_json_stringify(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk(
        "json.to_text",
        encode_inputs({"json_obj": step.get("obj", "")}),
        encode_outputs({"text_instance": step.get("out", "json_text")}),
    )]


def _op_dict_create(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("dictionary.create", outputs=encode_outputs({"dict_instance": step.get("out", "dict")}))]


def _op_dict_set(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("dictionary.set", encode_inputs({
        "dict": step.get("dict", ""),
        "key": step.get("key", ""),
        "value": step.get("value", ""),
    }))]


def _op_list_create(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("list.create", outputs=encode_outputs({"list_instance": step.get("out", "lst")}))]


def _op_list_append(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("list.append_or_insert", encode_inputs({
        "lst": step.get("list", ""),
        "insert_way": "append",
        "index": "0",
        "elem": step.get("elem", ""),
    }))]


def _op_file_read(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk(
        "file.read",
        encode_inputs({
            "path": step.get("path", ""),
            "read_way": "all_text",
            "encoding": step.get("encoding", "UTF-8"),
        }),
        encode_outputs({"file_content": step.get("out", "file_content")}),
    )]


def _op_file_write(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("file.write", encode_inputs({
        "path": step.get("path", ""),
        "content": step.get("content", ""),
        "write_way": "overwrite" if step.get("overwrite", True) else "append",
        "is_text": True,
        "new_line": bool(step.get("new_line", False)),
        "encoding": step.get("encoding", "UTF-8"),
    }))]


def _op_run_command(step: dict[str, Any]) -> list[dict[str, Any]]:
    outputs = {
        "output_info": step.get("out", "cmd_stdout"),
        "err_info": step.get("err", "cmd_stderr"),
        "exit_code": step.get("code", "cmd_exit_code"),
    }
    return [blk(
        "system.run_dos_command",
        encode_inputs({
            "dos_command": step.get("command", ""),
            "working_folder": step.get("cwd", ""),
            "encoding": step.get("encoding", "UTF-8"),
        }),
        encode_outputs(outputs),
    )]


def _op_dir_make(step: dict[str, Any]) -> list[dict[str, Any]]:
    return [blk("dir.make", encode_inputs({"path": step.get("path", "")}))]


def _op_if_file_missing(step: dict[str, Any]) -> list[dict[str, Any]]:
    """条件开启块：文件/目录**不存在**时进入分支，配 endif/else 使用。"""
    kind = "dir.if_exist" if step.get("directory") else "file.if_exist"
    return [blk(kind, encode_inputs({"path": step.get("path", ""), "expect_exist": "no_exist"}))]


def _op_if_file_exists(step: dict[str, Any]) -> list[dict[str, Any]]:
    kind = "dir.if_exist" if step.get("directory") else "file.if_exist"
    return [blk(kind, encode_inputs({"path": step.get("path", ""), "expect_exist": "exist"}))]


SUGAR_OPS: dict[str, Any] = {
    "comment": _op_comment,
    "log": _op_log,
    "set": _op_set,
    "region": _op_region,
    "endregion": _op_endregion,
    "notify": _op_notify,
    "if": _op_if,
    "elseif": _op_elseif,
    "else": _op_else,
    "endif": _op_endif,
    "forin": _op_forin,
    "endloop": _op_endloop,
    "try": _op_try,
    "catch": _op_catch,
    "endtry": _op_endtry,
    "raise": _op_raise,
    "exit": _op_exit,
    "http": _op_http,
    "json_parse": _op_json_parse,
    "json_stringify": _op_json_stringify,
    "dict_create": _op_dict_create,
    "dict_set": _op_dict_set,
    "list_create": _op_list_create,
    "list_append": _op_list_append,
    "file_read": _op_file_read,
    "file_write": _op_file_write,
    "run_command": _op_run_command,
    "dir_make": _op_dir_make,
    "if_file_missing": _op_if_file_missing,
    "if_file_exists": _op_if_file_exists,
}

# 已在 macOS 影刀上端到端验证过的积木原型（杜邦双机器人真实跑通）。
# 校验器对不在此表的积木给出「未验证」提示，帮助 AI 发现拼写错误
# （注意影刀拼写是 programing 单 m、show_notifycation 拼写也确如此）。
PROVEN_BLOCKS: frozenset[str] = frozenset({
    "programing.variable", "programing.log", "programing.region", "programing.endregion",
    "programing.comment", "programing.try", "programing.catch", "programing.endtry",
    "programing.raise",
    "dialog.show_notifycation",
    "web_service.rest_request",
    "json.to_json", "json.to_text",
    "dictionary.create", "dictionary.set",
    "list.create", "list.append_or_insert",
    "file.write", "file.read", "file.if_exist",
    "dir.if_exist", "dir.make",
    "workflow.if", "workflow.elseif", "workflow.else", "workflow.endif",
    "workflow.forin", "workflow.endloop",
    "system.run_dos_command",
    "process.exit",
    "email.send_email",
})

# 结构性开启/中间/收尾积木（校验器做栈式配对，单一真相源）。
LOOP_OPENERS = {
    "workflow.forin",
    "workflow.for",
    "workflow.while",
    "workflow.infinite_loop",
    "workflow.loop_dict",
    "excel.loop_data_from_workbook",
    "programing.databook.loop_data_from_workbook",
    "web.element.foreach_element",
    "win32.element.foreach_element",
    "workqueue.loop_queue",
}
IF_OPENERS = {
    "workflow.if",
    "workflow.multiple_conditions_if",
    "file.if_exist",
    "dir.if_exist",
    "image.exist",
    "web.browser.contains_element_or_text",
    "web.browser.element_display",
    "win32.window.contains_element",
    "win32.window.exists",
}
TRY_OPENERS = {"programing.try"}
REGION_OPENERS = {"programing.region"}
CLOSERS = {
    "workflow.endloop": LOOP_OPENERS,
    "workflow.endif": IF_OPENERS,
    "programing.endtry": TRY_OPENERS,
    "programing.endregion": REGION_OPENERS,
}
IF_MIDDLES = {"workflow.else", "workflow.elseif", "workflow.multiple_conditions_elseif"}
TRY_MIDDLES = {"programing.catch", "programing.finally"}
LOOP_CTRL = {"workflow.break", "workflow.continue"}
