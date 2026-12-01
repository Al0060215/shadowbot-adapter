"""语义值编码：把 RobotSpec 里的语义值翻译成影刀剪贴板协议的 `10:`/`11:`/`13:` 内部编码。

影刀积木的每个输入值在剪贴板格式里长这样::

    {"value": "10:字面文本", "display": "可选显示名"}
    {"value": "11:变量名",   "display": None}
    {"value": "13:Python表达式", "display": None}

AI 写规格时不应该直接接触这种编码，而是写语义对象：

- ``{"text": "s"}``    字面文本（可带 ``"display"``）
- ``{"var": "name"}``  引用变量
- ``{"expr": "code"}`` Python 表达式
- 普通字符串           等价于 ``{"text": ...}``
- JSON 布尔 / 数字     等价于表达式字面量（``true`` → ``13:True``）
- ``{"raw": "10:..."}`` 逃生舱：原样透传内部编码
"""

from __future__ import annotations

from typing import Any

# 常见枚举值的中文显示名（只收录在已验证机器人里真实出现过的映射，
# 显示名只影响画布美观，不影响执行语义）。
DISPLAY_NAMES: dict[str, str] = {
    # workflow.if 比较运算符
    "==": "等于",
    "!=": "不等于",
    "<=": "小于等于",
    ">=": "大于等于",
    "<": "小于",
    ">": "大于",
    # 日志级别
    "debug": "调试",
    "info": "信息",
    "warning": "警告",
    "error": "错误",
    # 文件读写
    "overwrite": "覆盖写入",
    "all_text": "文本",
    "exist": "存在",
    "no_exist": "不存在",
    # 列表
    "append": "末尾追加",
    # 通知
    "show": "打开消息通知",
    "rightBottom": "右下角",
    # 其它
    "UTF-8": "UTF-8",
    "GET": "GET",
    "POST": "POST",
}


def encode_value(v: Any) -> dict[str, Any]:
    """把一个语义值编码成影刀剪贴板格式的输入值。"""
    if isinstance(v, dict):
        sem_keys = [k for k in ("raw", "text", "var", "expr") if k in v]
        if len(sem_keys) > 1:
            raise ValueError(f"语义值对象只能包含 text/var/expr/raw 之一，不能混用: {v!r}")
        if "raw" in v:
            return {"value": v["raw"], "display": v.get("display")}
        if "text" in v:
            text = v["text"]
            return {"value": f"10:{text}", "display": v.get("display") or DISPLAY_NAMES.get(str(text))}
        if "var" in v:
            return {"value": f"11:{v['var']}", "display": None}
        if "expr" in v:
            return {"value": f"13:{v['expr']}", "display": None}
        raise ValueError(f"无法识别的语义值对象（需要 text/var/expr/raw 之一）: {v!r}")
    if isinstance(v, bool):
        return {"value": f"13:{v}", "display": None}
    if isinstance(v, (int, float)):
        return {"value": f"13:{v!r}", "display": None}
    if isinstance(v, list):
        # JSON 数组字面量：repr 即合法 Python 列表表达式
        return {"value": f"13:{v!r}", "display": None}
    if isinstance(v, str):
        return {"value": f"10:{v}", "display": DISPLAY_NAMES.get(v)}
    if v is None:
        return {"value": "10:", "display": None}
    raise ValueError(f"不支持的语义值类型 {type(v).__name__}: {v!r}")


def _infer_literal_type(val: Any) -> str:
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, int):
        return "int"
    if isinstance(val, float):
        return "float"
    if isinstance(val, str):
        return "str"
    if isinstance(val, list):
        return "list"
    if isinstance(val, dict):
        return "dict"
    return "any"


def infer_type(v: Any) -> str:
    """按语义值推断影刀变量类型。

    字面量（含可静态求值的表达式字面量）精确推断；
    变量引用与非字面量表达式静态不可知，退回 ``any``。
    """
    if isinstance(v, dict):
        if "text" in v:
            return "str"
        if "expr" in v:
            import ast

            try:
                return _infer_literal_type(ast.literal_eval(str(v["expr"])))
            except (ValueError, SyntaxError):
                return "any"
        if "var" in v or "raw" in v:
            return "any"
        return "dict"
    if v is None or isinstance(v, str):
        return "str"
    return _infer_literal_type(v)


def decode_value(encoded: dict[str, Any]) -> dict[str, Any]:
    """把剪贴板编码值反解为语义对象，供校验器分析变量引用。"""
    raw = (encoded or {}).get("value") or ""
    if not isinstance(raw, str) or ":" not in raw:
        return {"text": str(raw)}
    kind, _, content = raw.partition(":")
    if kind == "11":
        return {"var": content}
    if kind == "13":
        return {"expr": content}
    return {"text": content}
