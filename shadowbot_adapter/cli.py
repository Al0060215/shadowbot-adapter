"""命令行入口。所有命令输出 JSON 信封到 stdout，方便 AI 解析与迭代：

    {"ok": true|false, "command": "...", "data": {...}} 或 {"ok": false, "error": {...}}

用法::

    python3 -m shadowbot_adapter validate  spec.json
    python3 -m shadowbot_adapter dump      spec.json
    python3 -m shadowbot_adapter build     spec.json [--force-repaste] [--adopt] [--dry-run]
    python3 -m shadowbot_adapter run       (--app-id ID | --name 名称) [--timeout 180]
    python3 -m shadowbot_adapter build-run spec.json [--force-repaste] [--adopt] [--timeout 180]
    python3 -m shadowbot_adapter list
    python3 -m shadowbot_adapter doctor
    python3 -m shadowbot_adapter catalog   [query] [--info BLOCK] [--all] [--limit 30]
"""

from __future__ import annotations

import argparse
import difflib
import json
from typing import Any

from .backend import load_state, provision_robot, run_app
from .blocks import PROVEN_BLOCKS
from .catalog import load_catalog, search_catalog, summarize_catalog
from .client import ShadowbotClient, ShadowbotOfflineError
from .spec import load_spec, validate_spec


def emit(payload: dict[str, Any]) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload.get("ok") else 1


def fail(command: str, exc: Exception, hint: str | None = None) -> int:
    err: dict[str, Any] = {"type": type(exc).__name__, "message": str(exc)}
    if hint:
        err["hint"] = hint
    return emit({"ok": False, "command": command, "error": err})


def extract_log_lines(logs: Any) -> list[str]:
    """尽力把任务日志提取成纯文本行，读不懂就返回空表（原始 logs 仍完整保留）。"""
    lines: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            msg = node.get("message") or node.get("msg") or node.get("content") or node.get("text")
            if isinstance(msg, str):
                lines.append(msg)
            else:
                for v in node.values():
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(logs)
    return lines


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        spec = load_spec(args.spec)
    except Exception as exc:
        return fail("validate", exc)
    issues, flow = validate_spec(spec)
    errors = [dict(i) for i in issues if i["level"] == "error"]
    warnings = [dict(i) for i in issues if i["level"] == "warning"]
    return emit({
        "ok": not errors,
        "command": "validate",
        "data": {
            "name": spec["name"],
            "steps": len(spec.get("steps", [])),
            "blocks": len(flow["blocks"]) if flow else 0,
            "errors": errors,
            "warnings": warnings,
        },
    })


def cmd_dump(args: argparse.Namespace) -> int:
    try:
        spec = load_spec(args.spec)
        issues, flow = validate_spec(spec)
        if flow is None:
            return emit({"ok": False, "command": "dump", "error": {
                "type": "SpecError", "message": "规格翻译失败",
                "issues": [dict(i) for i in issues],
            }})
    except Exception as exc:
        return fail("dump", exc)
    payload = {"ok": True, "command": "dump", "data": {"flow": flow, "blocks": len(flow["blocks"])}}
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(flow, f, ensure_ascii=False, indent=2)
        payload["data"]["out"] = args.out
        payload["data"].pop("flow")
    return emit(payload)


class SpecValidationFailed(Exception):
    def __init__(self, errors: list[dict[str, Any]]):
        self.errors = errors
        super().__init__(f"规格校验未通过，共 {len(errors)} 个错误")


def _build(args: argparse.Namespace) -> dict[str, Any]:
    spec = load_spec(args.spec)
    issues, flow = validate_spec(spec)
    errors = [dict(i) for i in issues if i["level"] == "error"]
    if errors or flow is None:
        raise SpecValidationFailed(errors)
    result: dict[str, Any] = {"name": spec["name"], "blocks": len(flow["blocks"]),
                              "warnings": [dict(i) for i in issues if i["level"] == "warning"]}
    if getattr(args, "dry_run", False):
        result["dry_run"] = True
        return result
    client = ShadowbotClient()
    built = provision_robot(
        client, spec["name"], spec.get("description", ""),
        flow["blocks"],
        force_repaste=getattr(args, "force_repaste", False),
        adopt=getattr(args, "adopt", False),
    )
    result.update(built)
    if getattr(args, "run_after", False):
        run = run_app(client, built["appId"], timeout_s=getattr(args, "timeout", 180))
        result["run"] = {k: v for k, v in run.items() if k != "logs"}
        result["run"]["log_lines"] = extract_log_lines(run.get("logs"))
        result["run"]["logs_raw"] = run.get("logs")
    return result


