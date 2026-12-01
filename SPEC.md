# RobotSpec 规格说明书（AI 写给 shadowbot_adapter 的需求格式）

这份文档是 AI 与适配器之间的合同。AI 把用户需求写成一份 RobotSpec JSON，
适配器负责翻译、注入、编译、试运行。你（AI）只需要掌握这一份格式。

## 工作流闭环

```
1. 写 spec.json
2. python3 -m shadowbot_adapter validate spec.json   # 离线校验，有错改错
3. python3 -m shadowbot_adapter build-run spec.json  # 建应用+贴积木+编译+试运行+回收日志
4. 读输出里的 run.log_lines / run.status，失败就改 spec 再跑第 3 步
```

环境出问题（API 不可达、粘贴助手编译失败）时先跑
`python3 -m shadowbot_adapter doctor` 分清是环境问题还是规格问题。

所有命令输出都是 JSON 信封：`{"ok": bool, "command": ..., "data"|"error": ...}`。
`--force-repaste` 强制重贴；同名手工应用需要 `--adopt` 才会接管。

## 顶层格式

```json
{
  "name": "机器人名称（影刀应用名，必填）",
  "description": "一句话描述",
  "steps": [ ... ]
}
```

`steps` 是按顺序执行的步骤数组，每一步两种写法：

- **糖语法**：`{"op": "<操作>", ...参数}` —— 高频操作的简写（推荐）
- **原生积木**：`{"block": "family.name", "inputs": {...}, "outputs": {...}}` —— 全能逃生舱

## 语义值（inputs 里每个参数的写法）

| 写法 | 含义 | 例子 |
|---|---|---|
| `{"text": "s"}` 或裸字符串 `"s"` | 字面文本 | `"https://a.com"` |
| `{"var": "x"}` | 引用变量（支持点路径 `resp.content`） | `{"var": "resp.content"}` |
| `{"expr": "py"}` | Python 表达式，运行时求值 | `{"expr": "f'{a}-{b}'"}` |
| `true` / `false` / 数字 | 类型化字面量（编译为表达式） | `true` → `13:True` |
| JSON 数组 `["a","b"]` | 列表字面量（编译为 Python 表达式） | 常用于 forin 的 list |
| `{"raw": "10:..."}` | 影刀内部编码直写（基本不用） | |

注意：裸 JSON 对象 `{"a": 1}` 会被当成语义对象解析并报错（防笔误），
字典请用 `{"expr": "{'a': 1}"}` 或 `dict_create`/`dict_set` 搭建。

表达式沙箱里可直接用 Python 语法（f-string、列表推导、下标），标准库模块需
`__import__('json')` 这样内联引入。

## outputs 写法

糖语法用 `out` / `name` 等字段指定输出变量名。原生积木里：

```json
"outputs": {"http_response": "resp"}            // 简写：输出键 → 变量名
"outputs": {"http_response": {"name": "resp"}}  // 完整写法，等价
```

## 糖语法速查表

### 基础

| op | 参数 | 说明 |
|---|---|---|
| `comment` | `text` | 注释，不执行 |
| `log` | `text`, `level`(info/warning/error/debug) | 打日志，迭代排错主要靠它 |
| `set` | `name`, `value`(语义值), `type`(可选) | 定义变量。type 省略时自动推断（文本→str、数组→list、数字→int/float、可静态求值的表达式字面量也能推断）；推断不了时退回 any，不放心就显式写 |
| `region` / `endregion` | `title` | 画布分区，纯组织用途 |
| `notify` | `message`, `level`, `timeout` | 系统通知弹窗 |

### 流程控制（必须配对，校验器会查）

| op | 参数 | 说明 |
|---|---|---|
| `if` | `left`, `operator`, `right` | 条件开启。运算符：`==` `!=` `<` `<=` `>` `>=` |
| `elseif` / `else` / `endif` | 同 if / 无 / 无 | 分支中间与收尾 |
| `forin` | `list`, `item`, `index`(可选) | 遍历列表，循环变量名为 item |
| `endloop` | 无 | 循环收尾 |
| `try` / `catch` / `endtry` | / `exception`(变量名) / | 异常保护（原生 `programing.finally` 也纳入配对校验）。catch 里务必 log 打印 exception |
| `raise` | `reason` | 抛异常终止 |
| `exit` | 无 | 立即结束机器人 |
| `if_file_missing` / `if_file_exists` | `path`, `directory`(可选 bool) | 条件开启块：文件/目录不存在/存在时进分支，配 `endif`/`else` |

