# Gemini Exporter

批量导出你的 Google Gemini 全部对话历史，每条对话保存为一个 JSON 文件。

> **[English README](README.md)**

## 背景

主流 AI 聊天工具（ChatGPT、Claude 等）都提供了方便的批量导出功能，但 **Google Gemini 不行**。官方的 Google Takeout 导出的只是精简的 prompt-response 对，内容经常被截断，远不是完整的对话记录。

浏览器插件 [AI Chat Exporter](https://chromewebstore.google.com/detail/ai-chat-exporter/kelemnkmkfnoifepomdbiakpjmnfkgcl) 可以高质量地导出单条对话（感谢开发者！），但它需要你手动逐条打开、逐条导出——如果你有几百条对话，这根本不现实。

**Gemini Exporter 就是为了解决这个问题。** 它自动化整个流程：滚动侧边栏发现所有对话，然后驱动 AI Chat Exporter 插件逐条全选、导出——全程无需手动操作。最终每条对话生成一个 JSON 文件，方便备份、迁移或数据分析。

## 工作流程

通过 [Playwright](https://playwright.dev/python/) 以 CDP 协议连接本机 Chrome，配合 [AI Chat Exporter](https://chromewebstore.google.com/detail/ai-chat-exporter/kelemnkmkfnoifepomdbiakpjmnfkgcl) 插件完成实际导出：

1. **第一阶段 — 发现** — 滚动 Gemini 侧边栏，收集所有对话链接
2. **第二阶段 — 导出** — 逐条打开对话，用插件全选消息并导出为 JSON

每条对话保存为 `gemini_export/{对话ID}.json`。

## 环境要求

- **Python 3.8+**
- **Playwright** — `pip install playwright && playwright install chromium`
- **Google Chrome**
- **[AI Chat Exporter](https://chromewebstore.google.com/detail/ai-chat-exporter/kelemnkmkfnoifepomdbiakpjmnfkgcl)** Chrome 插件
- 已登录 [Gemini](https://gemini.google.com/app) 的 Google 账号

## 快速开始

### 1. 以远程调试模式启动 Chrome

```bash
# Windows
"C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222

# macOS
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome --remote-debugging-port=9222

# Linux
google-chrome --remote-debugging-port=9222
```

> 启动后不要再用普通方式打开第二个 Chrome 窗口，否则会冲突。

### 2. 准备 Gemini

- 在刚才启动的 Chrome 中打开 https://gemini.google.com/app
- 登录你的 Google 账号
- **手动展开左侧对话边栏**（如果是收起状态，点击汉堡菜单展开）

### 3. 运行导出脚本

```bash
pip install -r requirements.txt
python gemini_exporter.py
```

脚本会自动滚动侧边栏收集链接，然后逐条导出。

## 命令行参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--cdp-port` | `9222` | Chrome DevTools Protocol 端口 |
| `--output-dir` | `gemini_export` | JSON 文件保存目录 |
| `--timeout` | `120` | 单条对话最大等待时间（秒） |
| `--no-confirm` | 关闭 | 跳过「按 Enter 开始」的确认提示 |
| `--only-id` | — | 仅导出指定 ID 的对话 |
| `--no-skip` | 关闭 | 即使 JSON 已存在也重新导出 |

**示例：**

```bash
# 使用不同端口和输出目录
python gemini_exporter.py --cdp-port 9223 --output-dir my_export

# 仅导出单条对话（测试用）
python gemini_exporter.py --only-id abc123def456 --no-confirm

# 全部重新导出，超时延长到 180 秒
python gemini_exporter.py --timeout 180 --no-skip
```

## 输出说明

- **导出文件：** `gemini_export/{对话ID}.json`
- **失败报告：** 若有未导出的对话，链接会保存到 `gemini_export/failed_export_links_YYYYMMDD_HHMMSS.txt`，可手动打开链接用插件导出。

## 常见问题

| 问题 | 解决方法 |
|------|----------|
| `Cannot connect to localhost:9222` | 确保 Chrome 已用 `--remote-debugging-port=9222` 启动，不要同时打开普通 Chrome 窗口 |
| 没有发现对话 | 运行前手动展开左侧对话边栏，确保能看到对话列表 |
| 插件按钮未检测到 | 确认已安装 AI Chat Exporter 插件并已启用，在 Gemini 对话页应能看到 SELECT / EXPORT 按钮 |
| 对话卡住 / 超时 | 部分页面（如含 Canvas 的对话）可能卡住，脚本会自动跳过并记录。失败链接保存在报告文件中供手动重试 |
| 再次运行 | 默认会跳过已存在的 JSON 文件，可以安全重跑，只处理新增或之前失败的对话 |

## 免责声明

本工具**仅用于导出用户自己的对话数据**。用户需自行遵守 [Google 服务条款](https://policies.google.com/terms)。作者不对任何滥用行为负责。

## 许可证

[MIT](LICENSE)
