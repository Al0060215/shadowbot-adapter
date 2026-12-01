"""影刀本地 Operator API 客户端（macOS）。

影刀客户端运行后在本机 ``127.0.0.1:5000`` 暴露 Operator API，
令牌存于 ``~/Library/Application Support/Shadowbot/shadowbot-cli/instance.json``。
该 API 负责控制面：创建/打开应用、保存编译、同步关闭、启动任务、读取日志。
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SHADOWBOT_ROOT = Path.home() / "Library" / "Application Support" / "Shadowbot"
INSTANCE_FILE = SHADOWBOT_ROOT / "shadowbot-cli" / "instance.json"
USERS_DIR = SHADOWBOT_ROOT / "users"
SHADOWBOT_APP = "/Applications/影刀.app"


class ShadowbotOfflineError(RuntimeError):
    """影刀客户端未运行或本地 API 不可达。"""


def launch_shadowbot() -> None:
    subprocess.run(["/usr/bin/open", "-a", SHADOWBOT_APP], check=False, capture_output=True)


class ShadowbotClient:
    def __init__(self, autolaunch: bool = True) -> None:
        if not INSTANCE_FILE.exists():
            if autolaunch:
                launch_shadowbot()
                deadline = time.time() + 20
                while time.time() < deadline and not INSTANCE_FILE.exists():
                    time.sleep(1.0)
            if not INSTANCE_FILE.exists():
                raise ShadowbotOfflineError(
                    f"找不到 {INSTANCE_FILE}。请先启动影刀客户端并登录，再重试。"
                )
        inst = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        self.base_url = f"http://{inst.get('hostname', '127.0.0.1')}:{inst.get('port', 5000)}"
        token = inst["token"]
        self.headers = {
            "Authorization": f"Bearer {token}",
            "X-Token": token,
            "Content-Type": "application/json",
        }

    def req(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, headers=self.headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            try:
                return json.loads(raw)
            except Exception:
                raise RuntimeError(f"HTTP {exc.code} on {method} {path}: {raw}") from exc
        except urllib.error.URLError as exc:
            raise ShadowbotOfflineError(f"影刀本地 API 不可达（{self.base_url}）：{exc.reason}") from exc

    def ping(self) -> bool:
        try:
            res = self.req("GET", "/api/v1/system/state", timeout=5)
            return res.get("code") == 0
        except (ShadowbotOfflineError, RuntimeError):
            return False

    # ------------------------------------------------------------------
    # 应用生命周期
    # ------------------------------------------------------------------

    def current_app(self) -> dict[str, Any] | None:
        cur = self.req("GET", "/api/v1/operator/app/current")
        return cur.get("data") if cur.get("code") == 0 else None

    def ensure_studio_closed(self, timeout_s: int = 20) -> None:
        if self.current_app():
            self.req("POST", "/api/v1/operator/app/current/sync-close", {})
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                if not self.current_app():
                    return
                time.sleep(0.5)
            raise RuntimeError(f"Studio 在 {timeout_s}s 内没有关闭")

    def list_developed_apps(self) -> list[dict[str, Any]]:
        all_items: list[dict[str, Any]] = []
        page = 1
        max_pages = 20
        while page <= max_pages:
            res = self.req("GET", f"/api/v1/apps?appType=developed&page={page}&pageSize=50")
            data = res.get("data") or {}
            items = data.get("items") or []
            all_items.extend(items)
            total_pages = int(data.get("pages") or 1)
            if page >= total_pages or not items:
                break
            page += 1
        return all_items

    def find_app_by_name(self, name: str) -> dict[str, Any] | None:
        for app in self.list_developed_apps():
            if app.get("appName") == name:
                return app
        return None

    def get_user_apps_dir(self) -> Path:
        st = self.req("GET", "/api/v1/system/state")
        user_id = ((st.get("data") or {}).get("account") or {}).get("userId")
        if not user_id:
            raise RuntimeError(f"无法从 system/state 确定登录用户: {st}")
        return USERS_DIR / str(user_id) / "apps"

    def create_app(self, name: str, description: str) -> dict[str, Any]:
        res = self.req(
            "POST",
            "/api/v1/operator/app/create/custom-pc",
            {"name": name, "description": description, "openStudio": True},
        )
        if res.get("code") != 0:
            raise RuntimeError(f"创建应用失败: {res}")
        return res

    def open_studio(self, app_id: str) -> None:
        res = self.req("POST", "/api/v1/operator/app/open-studio", {"appId": app_id})
        if res.get("code") != 0:
            raise RuntimeError(f"打开应用 {app_id} 失败: {res}")

    def update_info(self, name: str, description: str) -> None:
        self.req("POST", "/api/v1/operator/app/current/update-info", {"name": name, "description": description})

    def save_current(self) -> dict[str, Any]:
        res = self.req("POST", "/api/v1/operator/app/current/save")
        if res.get("code") != 0:
            raise RuntimeError(f"Studio 保存失败: {res}")
        return res

    def wait_for_current_app(self, expected_app_id: str | None = None, timeout_s: int = 25) -> str:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            cur = self.current_app()
            app_id = (cur or {}).get("appId")
            if app_id and (expected_app_id is None or app_id == expected_app_id):
                return app_id
            time.sleep(0.5)
        raise RuntimeError(f"等待 Studio 打开应用 {expected_app_id or '(新应用)'} 超时")

    # ------------------------------------------------------------------
    # 任务运行
    # ------------------------------------------------------------------

    def start_task(self, app_id: str) -> str:
        res = self.req("POST", "/api/v1/tasks", {"appId": app_id, "appType": "developed"})
        if res.get("code") != 0:
            raise RuntimeError(f"启动任务失败: {res}")
        task_id = (res.get("data") or {}).get("taskId")
        if not task_id:
            raise RuntimeError(f"任务接口没有返回 taskId: {res}")
        return task_id

    def task_status(self, task_id: str) -> dict[str, Any]:
        return (self.req("GET", f"/api/v1/tasks/{task_id}").get("data")) or {}

    def task_logs(self, task_id: str, limit: int = 200) -> Any:
        return self.req("GET", f"/api/v1/tasks/{task_id}/logs?cursor=0&limit={limit}").get("data")