注：`region` / `endregion` 与 macOS 工具箱中的循环/条件原生积木（如 `web.element.foreach_element`、`web.browser.element_display` 等）同样纳入栈式配对校验。

### 数据与 IO

| op | 参数 | 说明 |
|---|---|---|
| `http` | `url`, `method`(默认GET), `headers`, `body`, `timeout`, `out` | HTTP 请求，输出变量含 `.content` `.status_code` 等属性 |
| `json_parse` | `text`, `out` | JSON 文本 → 对象 |
| `json_stringify` | `obj`, `out` | 对象 → JSON 文本 |
| `dict_create` / `dict_set` | `out` / `dict`,`key`,`value` | 字典 |
| `list_create` / `list_append` | `out` / `list`,`elem` | 列表 |
| `file_read` | `path`, `out`, `encoding` | 读文本文件 |
| `file_write` | `path`, `content`, `overwrite`, `new_line`, `encoding` | 写文件 |
| `dir_make` | `path` | 建目录（先 `if_file_missing` 判断） |
| `run_command` | `command`, `cwd`, `out`, `err`, `code` | 跑 shell 命令，三个输出变量 |

## 原生积木逃生舱

糖语法覆盖不了的积木（浏览器、Excel、邮件、OCR……）用原生写法：

```json
{"block": "email.send_email", "inputs": {
  "sender": "a@qq.com", "to": "b@163.com", "subject": {"var": "subj"},
  "body": {"var": "html"}, "body_is_html": true,
  "smtp_server": "smtp.qq.com", "smtp_port": "465", "use_ssl": true,
  "user_name": "a@qq.com", "password": {"var": "auth_code"}
}}
```

**字段名必须和影刀 Studio 画布上的积木参数一致，不要凭印象瞎猜**。先用目录命令查本机影刀里的真实参数名、默认值与枚举项：

```bash
python3 -m shadowbot_adapter catalog                      # 查看模块概览
python3 -m shadowbot_adapter catalog excel                # 按关键词搜积木（加 --all 搜全部）
python3 -m shadowbot_adapter catalog --info email.send_email   # 查看精确 inputs / outputs
```

`validate` 也会自动对照本机影刀积木目录检查未知积木名和未知输入/输出键，并给出 warning（不阻断），未端到端验证过的积木仍必须靠 `build-run` 试跑确认。

已端到端验证过的积木（macOS 影刀）：
`programing.*`（variable/log/region/endregion/comment/try/catch/endtry/raise）、
`dialog.show_notifycation`（拼写确实如此）、`web_service.rest_request`、
`json.to_json`/`json.to_text`、`dictionary.create`/`dictionary.set`、
`list.create`/`list.append_or_insert`、`file.write`/`file.read`/`file.if_exist`、
`dir.if_exist`/`dir.make`、`workflow.*`（if/elseif/else/endif/forin/endloop）、
`system.run_dos_command`、`process.exit`、`email.send_email`。

## 写规格的经验法则

1. **关键节点打日志**：`[启动]` `[步骤x完成]` `[失败原因]`，迭代时全靠 log_lines 定位。
2. **容易失败的网络/文件操作用 try/catch 包住**，catch 第一块就
   `{"op": "log", "text": {"expr": "str(fetch_err)"}, "level": "error"}`。
3. **变量先定义后使用**，校验器按线性顺序检查；表达式里的自由变量查不到，自己留意。
4. **机器人做完要自我核验**：写完文件读回来比对、检查命令 exit_code，
   不符就 `raise` —— 这样 `run.status` 直接告诉你是 failed，不用猜。
5. **一次只改一处再重跑**：build-run 输出里有 `hash`，spec 不变时会跳过重贴（`skipped: true`），
   迭代成本很低。

## macOS 与 Windows 的差异（为什么格式长这样）

- macOS 没有 Windows 影刀 6.x 的 Studio MCP（`flow.edit_blocks` 那套），积木注入走
  Studio 原生剪贴板协议；输出变量名**可以自定义**（不像 MCP 那样写死）。
- macOS 编译产物是普通 Python，**没有块级作用域**：try/for 里定义的变量外面能用
  （Windows MCP 经验里"作用域不逃逸"在此不适用，已实测）。
- Windows 机器请直接用 [wn0x00/xbot-cli](https://github.com/wn0x00/xbot-cli)，
  不要本适配器。
