<img src="assets/icon.svg" width="64" height="64" alt="">

# RPA 机器人 · shadowbot_adapter

**macOS 影刀（ShadowBot）RPA 机器人的 AI 创建适配器。**

AI 用 JSON 描述需求（RobotSpec）→ 适配器翻译成影刀原生积木 → 本地 Operator API
创建应用 + Studio 剪贴板协议注入积木 → 影刀 Studio 自己编译签名 → 任务 API
试运行并回收日志，AI 按日志迭代。

```
用户需求 → spec.json → validate → build-run → 读日志 → 改 spec → 再来
```

## 架构总览

<details>
<summary>查看原始架构总览长图</summary>

![影刀 RPA 适配器架构与流程总览](assets/architecture-overview.png)

</details>

### 一、整体架构图

```mermaid
flowchart TD
  you["你 · 提出需求：用自然语言描述想实现的自动化任务"]
  agent["AI Agent · 理解并编排任务：读取 AGENTS.md 和 SPEC.md，生成 spec.json"]
  you --> agent
  agent --> adapter
  subgraph adapter ["shadowbot_adapter · 自动化适配器"]
    direction LR
    doctor["环境检查 doctor"]
    validate["规格校验 validate"]
    build["积木注入 build"]
    recover["运行与日志回收 build-run / run"]
    doctor ~~~ validate ~~~ build ~~~ recover
  end
  adapter --> studio["macOS 影刀客户端：创建机器人、编译签名、真机运行"]
  studio --> logs["运行结果与日志"]
  logs --> ok["成功：交付给你验收"]
  logs --> fail["失败：返回 AI 自动修复"]
  fail -.-> agent
```

AI 是建筑设计师，`spec.json` 是设计图纸，`shadowbot_adapter` 是施工队，影刀客户端是最终建成并投入使用的工厂。

### 二、完整操作流（5 步闭环）

```mermaid
flowchart LR
  step1["1. 提出需求"] --> step2["2. 检查环境 (doctor)"]
  step2 --> step3["3. 生成并校验规格 (catalog + validate)"]
  step3 --> step4["4. 构建与试跑 (build-run)"]
  step4 --> step5["5. 按日志修复与交付"]
```

1. 用自然语言说明要自动化的任务。
2. `doctor` 区分环境问题（Operator API、粘贴助手、影刀客户端）和规格问题。
3. AI 按 [SPEC.md](SPEC.md) 写成 RobotSpec；糖语法未覆盖的积木先用 `catalog` 查本机真实参数名，再 `validate` 做离线校验。
4. `build-run` 创建应用、注入积木、交给 Studio 编译签名，并试运行回收日志。
5. 看 JSON 信封里的 `run.status` 与 `run.log_lines`。失败就改规格重跑；成功则把机器人交给你验收。规格未改时会按 `hash` 跳过重贴。

### 三、AI 生成的 JSON 如何变成原生积木

最小规格把一条数据链路写成四个步骤：HTTP 请求 → 解析 JSON → 写入文件 → 弹窗通知。

```json
{
  "name": "数据助手",
  "description": "请求接口，解析 JSON，写入文件并通知",
  "steps": [
    {"op": "http", "url": "https://example.com/data.json", "method": "GET", "out": "resp"},
    {"op": "json_parse", "text": {"var": "resp.content"}, "out": "data"},
    {"op": "file_write", "path": "/tmp/data_assistant.txt", "content": {"expr": "str(data)"}, "overwrite": true},
    {"op": "notify", "message": "数据已写入本地文件", "level": "info"}
  ]
}
```

```mermaid
flowchart LR
  subgraph specSide ["spec.json"]
    direction TD
    specName["name: 数据助手"]
    specHttp["op: http"]
    specJson["op: json_parse"]
    specFile["op: file_write"]
    specNotify["op: notify"]
    specName --> specHttp --> specJson --> specFile --> specNotify
  end
  subgraph studioSide ["影刀 Studio 可视积木链"]
    direction TD
    blockHttp["HTTP 请求"]
    blockJson["解析 JSON"]
    blockFile["写入文件"]
    blockNotify["弹窗通知"]
    blockHttp --> blockJson --> blockFile --> blockNotify
  end
  specSide --> translated["shadowbot_adapter 翻译并注入"]
  translated --> studioSide
  studioSide --> born["Studio 创建、编译并签名，可在 Studio 内继续编辑"]
```

| spec.json | Studio 积木 |
|---|---|
| `http` | HTTP 请求 · `web_service.rest_request` |
| `json_parse` | 解析 JSON · `json.to_json` |
| `file_write` | 写入文件 · `file.write` |
| `notify` | 弹窗通知 · `dialog.show_notifycation` |

注入走 Studio 认可的 `<shadowbot id="blocks">` 剪贴板协议。保存时由影刀 Studio 自己编译并签名，适配器不伪造签名，也不改写受完整性校验保护的 `.dev/main.flow.json`。画布上的积木可以在 Studio 里继续查看和编辑。

### 四、自动修复闭环

```mermaid
flowchart TD
  edit["AI 编写 / 修改 JSON"]
  execute["适配器构建并运行"]
  decision{"运行成功？"}
  deliver["交付机器人给你"]
  repair["读日志定位并修复"]
  edit --> execute --> decision
  decision -->|成功| deliver
  decision -->|失败| repair
  repair --> edit
```

`build-run` 的输出是 JSON 信封。`run.status` 与 `run.log_lines` 足够定位失败步骤；按 [SPEC.md](SPEC.md) 一次只改一处，再跑同一条命令。

## 快速开始

```bash
git clone https://github.com/Al0060215/shadowbot-adapter.git
cd shadowbot-adapter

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
