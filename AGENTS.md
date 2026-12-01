# AGENTS.md — `shadowbot_adapter` 项目规范

本仓库提供 **macOS 影刀（ShadowBot）RPA 机器人的 AI 创建适配器**（纯 Python 标准库，无第三方依赖）。

## 平台边界

- **macOS**：使用本仓库 `python3 -m shadowbot_adapter ...`。控制面走本地 Operator API（`127.0.0.1:5000`），内容面走 Studio 原生 `<shadowbot id="blocks">` 剪贴板协议，保存编译与签名交还影刀 Studio 自己完成。不要直接修改 `.dev/main.flow.json`。
- **Windows**：不要使用本适配器，直接用 [wn0x00/xbot-cli](https://github.com/wn0x00/xbot-cli)。

## AI 建流标准闭环

1. 首次或构建失败排查环境时，先运行：
   ```bash
   python3 -m shadowbot_adapter doctor
   ```
2. 编写规格前先阅读 [SPEC.md](SPEC.md)。用到糖语法未覆盖的原生积木时，先用 `catalog` 查本机影刀的真实积木名与参数键，不要猜测：
   ```bash
   python3 -m shadowbot_adapter catalog <关键词>
   python3 -m shadowbot_adapter catalog --info <block.name>
   ```
3. 将用户需求写成 `RobotSpec` JSON 后，先做离线校验（不触碰影刀）：
   ```bash
   python3 -m shadowbot_adapter validate <spec.json>
   ```
4. 校验无 error 后执行构建与试运行，根据返回的 JSON 信封中 `data.run.status` 和 `data.run.log_lines` 迭代修改规格（`hash` 未变会自动跳过重贴）：
   ```bash
   python3 -m shadowbot_adapter build-run <spec.json>
   ```

## 安全红线

- 适配器只覆盖 `~/.shadowbot-adapter/state.json` 中登记的受管应用。遇到同名但非适配器创建的应用时默认拒绝覆盖。
- **未经用户明确授权，严禁使用 `--adopt` 接管用户手工搭建的机器人。**
- 粘贴期间会激活影刀 Studio 窗口并发送键鼠事件；Mac 锁屏时会拒绝执行。
