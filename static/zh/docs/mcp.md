# AnyRival MCP 使用指南

AnyRival 是 Gingiris 出品的竞品研究与增长诊断工具。接上 AnyRival MCP 后，Claude Code、Cursor、Codex、Claude Desktop、VS Code、Windsurf 等 MCP 客户端可以直接发起 AnyRival 调研、读取报告。报告里每个数字都带来源链接、日期和置信度，缺的数据会写明缺失。

- 接入地址：`https://www.anyrival.com/mcp/`（Streamable HTTP）
- 认证：`Authorization: Bearer anl_mcp_...`（在 https://www.anyrival.com/zh/docs/mcp.html#key 创建密钥）
- 计费：网页、API 和同一账号下所有 MCP 密钥共用一个积分余额
- 带一键安装按钮的接入页：https://www.anyrival.com/zh/docs/mcp.html

## 给 AI 智能体的说明

如果用户让你接入 AnyRival，按以下步骤做：

1. 请用户在 https://www.anyrival.com/zh/docs/mcp.html#key 创建 MCP 密钥，由用户自己填进 MCP 客户端配置或环境变量。密钥以 `anl_mcp_` 开头。不要让用户把密钥贴在对话里，也不要把密钥写进项目文件或提交到代码库。
2. 按你所在的客户端，用下面「接入客户端」里的命令或配置添加服务器。地址要带结尾斜杠：`https://www.anyrival.com/mcp/`。
3. 工具在新会话开始时加载。请用户重启客户端或新开对话，再调用 `get_balance` 确认连上了。
4. 调用付费工具前，先调 `estimate_cost`，告诉用户要花多少积分。
5. 耗时长的任务会返回 `job_id`，每 30–60 秒用对应的读取工具查一次进度。读取免费。
6. 引用报告时保留证据编号、来源、日期和置信度。低置信度的内容不要说成事实。

## 5 分钟上手

1. 登录 https://www.anyrival.com，在 https://www.anyrival.com/zh/docs/mcp.html#key 创建 MCP 密钥。完整密钥只显示一次。
2. 按下面的方法接入客户端。
3. 新开一个对话，输入：「用 AnyRival 查一下我的积分余额。」
4. 再试：「用 AnyRival 快速扫描 linear.app，总结 3 条发现并附上来源。」这一步扣 15 积分，约 1 分钟。新账号注册送 30 积分。

## 接入客户端

把 `anl_mcp_YOUR_KEY` 换成你的密钥。

### Claude Code

```bash
claude mcp add --transport http anyrival https://www.anyrival.com/mcp/ \
  --header "Authorization: Bearer anl_mcp_YOUR_KEY"
```

用 `claude mcp list` 检查，然后新开一个会话。

### Cursor

创建密钥后点接入页上的「添加到 Cursor」按钮，或者把下面的配置加到 `~/.cursor/mcp.json`：

```json
{
  "mcpServers": {
    "anyrival": {
      "url": "https://www.anyrival.com/mcp/",
      "headers": { "Authorization": "Bearer anl_mcp_YOUR_KEY" }
    }
  }
}
```

Cursor 设置 → MCP 里 anyrival 旁边亮绿点，说明工具已加载。

### Codex

加到 `~/.codex/config.toml`：

```toml
[mcp_servers.anyrival]
url = "https://www.anyrival.com/mcp/"
bearer_token_env_var = "ANYRIVAL_MCP_KEY"
```

再在终端里设置密钥，例如 `export ANYRIVAL_MCP_KEY=anl_mcp_YOUR_KEY`。这一行不要写进 `config.toml`。

### Claude Desktop

Claude Desktop 的配置文件只能启动本地服务器，所以要通过 `mcp-remote` 中转（需要 Node.js 18+）。编辑 `~/Library/Application Support/Claude/claude_desktop_config.json`（macOS）或 `%APPDATA%\Claude\claude_desktop_config.json`（Windows）：