def _build_entry(args: argparse.Namespace, command: str) -> int:
    try:
        data = _build(args)
    except SpecValidationFailed as exc:
        return emit({"ok": False, "command": command, "error": {
            "type": "SpecValidationFailed", "message": str(exc), "errors": exc.errors,
        }})
    except ShadowbotOfflineError as exc:
        return fail(command, exc, hint="请先启动影刀客户端并登录")
    except Exception as exc:
        return fail(command, exc)
    ok = True if command == "build" else bool(data.get("run", {}).get("ok", True))
    return emit({"ok": ok, "command": command, "data": data})


def cmd_build(args: argparse.Namespace) -> int:
    return _build_entry(args, "build")


def cmd_build_run(args: argparse.Namespace) -> int:
    args.run_after = True
    return _build_entry(args, "build-run")


def cmd_run(args: argparse.Namespace) -> int:
    try:
        client = ShadowbotClient()
        app_id = args.app_id
        if not app_id:
            if not args.name:
                raise ValueError("run 需要 --app-id 或 --name")
            entry = load_state().get(args.name) or {}
            app_id = entry.get("appId")
            if not app_id:
                found = client.find_app_by_name(args.name)
                app_id = (found or {}).get("appId")
            if not app_id:
                raise ValueError(f"找不到名为 {args.name!r} 的应用")
        run = run_app(client, app_id, timeout_s=args.timeout)
    except ShadowbotOfflineError as exc:
        return fail("run", exc, hint="请先启动影刀客户端并登录")
    except Exception as exc:
        return fail("run", exc)
    return emit({"ok": run["ok"], "command": "run", "data": {
        "appId": app_id,
        "taskId": run["taskId"],
        "status": run["status"],
        "log_lines": extract_log_lines(run.get("logs")),
        "logs_raw": run.get("logs"),
    }})


def cmd_doctor(_args: argparse.Namespace) -> int:
    """环境自检：分清「环境问题」与「规格问题」。逐项检查，全过才算 ok。"""
    checks: list[dict[str, Any]] = []

    from .client import INSTANCE_FILE
    checks.append({"check": "instance_json", "ok": INSTANCE_FILE.exists(),
                   "detail": str(INSTANCE_FILE)})

    api_ok, api_detail = False, ""
    if INSTANCE_FILE.exists():
        try:
            client = ShadowbotClient(autolaunch=False)
            st = client.req("GET", "/api/v1/system/state", timeout=5)
            account = ((st.get("data") or {}).get("account") or {})
            api_ok = st.get("code") == 0
            api_detail = f"userId={account.get('userId')} nick={account.get('nickname') or account.get('userName')}"
        except Exception as exc:
            api_detail = str(exc)
    checks.append({"check": "operator_api", "ok": api_ok, "detail": api_detail})

    helper_ok, helper_detail = False, ""
    try:
        from .paste import ensure_paste_helper
        helper_detail = str(ensure_paste_helper())
        helper_ok = True
    except Exception as exc:
        helper_detail = str(exc)
    checks.append({"check": "paste_helper", "ok": helper_ok, "detail": helper_detail})

    studio = {"check": "studio_state", "ok": True, "detail": ""}
    if api_ok:
        try:
            cur = client.current_app()  # type: ignore[union-attr]
            studio["detail"] = f"当前 Studio 打开应用: {cur.get('name')}" if cur else "Studio 未打开应用"
        except Exception as exc:
            studio["detail"] = str(exc)
    else:
        studio["ok"] = False
        studio["detail"] = "API 不可达，跳过"
    checks.append(studio)

    catalog = load_catalog()
    mac_count = sum(1 for entry in catalog.values() if entry.get("in_mac_toolbox"))
    checks.append({
        "check": "block_catalog",
        "ok": len(catalog) > 0,
        "detail": (
            f"{len(catalog)} 个 Studio 积木，其中 {mac_count} 个在 macOS 工具箱"
            if catalog
            else "未找到本机影刀积木目录"
        ),
    })

    ok = all(c["ok"] for c in checks)
    return emit({"ok": ok, "command": "doctor", "data": {
        "checks": checks,
        "note": "锁屏状态在粘贴时由原生助手检测；其余检查项全部通过即可构建",
    }})


