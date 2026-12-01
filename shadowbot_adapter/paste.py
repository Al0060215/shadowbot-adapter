"""macOS 剪贴板注入：把积木数组按影刀原生 ``<shadowbot id="blocks">`` 协议写进系统剪贴板，
再用 Swift 编译的原生助手激活 Studio 设计器窗口、点击画布并 Cmd+V 粘贴。

该机制在科大讯飞十年杜邦双机器人上端到端验证过。影刀 Studio 只认自己
剪贴板格式里的积木，绕过它直接改 ``.dev/main.flow.json`` 会触发签名校验失败，
所以积木注入必须走这条「官方认可的入口」。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

CACHE_DIR = Path.home() / "Library" / "Caches" / "shadowbot-adapter"
PASTE_HELPER_BIN = CACHE_DIR / "studio_paste_helper"

SWIFT_PASTE_SOURCE = r"""
import AppKit
import CoreGraphics
import Foundation

if let sess = CGSessionCopyCurrentDictionary() as? [String: Any],
   let locked = (sess["CGSSessionScreenIsLocked"] as? NSNumber)?.intValue,
   locked == 1 {
    fputs("SCREEN_LOCKED\n", stderr)
    exit(3)
}

let env = ProcessInfo.processInfo.environment
let mode = env["MODE"] ?? "paste"
let fracX = Double(env["FRAC_X"] ?? "0.48") ?? 0.48
let fracY = Double(env["FRAC_Y"] ?? "0.45") ?? 0.45

if mode != "clear" {
    let htmlURL = URL(fileURLWithPath: env["CLIP_HTML"]!)
    let txtURL = URL(fileURLWithPath: env["CLIP_TXT"]!)
    let htmlData = try Data(contentsOf: htmlURL)
    let txtStr = try String(contentsOf: txtURL, encoding: .utf8)

    let pb = NSPasteboard.general
    pb.clearContents()
    pb.setData(htmlData, forType: .html)
    pb.setString(txtStr, forType: .string)
}

typealias StudioWin = (pid: Int32, x: Double, y: Double, w: Double, h: Double, score: Int)

func findStudioWindow(_ options: CGWindowListOption) -> StudioWin? {
    let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] ?? []
    var bestWin: StudioWin? = nil
    for w in list {
        let owner = w[kCGWindowOwnerName as String] as? String ?? ""
        let layer = w[kCGWindowLayer as String] as? Int ?? -1
        if owner != "影刀" || layer != 0 { continue }
        guard let bounds = w[kCGWindowBounds as String] as? [String: Any],
              let bx = (bounds["X"] as? NSNumber)?.doubleValue,
              let by = (bounds["Y"] as? NSNumber)?.doubleValue,
              let bw = (bounds["Width"] as? NSNumber)?.doubleValue,
              let bh = (bounds["Height"] as? NSNumber)?.doubleValue,
              bw >= 700, bh >= 400 else { continue }
        let pid = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0
        let name = w[kCGWindowName as String] as? String ?? ""
        var score = Int(bw * bh)
        if name.contains("设计器") { score += 100_000_000 }
        if bestWin == nil || score > bestWin!.score {
            bestWin = (pid, bx, by, bw, bh, score)
        }
    }
    return bestWin
}

var foundWin = findStudioWindow([.optionOnScreenOnly, .excludeDesktopElements])
if foundWin == nil {
    for app in NSWorkspace.shared.runningApplications where app.localizedName == "影刀" {
        app.unhide()
        app.activate(options: .activateIgnoringOtherApps)
    }
    for _ in 0..<6 {
        usleep(400_000)
        if let w = findStudioWindow([.optionOnScreenOnly, .excludeDesktopElements]) {
            foundWin = w
            break
        }
    }
}
if foundWin == nil {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    p.arguments = ["-a", "/Applications/影刀.app"]
    try? p.run()
    p.waitUntilExit()
    for _ in 0..<6 {
        usleep(400_000)
        if let w = findStudioWindow([.optionOnScreenOnly, .excludeDesktopElements]) {
            foundWin = w
            break
        }
    }
}
guard let win = foundWin else {
    fputs("No Shadowbot Studio window found via CGWindowList\n", stderr)
    exit(2)
}

NSRunningApplication(processIdentifier: win.pid)?.activate(options: .activateIgnoringOtherApps)
usleep(450_000)

func clickAt(x: Double, y: Double) {
    let pt = CGPoint(x: x, y: y)
    let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left)!
    let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left)!
    down.setIntegerValueField(.mouseEventClickState, value: 1)
    up.setIntegerValueField(.mouseEventClickState, value: 1)
    down.post(tap: .cghidEventTap)
    usleep(50_000)
    up.post(tap: .cghidEventTap)
}

func sendCmdKey(_ code: CGKeyCode) {
    let cmdDown = CGEvent(keyboardEventSource: nil, virtualKey: 55, keyDown: true)!
    cmdDown.flags = .maskCommand
    let down = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true)!
    down.flags = .maskCommand
    let up = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: false)!
    up.flags = .maskCommand
    let cmdUp = CGEvent(keyboardEventSource: nil, virtualKey: 55, keyDown: false)!
    cmdUp.flags = CGEventFlags(rawValue: 0)

    cmdDown.post(tap: .cghidEventTap)
    usleep(25_000)
    down.post(tap: .cghidEventTap)
    usleep(40_000)
    up.post(tap: .cghidEventTap)
    usleep(25_000)
    cmdUp.post(tap: .cghidEventTap)
}