```json
{
  "mcpServers": {
    "anyrival": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://www.anyrival.com/mcp/", "--header", "Authorization:${ANYRIVAL_AUTH}"],
      "env": { "ANYRIVAL_AUTH": "Bearer anl_mcp_YOUR_KEY" }
    }
  }
}
```

完全退出再重新打开 Claude Desktop。

### VS Code（GitHub Copilot）

点接入页上的「添加到 VS Code」按钮，或者加到 `.vscode/mcp.json`。VS Code 首次启动时会让你输入密钥，并存在文件之外，所以这个文件可以放心提交：

```json
{
  "inputs": [
    { "type": "promptString", "id": "anyrival-key", "description": "AnyRival MCP key", "password": true }
  ],
  "servers": {
    "anyrival": {
      "type": "http",
      "url": "https://www.anyrival.com/mcp/",
      "headers": { "Authorization": "Bearer ${input:anyrival-key}" }
    }
  }
}
```

### Windsurf

加到 `~/.codeium/windsurf/mcp_config.json`：

```json
{
  "mcpServers": {
    "anyrival": {
      "serverUrl": "https://www.anyrival.com/mcp/",
      "headers": { "Authorization": "Bearer anl_mcp_YOUR_KEY" }
    }
  }
}
```

### 其他客户端

支持远程 MCP（Streamable HTTP）的客户端都能用：地址填 `https://www.anyrival.com/mcp/`，请求头带 `Authorization: Bearer anl_mcp_YOUR_KEY`。

## 工具

### 发起调研（扣积分）

| 工具 | 产出 | 积分 | 耗时 |
|---|---|---|---|
| `analyze_competitor(url, product_name?, lang?)` | 单个网站快速扫描：数据快照（SEO、搜索、社媒、官网）和 3 条带证据编号的初步发现 | 15 | 约 1 分钟 |
| `run_growth_audit(url, product_name?, lang?, benchmark_urls?)` | 你的产品对比 0–3 个标杆的增长诊断：结论卡、诊断、$1,000 冷启动方案和 30 天排期 | 110 | 约 10 分钟 |
| `run_growth_plan(own_url, competitor_urls, own_name?, lang?)` | 完整增长方案：1–3 个竞品的调研，加上执行方案，每个动作都写明预算、负责人、指标和停止条件 | 250 | 10–20 分钟 |
| `diagnose_oss_repo(repo, my_url?, lang?)` | 单个 GitHub 开源项目的增长诊断：Star 曲线和爆发日、每次爆发背后的帖子和发版、Star 用户构成、README 转化检查和 30 天发布计划。用 `get_report(job_id)` 读取 | 60 | 约 9 分钟 |

`lang` 可选 `en` 或 `zh`。`analyze_competitor`、`run_growth_audit` 和 `diagnose_oss_repo` 默认英文，`run_growth_plan` 默认中文。

### 读取结果（免费）

| 工具 | 用途 |
|---|---|
| `get_report_status(job_id)` | 查快速扫描进度：`running`、`completed` 或 `failed` |
| `get_report(job_id)` | 以 JSON 读取报告：发现、证据表（来源、日期、链接）、数据缺口；诊断和方案还有分数和结论卡 |
| `get_report_markdown(job_id)` | 以 Markdown 读取报告 |
| `get_growth_audit(job_id)` | 查询并读取增长诊断 |
| `get_growth_plan(job_id)` | 查询并读取增长方案：当前阶段、结论卡（一出来就能读）、分数和 Markdown |
| `list_my_reports()` | 列出你最近 50 份报告 |
| `share_report(job_id, enabled?, lang?)` | 给已完成的增长方案、增长诊断、开源诊断或快速扫描生成免登录分享链接（Pro 或 Team；完整报告须通过质量线，快速扫描完成后即可分享） |
| `browse_public_reports(category?, limit?, offset?)` | 先看公开样例报告，再决定要不要花积分跑新的（不需要密钥） |

### 账户（免费）

