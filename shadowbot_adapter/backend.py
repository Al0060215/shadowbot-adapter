"""macOS 构建后端：应用供给（provision）、积木注入、编译验证、试运行闭环。

「宿主代写法」的 macOS 实现：

- 控制面（创建/打开/保存/关闭/运行）走影刀本地 Operator API；
- 内容面（积木写入）走 Studio 原生剪贴板粘贴协议；
- 编译与签名完全交还影刀 Studio 自己完成。

安全约定：适配器只重写在它登记簿（state.json）里记录过的应用。
遇到同名但非适配器创建的应用时拒绝覆盖，防止误伤用户手工搭的机器人，
除非显式传 ``adopt=True`` 接管。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .client import ShadowbotClient
from .paste import clear_studio_flow, paste_blocks_into_studio

STATE_DIR = Path.home() / ".shadowbot-adapter"
STATE_FILE = STATE_DIR / "state.json"

TERMINAL_STATUSES = {"succeeded", "completed", "failed", "stopped", "error", "canceled"}
SUCCESS_STATUSES = {"succeeded", "completed"}


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def flow_hash(blocks: list[dict[str, Any]]) -> str:
    """积木内容的稳定哈希（剥离随机 id），用于判断规格是否变化。"""
    import hashlib

    canonical = []
    for b in blocks:
        item = {k: v for k, v in b.items() if k != "id"}
        canonical.append(item)
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def is_flow_populated(robot_dir: Path) -> bool:
    """应用目录里是否已有非空流程（兼容创业版加密 main.pybx 与明文 main.py）。"""
    flow_file = robot_dir / ".dev" / "main.flow.json"
    main_py = robot_dir / "main.py"
    main_pybx = robot_dir / "main.pybx"
    if main_pybx.exists() and main_pybx.stat().st_size > 500:
        return True
    if main_py.exists() and main_py.stat().st_size > 250 and "def main(args):\n    pass" not in main_py.read_text(encoding="utf-8", errors="ignore"):
        return True
    if flow_file.exists():
        raw = flow_file.read_text(encoding="utf-8", errors="ignore").lstrip()
        if raw.startswith("{"):
            try:
                return len(json.loads(raw).get("blocks", [])) > 0
            except Exception:
                return len(raw) > 400
        return flow_file.stat().st_size > 400
    return False


def verify_compiled(robot_dir: Path, name: str) -> dict[str, Any]:
    """保存后校验编译产物，返回产物信息。编译失败抛异常。"""
    import py_compile

    main_py = robot_dir / "main.py"
    main_pybx = robot_dir / "main.pybx"
    if main_py.exists() and main_py.stat().st_size > 250:
        code = main_py.read_text(encoding="utf-8", errors="ignore")
        if "programing.undefined" in code:
            raise RuntimeError(f"{name} 编译产物含 programing.undefined，存在无法识别的积木")
        py_compile.compile(str(main_py), doraise=True)
        return {"kind": "main.py", "size": main_py.stat().st_size}
    if main_pybx.exists() and main_pybx.stat().st_size > 500:
        return {"kind": "main.pybx", "size": main_pybx.stat().st_size}
    pybx_size = main_pybx.stat().st_size if main_pybx.exists() else -1
    raise RuntimeError(f"{name} 保存后没有有效编译产物（main.pybx={pybx_size}B），积木可能没有被 Studio 接受")


def provision_robot(
    client: ShadowbotClient,
    name: str,
    description: str,
    blocks: list[dict[str, Any]],
    force_repaste: bool = False,
    adopt: bool = False,
) -> dict[str, Any]:
    """把积木流程供给到同名应用：创建或复用，必要时清空重贴，最后编译验证。

    返回 ``{"appId", "pasted", "skipped", "compiled", "hash"}``。
    """
    state = load_state()
    entry = state.get(name) or {}
    spec_hash = flow_hash(blocks)
    apps_dir = client.get_user_apps_dir()

    cur = client.current_app()
    apps = client.list_developed_apps()
    existing = next((a for a in apps if a.get("appName") == name), None)
    app_id: str | None = existing.get("appId") if existing else None

    # 安全闸：同名应用存在但不在登记簿里，且登记簿指向的不是它 → 拒绝覆盖
    if existing and entry.get("appId") != app_id and not adopt:
        raise RuntimeError(
            f"已存在名为 {name!r} 的应用（appId={app_id}），但它不是本适配器创建的。"
            "为避免误伤手工搭建的机器人，已拒绝覆盖。确认要接管请加 adopt=True / --adopt。"
        )

    if app_id:
        robot_dir = apps_dir / app_id / "xbot_robot"
        populated = is_flow_populated(robot_dir)
        if (
            populated
            and entry.get("appId") == app_id
            and entry.get("hash") == spec_hash
            and not force_repaste
        ):
            client.ensure_studio_closed()
            return {"appId": app_id, "pasted": False, "skipped": True, "hash": spec_hash,
                    "compiled": verify_compiled(robot_dir, name)}

    # 打开或创建应用
    if cur and app_id is not None and cur.get("appId") == app_id:
        client.update_info(name, description)
    else:
        client.ensure_studio_closed()
        if app_id:
            client.open_studio(app_id)
            client.wait_for_current_app(app_id)
        else:
            client.create_app(name, description)
            app_id = client.wait_for_current_app()
        client.update_info(name, description)
        time.sleep(3.0)

    assert app_id is not None
    robot_dir = apps_dir / app_id / "xbot_robot"

    # 已有内容则先清空（两轮清理，第二轮换坐标组）
    if is_flow_populated(robot_dir):
        clear_studio_flow()
        client.save_current()
        time.sleep(1.2)
        if is_flow_populated(robot_dir):
            clear_studio_flow(y_offsets=(145, 195, 255, 325), reps=15)
            client.save_current()
            time.sleep(1.2)
        if is_flow_populated(robot_dir):
            raise RuntimeError(f"{name} ({app_id}) 的既有流程两轮清理后仍未清空")

    # 粘贴积木 + Studio 自己保存编译（含一次换点击位置的重试）
    paste_blocks_into_studio(blocks)
    client.save_current()
    time.sleep(1.2)
    if not is_flow_populated(robot_dir):
        paste_blocks_into_studio(blocks, click_frac=(0.55, 0.45))
        client.save_current()
        time.sleep(1.2)

    compiled = verify_compiled(robot_dir, name)
    client.ensure_studio_closed()

    state[name] = {"appId": app_id, "hash": spec_hash, "updatedAt": int(time.time())}
    save_state(state)
    return {"appId": app_id, "pasted": True, "skipped": False, "hash": spec_hash, "compiled": compiled}


def run_app(client: ShadowbotClient, app_id: str, timeout_s: int = 180, log_limit: int = 200) -> dict[str, Any]:
    """试运行应用并回收状态与日志。返回 ``{"taskId", "status", "ok", "task", "logs"}``。"""
    client.ensure_studio_closed()
    task_id = client.start_task(app_id)
    deadline = time.time() + timeout_s
    final: dict[str, Any] = {}
    while time.time() < deadline:
        data = client.task_status(task_id)
        if data.get("status") in TERMINAL_STATUSES:
            final = data
            break
        time.sleep(2.0)
    if not final:
        raise RuntimeError(f"等待任务 {task_id} 结束超时（{timeout_s}s）")
    logs = client.task_logs(task_id, limit=log_limit)
    return {
        "taskId": task_id,
        "status": final.get("status"),
        "ok": final.get("status") in SUCCESS_STATUSES,
        "task": final,
        "logs": logs,
    }