func sendKey(_ code: CGKeyCode) {
    let down = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true)!
    let up = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: false)!
    down.flags = CGEventFlags(rawValue: 0)
    up.flags = CGEventFlags(rawValue: 0)
    down.post(tap: .cghidEventTap)
    usleep(40_000)
    up.post(tap: .cghidEventTap)
}

if mode == "clear" {
    let clearX = win.x + win.w * 0.48
    clickAt(x: clearX, y: win.y + win.h * 0.40)
    usleep(250_000)
    sendCmdKey(33) // Cmd+[ fold-all
    usleep(350_000)
    let rawOffsets = env["CLEAR_Y_OFFSETS"] ?? "135,175,225,285"
    let yOffsets = rawOffsets.split(separator: ",").compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
    let reps = Int(env["CLEAR_REPS"] ?? "12") ?? 12
    for i in 0..<reps {
        for dy in yOffsets {
            let xOff = (i % 2 == 0) ? 0.0 : 28.0
            clickAt(x: clearX + xOff, y: win.y + dy)
            usleep(75_000)
            sendKey(51)
            usleep(85_000)
        }
    }
    print("clear_ok pid=\(win.pid) reps=\(reps)")
} else {
    let cx = win.x + win.w * fracX
    let cy = win.y + win.h * fracY
    clickAt(x: cx, y: cy)
    usleep(300_000)
    sendCmdKey(9)
    print("paste_ok pid=\(win.pid) x=\(win.x) y=\(win.y) w=\(win.w) h=\(win.h)")
}
"""


def ensure_paste_helper() -> Path:
    """编译（或复用缓存的）Swift 粘贴助手二进制。源码变化时自动重编译。"""
    src_hash = hashlib.sha256(SWIFT_PASTE_SOURCE.encode()).hexdigest()[:16]
    marker = CACHE_DIR / f".hash-{src_hash}"
    if PASTE_HELPER_BIN.exists() and marker.exists():
        return PASTE_HELPER_BIN
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    src = CACHE_DIR / "studio_paste_helper.swift"
    src.write_text(SWIFT_PASTE_SOURCE, encoding="utf-8")
    res = subprocess.run(
        ["/usr/bin/swiftc", "-O", str(src), "-o", str(PASTE_HELPER_BIN)],
        capture_output=True, text=True, check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Swift 粘贴助手编译失败: rc={res.returncode} err={res.stderr}")
    for old in CACHE_DIR.glob(".hash-*"):
        old.unlink(missing_ok=True)
    marker.touch()
    return PASTE_HELPER_BIN


def _run_helper(env_extra: dict[str, str], expect: str) -> str:
    helper = ensure_paste_helper()
    env = os.environ.copy()
    env.update(env_extra)
    res = subprocess.run([str(helper)], env=env, capture_output=True, text=True, check=False)
    if res.returncode == 3 or "SCREEN_LOCKED" in res.stderr:
        raise RuntimeError("Mac 屏幕处于锁屏状态，请先解锁屏幕再运行。")
    if res.returncode != 0 or expect not in res.stdout:
        raise RuntimeError(f"原生助手执行失败: rc={res.returncode} out={res.stdout} err={res.stderr}")
    return res.stdout


def clipboard_payload(blocks: list[dict[str, Any]]) -> tuple[str, str]:
    """积木数组 → (剪贴板 HTML, 纯文本回退)。积木 id 剥离、补 ``__kind__=0``。"""
    clip_blocks = []
    for block in blocks:
        item = copy.deepcopy(block)
        item.pop("id", None)
        item["__kind__"] = 0  # Studio 标准积木类型
        clip_blocks.append(item)
    b64 = base64.b64encode(json.dumps(clip_blocks, ensure_ascii=False).encode("utf-8")).decode("ascii")
    payload = json.dumps({"version": "1.0.1", "contentType": 1, "data": b64}, ensure_ascii=False)
    html_str = f'<shadowbot id="blocks" style="display:none">{payload}</shadowbot>'
    plain_text = "\n".join(b["name"] for b in blocks)
    return html_str, plain_text


def paste_blocks_into_studio(blocks: list[dict[str, Any]], click_frac: tuple[float, float] = (0.48, 0.45)) -> None:
    html_str, plain_text = clipboard_payload(blocks)
    tmpdir = Path(tempfile.mkdtemp(prefix="shadowbot-clip-"))
    html_path = tmpdir / "blocks.html"
    txt_path = tmpdir / "blocks.txt"
    try:
        html_path.write_text(html_str, encoding="utf-8")
        txt_path.write_text(plain_text, encoding="utf-8")
        _run_helper({
            "MODE": "paste",
            "CLIP_HTML": str(html_path),
            "CLIP_TXT": str(txt_path),
            "FRAC_X": str(click_frac[0]),
            "FRAC_Y": str(click_frac[1]),
        }, expect="paste_ok")
        time.sleep(2.2)
    finally:
        for p in (html_path, txt_path):
            p.unlink(missing_ok=True)
        try:
            tmpdir.rmdir()
        except OSError:
            pass


def clear_studio_flow(y_offsets: tuple[int | float, ...] = (135, 175, 225, 285), reps: int = 12) -> None:
    """Cmd+[ 全部折叠后逐行点击加 Backspace，清空画布已有积木（重贴前用）。"""
    _run_helper({
        "MODE": "clear",
        "CLEAR_Y_OFFSETS": ",".join(str(y) for y in y_offsets),
        "CLEAR_REPS": str(reps),
    }, expect="clear_ok")
    time.sleep(0.8)