def cmd_catalog(args: argparse.Namespace) -> int:
    catalog = load_catalog()
    if not catalog:
        return emit({
            "ok": False,
            "command": "catalog",
            "error": {"type": "CatalogUnavailable", "message": "未找到本机影刀积木目录（/Applications/影刀.app）"},
        })
    if args.info:
        schema = catalog.get(args.info)
        if schema:
            return emit({"ok": True, "command": "catalog", "data": {**schema, "proven": args.info in PROVEN_BLOCKS}})
        close = difflib.get_close_matches(args.info, set(catalog) | set(PROVEN_BLOCKS), n=5, cutoff=0.5)
        return emit({
            "ok": False,
            "command": "catalog",
            "error": {
                "type": "BlockNotFound",
                "message": f"目录中不存在积木 {args.info!r}",
                "suggestions": close,
            },
        })
    if args.query or args.all:
        matches = search_catalog(catalog, query=args.query or "", include_all=args.all, limit=None)
        limit = max(0, args.limit)
        return emit({
            "ok": True,
            "command": "catalog",
            "data": {
                "query": args.query or "",
                "include_all": args.all,
                "total": len(matches),
                "items": matches[:limit],
            },
        })
    summary = summarize_catalog(catalog)
    summary["hint"] = "用 `catalog <关键词>` 搜索积木，或 `catalog --info <block.name>` 查看输入/输出参数详情"
    return emit({"ok": True, "command": "catalog", "data": summary})


def cmd_list(_args: argparse.Namespace) -> int:
    try:
        client = ShadowbotClient()
        apps = client.list_developed_apps()
    except ShadowbotOfflineError as exc:
        return fail("list", exc, hint="请先启动影刀客户端并登录")
    except Exception as exc:
        return fail("list", exc)
    state = load_state()
    managed = {v.get("appId") for v in state.values() if isinstance(v, dict)}
    return emit({"ok": True, "command": "list", "data": {
        "apps": [
            {
                "appId": a.get("appId"),
                "appName": a.get("appName"),
                "appStatus": a.get("appStatus"),
                "managedByAdapter": a.get("appId") in managed,
            }
            for a in apps
        ]
    }})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shadowbot_adapter", description="影刀 macOS RPA 机器人适配器")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="离线校验规格（不触碰影刀）")
    p.add_argument("spec")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("dump", help="输出翻译后的原生积木 JSON")
    p.add_argument("spec")
    p.add_argument("--out", help="写入文件而不是嵌入 stdout")
    p.set_defaults(fn=cmd_dump)

    p = sub.add_parser("build", help="创建/更新应用并粘贴积木、编译签名")
    p.add_argument("spec")
    p.add_argument("--force-repaste", action="store_true")
    p.add_argument("--adopt", action="store_true", help="接管同名的非适配器应用")
    p.add_argument("--dry-run", action="store_true", help="只校验翻译，不触碰影刀")
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("run", help="试运行应用并回收日志")
    p.add_argument("--app-id")
    p.add_argument("--name")
    p.add_argument("--timeout", type=int, default=180)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("build-run", help="build 后立即试运行并回收日志")
    p.add_argument("spec")
    p.add_argument("--force-repaste", action="store_true")
    p.add_argument("--adopt", action="store_true")
    p.add_argument("--timeout", type=int, default=180)
    p.set_defaults(fn=cmd_build_run)

    p = sub.add_parser("list", help="列出账号下的开发中应用")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("doctor", help="环境自检：API、粘贴助手、Studio 状态、积木目录")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("catalog", help="查询本机影刀积木目录与参数定义")
    p.add_argument("query", nargs="?", default="", help="搜索关键词（积木名/中文标题/描述）")
    p.add_argument("--info", help="查看指定积木的完整输入/输出参数")
    p.add_argument("--all", action="store_true", help="包含未列入 macOS 工具箱的 Studio 全部积木")
    p.add_argument("--limit", type=int, default=30, help="最多返回条数（默认 30）")
    p.set_defaults(fn=cmd_catalog)

    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except Exception as exc:  # 兜底，保证输出永远是 JSON
        return fail(args.command, exc)