| 工具 | 用途 |
|---|---|
| `estimate_cost(task?, competitors?, pages?)` | 运行前查任务要多少积分；不传 `task` 返回完整价目表 |
| `get_balance()` | 查网页和所有密钥共用的余额 |
| `list_usage(limit?)` | 按时间倒序列出最近的扣费和退款 |

## 示例

**1 分钟摸清一个竞品**

> 用 AnyRival 快速扫描 notion.so，给我 3 条发现和来源，并标出哪些是低置信度。

智能体会调用 `analyze_competitor(url="notion.so", lang="zh")`，用 `get_report_status` 查进度，再读 `get_report_markdown`。

**诊断自己的产品**

> 用 AnyRival 给 myproduct.com 做增长诊断，对标 linear.app 和 height.app，先告诉我要多少积分。

智能体会先调 `estimate_cost(task="run_growth_audit")`，再调 `run_growth_audit(url="myproduct.com", benchmark_urls=["linear.app","height.app"], lang="zh")`，然后用 `get_growth_audit` 查到状态变成 `completed` 或 `below_bar`。

**拿到能直接执行的增长方案**

> 用 AnyRival 给 myproduct.com 做增长方案，竞品是 lovable.dev 和 bolt.new，结论卡出来就先给我看。

智能体会调用 `run_growth_plan(own_url="myproduct.com", competitor_urls=["lovable.dev","bolt.new"])`，再用 `get_growth_plan` 查进度。结论卡会先于完整报告出来。

## 积分与计费

- 一个余额：同一账号的网页、API 和所有 MCP 密钥共用积分，同一任务价格相同。
- 任务开始时预扣积分，失败自动全额退回。
- 增长诊断和增长方案没达到质量线（70 分且没有硬红线）也全额退回，任务状态为 `below_bar`。
- 读取报告、进度、余额、用量和价格都免费。
- 新账号送 30 积分。Pro $29/月含 350 积分；Team $99/月含 1,000 积分；单次充值 $15 起（150 积分）。详见 https://www.anyrival.com/zh/pricing.html。
- 每个 MCP 密钥可以设置每月积分上限，超出时返回 `KEY_BUDGET_EXCEEDED`。

## 错误码

| 错误 | 含义 | 处理 |
|---|---|---|
| `AUTH_REQUIRED` | 没带密钥、密钥写错或已撤销 | 检查 `Bearer anl_mcp_` 请求头，或新建密钥 |
| `INSUFFICIENT_CREDITS` | 余额不够这次任务 | 在定价页充值或订阅 |
| `KEY_BUDGET_EXCEEDED` | 超出这个密钥的每月上限 | 换一个密钥或调高上限 |
| `INVALID_ARGUMENT` | 网址或参数不合法 | 修正参数，例如 `competitor_urls` 要 1–3 个网站 |
| `NOT_FOUND` / `REPORT_NOT_FOUND` | 这个账号下没有该报告 | 检查 `job_id`，或调用 `list_my_reports` |
| `MARKDOWN_NOT_READY` | 任务还在跑 | 继续查进度 |
| `SERVER_ERROR` | 我们这边出错 | 重试；失败的付费任务会自动退积分 |

## 密钥与安全

- 每个客户端或设备单独建一个密钥，用客户端名字命名。
- 密钥只存哈希值，完整密钥只在创建时显示一次。
- 密钥泄露或设备丢失时，到 https://www.anyrival.com/zh/docs/mcp.html#key 撤销。用这个密钥的客户端会立刻失效，网页登录不受影响。
- 密钥只能读取自己账号的报告。公开样例报告是唯一共享的内容。

## 常见问题

**需要装什么吗？** 不需要在本地跑服务器，AnyRival 在线上运行；只有 Claude Desktop 需要 `mcp-remote` 这个小工具中转。

**MCP 比网页贵吗？** 不贵，同一任务在各个入口扣的积分一样。

**能在浏览器里看报告吗？** 能。通过 MCP 跑的报告也会出现在你 anyrival.com 账号里。

**找谁帮忙？** 加微信 15290810236，或到 https://gingiris.com 联系我们，附上 `job_id` 和出错的调用。
