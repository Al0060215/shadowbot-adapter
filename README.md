<img src="assets/icon.svg" width="64" height="64" alt="">

# RPA 机器人 · shadowbot_adapter

**macOS 影刀（ShadowBot）RPA 机器人的 AI 创建适配器。**

AI 用 JSON 描述需求（RobotSpec）→ 适配器翻译成影刀原生积木 → 本地 Operator API
创建应用 + Studio 剪贴板协议注入积木 → 影刀 Studio 自己编译签名 → 任务 API
试运行并回收日志，AI 按日志迭代。

```
用户需求 → spec.json → validate → build-run → 读日志 → 改 spec → 再来
```

## 快速开始

```bash
cd /Users/zhanghuaijun/.t3/projects/rpa

# 1. 离线校验规格（不触碰影刀）
python3 -m shadowbot_adapter validate examples/hello_smoke.json

# 2. 构建 + 试运行 + 回收日志（需要影刀客户端已登录运行）
python3 -m shadowbot_adapter build-run examples/hello_smoke.json

# 3. 其它命令
python3 -m shadowbot_adapter doctor                     # 自检本机 API / 助手 / 积木目录
python3 -m shadowbot_adapter catalog excel              # 查本机影刀支持的积木（--info 看参数）
python3 -m shadowbot_adapter dump spec.json             # 看翻译出的原生积木
python3 -m shadowbot_adapter run --name 机器人名         # 只重跑，不重建
python3 -m shadowbot_adapter list                       # 列出账号应用
```

所有命令输出 JSON 信封，AI 可直接解析。写规格的完整格式见 **[SPEC.md](SPEC.md)**，
现成示例在 `examples/`。

## 工作原理（宿主代写法）

| 层 | 通道 | 说明 |
|---|---|---|
| 控制面 | 影刀本地 Operator API（127.0.0.1:5000） | 创建/打开/保存/关闭应用、启动任务、读日志 |
| 内容面 | Studio 原生 `<shadowbot id="blocks">` 剪贴板协议 | 积木经系统剪贴板粘贴进画布，是 Studio 认可的入口 |
| 编译签名 | 影刀 Studio 自己 | `/current/save` 触发，适配器不伪造签名，机器人「合法出生」 |

为什么不直接写 `.dev/main.flow.json`：那是加密文件且受 `package.sigstore`
完整性校验保护，外部改写会被判「应用文件已损坏」。

## 平台边界

- **macOS**：本适配器。已实测 macOS 影刀没有 Windows 版的 Studio MCP
  （`flow.edit_blocks` 那套），剪贴板路线是 macOS 上唯一的程序化建流通道。
- **Windows**：直接用 [wn0x00/xbot-cli](https://github.com/wn0x00/xbot-cli)（成熟 CLI，
  覆盖创建/编辑/运行全流程），配合 [herouu/shadowbot-visual-flow](https://github.com/herouu/shadowbot-visual-flow)
  的建流经验。本适配器的结构配对校验、迭代闭环设计即借鉴自它们。

## 安全约定

- 适配器只重写它登记过的应用（`~/.shadowbot-adapter/state.json`）。
  同名手工机器人默认拒绝覆盖，需显式 `--adopt`。
- 积木粘贴期间会短暂驱动鼠标键盘（激活 Studio 窗口点击画布），
  屏幕锁定时会拒绝执行并报错。

## 目录结构

```
shadowbot_adapter/   # 适配器包（stdlib only，无第三方依赖）
  values.py          # 语义值 → 10:/11:/13: 编码
  blocks.py          # 积木工厂 + 糖语法 + 已验证积木清单
  catalog.py         # 本机影刀积木目录与参数 Schema 提取
  spec.py            # 离线校验：结构配对 / 变量先定义后使用 / 原型与参数提示
  translate.py       # RobotSpec → 原生积木流程
  client.py          # Operator API 客户端
  paste.py           # Swift 剪贴板粘贴助手
  backend.py         # 供给管线 + 编译验证 + 试运行闭环
  cli.py             # 命令行入口
examples/            # 示例规格（hello_smoke 已通过端到端冒烟）
tests/               # 离线单元测试：python3 -m unittest discover -s tests
SPEC.md              # RobotSpec 格式合同（AI 读这份）
```

Created in [T3 Code](https://t3.codes).
