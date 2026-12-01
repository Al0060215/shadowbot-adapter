"""本地影刀积木目录内省：从已安装的 macOS 影刀应用中提取官方积木 Schema。

从 ``/Applications/影刀.app/Contents/Resources/app/dist`` 提取：
1. ``static/zh-CN/visual.activities.mac.xml``：macOS 工具箱实际暴露的积木集合；
2. ``pages/Studio-*.js`` 中内嵌的简体中文（``zh-CN``）积木原型定义（标题、描述、输入/输出参数与枚举选项）。

结果按源文件 ``mtime_ns + size`` 指纹缓存到 ``~/Library/Caches/shadowbot-adapter/block_catalog_v1.json``，
首次解析约 170ms，命中缓存后毫秒级返回；若本机未安装影刀则返回空字典 ``{}``。
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .blocks import PROVEN_BLOCKS, SUGAR_OPS

SHADOWBOT_APP_DIST = Path("/Applications/影刀.app/Contents/Resources/app/dist")
CACHE_FILE = Path.home() / "Library" / "Caches" / "shadowbot-adapter" / "block_catalog_v1.json"


def _extract_js_single_quoted(text: str, start: int) -> tuple[str, int]:
    """从 JS 单引号字符串字面量起始引号之后的位置起解析到闭合引号，返回 ``(内容, 闭合引号后下标)``。"""
    pos = start
    buf: list[str] = []
    n = len(text)
    while pos < n:
        ch = text[pos]
        if ch == "'":
            return "".join(buf), pos + 1
        if ch == "\\" and pos + 1 < n:
            nxt = text[pos + 1]
            if nxt == "u" and pos + 6 <= n:
                buf.append(chr(int(text[pos + 2 : pos + 6], 16)))
                pos += 6
            elif nxt == "x" and pos + 4 <= n:
                buf.append(chr(int(text[pos + 2 : pos + 4], 16)))
                pos += 4
            elif nxt == "n":
                buf.append("\n")
                pos += 2
            elif nxt == "r":
                buf.append("\r")
                pos += 2
            elif nxt == "t":
                buf.append("\t")
                pos += 2
            elif nxt == "b":
                buf.append("\b")
                pos += 2
            elif nxt == "f":
                buf.append("\f")
                pos += 2
            elif nxt in ("'", '"', "\\", "/"):
                buf.append(nxt)
                pos += 2
            else:
                buf.append(nxt)
                pos += 2
            continue
        buf.append(ch)
        pos += 1
    return "".join(buf), pos


def _find_studio_bundle(dist_dir: Path) -> Path | None:
    pages_dir = dist_dir / "pages"
    if not pages_dir.is_dir():
        return None
    for js_file in sorted(pages_dir.glob("Studio-*.js")):
        try:
            text = js_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if '"xbot_visual.file.write"' in text:
            return js_file
    return None


def _parse_mac_toolbox(dist_dir: Path) -> set[str]:
    xml_path = dist_dir / "static" / "zh-CN" / "visual.activities.mac.xml"
    if not xml_path.is_file():
        return set()
    try:
        root = ET.fromstring(xml_path.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError):
        return set()
    blocks: set[str] = set()
    for elem in root.iter("item"):
        raw = elem.attrib.get("block", "")
        for part in raw.split(","):
            name = part.strip()
            if name:
                blocks.add(name)
    return blocks


def _normalize_input(inp: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": inp.get("name", ""),
        "label": inp.get("label") or "",
        "type": inp.get("type") or "",
        "required": bool(inp.get("required", False)),
    }
    if inp.get("default") is not None:
        item["default"] = inp["default"]
    editor = inp.get("editor")
    if isinstance(editor, dict):
        options = editor.get("options")
        if isinstance(options, list) and options:
            item["options"] = [
                {"value": o.get("value"), "display": o.get("display")}
                for o in options
                if isinstance(o, dict) and "value" in o
            ]
    return item


def _normalize_output(out: dict[str, Any]) -> dict[str, Any]:
    out_id = out.get("id") or out.get("name") or ""
    return {
        "id": out_id,
        "default_name": out.get("name") or out_id,
        "label": out.get("label") or "",
        "type": out.get("type") or "",
    }


def _normalize_block(raw: dict[str, Any], mac_toolbox: set[str]) -> dict[str, Any]:
    name = raw["name"]
    inputs = [_normalize_input(i) for i in (raw.get("inputs") or []) if isinstance(i, dict) and i.get("name")]
    outputs = [
        _normalize_output(o)
        for o in (raw.get("outputs") or [])
        if isinstance(o, dict) and (o.get("id") or o.get("name"))
    ]
    return {
        "name": name,
        "title": raw.get("title") or "",
        "description": raw.get("description") or "",
        "keywords": raw.get("keywords") or "",
        "in_mac_toolbox": name in mac_toolbox,
        "inputs": inputs,
        "outputs": outputs,
    }


def _extract_from_bundle(bundle_path: Path, mac_toolbox: set[str]) -> dict[str, dict[str, Any]]:
    text = bundle_path.read_text(encoding="utf-8", errors="ignore")
    catalog: dict[str, dict[str, Any]] = {}
    idx = 0
    marker = "JSON.parse('{"
    while True:
        pos = text.find(marker, idx)
        if pos == -1:
            break
        raw_json, end = _extract_js_single_quoted(text, pos + len("JSON.parse('"))
        idx = end
        if '"blocks":' not in raw_json:
            continue
        try:
            obj = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        blocks = obj.get("blocks")
        if not isinstance(blocks, list) or not blocks:
            continue
        # Bundle 顺序为 en-US → zh-CN → zh-TW，且 zh-CN 与 zh-TW 都带 language/zh-cn/；
        # 仅保留每个积木名首次出现的 zh-CN 条目，避免被后续 zh-TW 覆盖。
        if not any("language/zh-cn/" in str(b.get("helpUrl", "")) for b in blocks if isinstance(b, dict)):
            continue
        for b in blocks:
            if not isinstance(b, dict):
                continue
            name = b.get("name")
            if isinstance(name, str) and name and name not in catalog:
                catalog[name] = _normalize_block(b, mac_toolbox)
    return catalog


def extract_catalog_from_app(dist_dir: Path = SHADOWBOT_APP_DIST) -> dict[str, dict[str, Any]]:
    """从本地影刀应用目录提取官方积木目录；目录或资源缺失时返回空字典。"""
    if not dist_dir.is_dir():
        return {}
    bundle = _find_studio_bundle(dist_dir)
    if bundle is None:
        return {}
    mac_toolbox = _parse_mac_toolbox(dist_dir)
    return _extract_from_bundle(bundle, mac_toolbox)


def _source_fingerprint(bundle: Path, xml_path: Path) -> list[dict[str, Any]]:
    files = [bundle]
    if xml_path.is_file():
        files.append(xml_path)
    fp = []
    for path in files:
        st = path.stat()
        fp.append({"path": str(path), "mtime_ns": st.st_mtime_ns, "size": st.st_size})
    return fp


def load_catalog(
    dist_dir: Path = SHADOWBOT_APP_DIST,
    cache_file: Path | None = CACHE_FILE,
) -> dict[str, dict[str, Any]]:
    """加载本地影刀积木目录（优先命中缓存）。"""
    if not dist_dir.is_dir():
        return {}
    bundle = _find_studio_bundle(dist_dir)
    if bundle is None:
        return {}
    xml_path = dist_dir / "static" / "zh-CN" / "visual.activities.mac.xml"
    fp = _source_fingerprint(bundle, xml_path)

    if cache_file is not None and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("fingerprint") == fp and isinstance(cached.get("catalog"), dict):
                return cached["catalog"]
        except (OSError, json.JSONDecodeError):
            pass

    mac_toolbox = _parse_mac_toolbox(dist_dir)
    catalog = _extract_from_bundle(bundle, mac_toolbox)
    if cache_file is not None and catalog:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps({"fingerprint": fp, "catalog": catalog}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass
    return catalog


def search_catalog(
    catalog: dict[str, dict[str, Any]],
    query: str = "",
    include_all: bool = False,
    limit: int | None = 30,
) -> list[dict[str, Any]]:
    """按关键词搜索积木目录，默认仅返回 macOS 工具箱积木与已验证积木。"""
    q = query.strip().lower()
    matches: list[tuple[tuple[int, str], dict[str, Any]]] = []
    for name, entry in catalog.items():
        in_toolbox = bool(entry.get("in_mac_toolbox"))
        proven = name in PROVEN_BLOCKS
        if not include_all and not (in_toolbox or proven):
            continue
        title = str(entry.get("title") or "")
        desc = str(entry.get("description") or "")
        keywords = str(entry.get("keywords") or "")
        name_l = name.lower()
        if q:
            haystack = "\n".join((name_l, title.lower(), desc.lower(), keywords.lower()))
            if q not in haystack:
                continue
            if name_l == q:
                rank = 0
            elif name_l.startswith(q):
                rank = 1
            elif q in name_l:
                rank = 2
            else:
                rank = 3
        else:
            rank = 0 if proven else 1
        matches.append((
            (rank, name_l),
            {
                "name": name,
                "title": title,
                "description": desc,
                "proven": proven,
                "in_mac_toolbox": in_toolbox,
            },
        ))
    matches.sort(key=lambda item: item[0])
    items = [item[1] for item in matches]
    return items[:limit] if limit is not None else items


def summarize_catalog(catalog: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """统计积木目录规模与各模块分布。"""
    families: dict[str, dict[str, int]] = {}
    mac_count = 0
    for name, entry in catalog.items():
        family = name.split(".", 1)[0]
        bucket = families.setdefault(family, {"total": 0, "mac_toolbox": 0})
        bucket["total"] += 1
        if entry.get("in_mac_toolbox"):
            bucket["mac_toolbox"] += 1
            mac_count += 1
    sorted_families = dict(sorted(families.items()))
    return {
        "total_studio_blocks": len(catalog),
        "mac_toolbox_blocks": mac_count,
        "proven_blocks": len(PROVEN_BLOCKS),
        "sugar_ops": len(SUGAR_OPS),
        "families": sorted_families,
    }
