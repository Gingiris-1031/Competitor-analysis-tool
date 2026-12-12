# AnyRival MCP guide

AnyRival is a competitor research and growth diagnosis tool made by Gingiris. The AnyRival MCP server lets Claude Code, Cursor, Codex, Claude Desktop, VS Code, Windsurf or any MCP client run AnyRival research and read the reports. Every figure in a report carries a source link, a date and a confidence level, and missing data is marked as missing.

- Endpoint: `https://www.anyrival.com/mcp/` (Streamable HTTP)
- Auth: `Authorization: Bearer anl_mcp_...` (create a key at https://www.anyrival.com/docs/mcp.html#key)
- Billing: one credit balance shared by the web app, the API and every MCP key of the account
- Setup page with one-click buttons: https://www.anyrival.com/docs/mcp.html

## Notes for AI agents

If a user asked you to connect AnyRival, follow these steps:

1. Ask the user to create an MCP key at https://www.anyrival.com/docs/mcp.html#key and put it into their MCP client config or an environment variable themselves. The key starts with `anl_mcp_`. Never ask the user to paste the key into the chat, and do not store it in project files or commit it.
2. Add the server with the command or config for the client you run in (see "Connect your client"). Use the URL with the trailing slash: `https://www.anyrival.com/mcp/`.
3. Tools load when a new session starts. Tell the user to restart the client or open a new chat, then call `get_balance` to confirm the connection.
4. Before running a paid tool, call `estimate_cost` and tell the user how many credits it will use.
5. Long jobs return a `job_id`. Poll the matching read tool every 30–60 seconds. Reading is free.
6. When you quote a report, keep its evidence IDs, sources, dates and confidence levels. Do not present low-confidence items as facts.

## Quickstart (5 minutes)

1. Sign in at https://www.anyrival.com and create an MCP key at https://www.anyrival.com/docs/mcp.html#key. The full key is shown once.
2. Connect your client (below).
3. Start a new chat and ask: "Use AnyRival to check my credit balance."
4. Then try: "Use AnyRival to quick-scan linear.app and summarize the 3 findings with their sources." This costs 15 credits and takes about a minute. New accounts start with 30 free credits.

## Connect your client

Replace `anl_mcp_YOUR_KEY` with your key.

### Claude Code

```bash
claude mcp add --transport http anyrival https://www.anyrival.com/mcp/ \
  --header "Authorization: Bearer anl_mcp_YOUR_KEY"
```

Check it with `claude mcp list`, then start a new session.

### Cursor

Use the "Add to Cursor" button on https://www.anyrival.com/docs/mcp.html after creating a key, or add this to `~/.cursor/mcp.json`:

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

A green dot next to "anyrival" in Cursor Settings → MCP means the tools loaded.

### Codex

Add to `~/.codex/config.toml`:

```toml
[mcp_servers.anyrival]
url = "https://www.anyrival.com/mcp/"
bearer_token_env_var = "ANYRIVAL_MCP_KEY"
```

Then set the key in your shell, for example `export ANYRIVAL_MCP_KEY=anl_mcp_YOUR_KEY`. Keep the export line out of `config.toml`.

### Claude Desktop

Claude Desktop's config file starts local servers, so connect through `mcp-remote` (needs Node.js 18+). Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `%APPDATA%\Claude\claude_desktop_config.json` (Windows):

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

Quit and reopen Claude Desktop.

### VS Code (GitHub Copilot)

Use the "Add to VS Code" button on the setup page, or add to `.vscode/mcp.json`. VS Code asks for the key on first start and stores it outside the file, so the file is safe to commit:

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

Add to `~/.codeium/windsurf/mcp_config.json`:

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

### Other clients

Any client that supports remote MCP servers over Streamable HTTP works. Use the URL `https://www.anyrival.com/mcp/` and send the header `Authorization: Bearer anl_mcp_YOUR_KEY`.

## Tools

### Run research (uses credits)

| Tool | What you get | Credits | Time |
|---|---|---|---|
| `analyze_competitor(url, product_name?, lang?)` | Quick scan of one website: data snapshot (SEO, search, social, site) and 3 preliminary findings with evidence IDs | 15 | ~1 min |
| `run_growth_audit(url, product_name?, lang?, benchmark_urls?)` | Growth Audit of your product against 0–3 benchmarks: conclusion card, diagnosis, $1,000 cold-start plan and 30-day schedule | 110 | ~10 min |
| `run_growth_plan(own_url, competitor_urls, own_name?, lang?)` | Full growth plan: research on 1–3 competitors plus an execution plan with budget, owner, metric and stop rule for each action | 250 | 10–20 min |
| `diagnose_oss_repo(repo, my_url?, lang?)` | Open-source growth diagnosis for one GitHub repo: star curve and breakout days, the posts and releases behind each breakout, stargazer mix, README audit and a 30-day launch plan. Read it with `get_report(job_id)` | 60 | ~9 min |

`lang` is `en` or `zh`. `analyze_competitor`, `run_growth_audit` and `diagnose_oss_repo` default to English; `run_growth_plan` defaults to Chinese, so pass `lang="en"` for English.

### Read results (free)

| Tool | Use it to |
|---|---|
| `get_report_status(job_id)` | Poll a quick scan: `running`, `completed` or `failed` |
| `get_report(job_id)` | Read a report as JSON: findings, evidence table (source, date, link), gaps, and for audits and plans the score and conclusion card |
| `get_report_markdown(job_id)` | Read a report as Markdown |
| `get_growth_audit(job_id)` | Poll and read a Growth Audit |
| `get_growth_plan(job_id)` | Poll and read a growth plan: stage, conclusion card as soon as it is ready, score and Markdown |
| `list_my_reports()` | List your last 50 reports |
| `share_report(job_id, enabled?, lang?)` | Get a public link to a finished growth plan, audit, OSS diagnosis or quick scan that anyone can open without signing in (Pro or Team; full reports must pass the quality bar, while quick scans are shareable once finished) |
| `browse_public_reports(category?, limit?, offset?)` | Browse published sample reports before paying for a new one (no key needed) |

### Account (free)

| Tool | Use it to |
|---|---|
| `estimate_cost(task?, competitors?, pages?)` | Get the credit price of a task before running it; omit `task` for the full price list |
| `get_balance()` | See the balance shared by the web app and all your keys |
| `list_usage(limit?)` | List recent charges and refunds, newest first |

## Example workflows

**Size up one competitor in a minute**

> Use AnyRival to quick-scan notion.so. Give me the 3 findings with their sources and tell me which ones are low confidence.

The agent calls `analyze_competitor(url="notion.so")`, polls `get_report_status`, then reads `get_report_markdown`.

**Audit your own product**

> Run an AnyRival Growth Audit on myproduct.com against linear.app and height.app, in English. Tell me the cost first.

The agent calls `estimate_cost(task="run_growth_audit")`, then `run_growth_audit(url="myproduct.com", benchmark_urls=["linear.app","height.app"], lang="en")`, and polls `get_growth_audit` until the status is `completed` or `below_bar`.

**Get a growth plan you can execute**

> Use AnyRival to build a growth plan for myproduct.com against lovable.dev and bolt.new, in English. Show me the conclusion card as soon as it is ready.

The agent calls `run_growth_plan(own_url="myproduct.com", competitor_urls=["lovable.dev","bolt.new"], lang="en")` and polls `get_growth_plan`. The conclusion card appears before the full report.

## Credits and billing

- One balance: the web app, the API and all MCP keys of an account spend the same credits, at the same price.
- Credits are reserved when a job starts. A failed job is refunded in full automatically.
- Growth Audits and growth plans are also refunded in full when the report misses the quality bar (70/100 with no hard red lines). Those jobs end with status `below_bar`.
- Reading reports, status, balance, usage and prices is free.
- New accounts get 30 free credits. Pro is $29/month for 350 credits; Team is $99/month for 1,000 credits. One-time top-ups start at $15 for 150 credits. See https://www.anyrival.com/pricing.html.
- An MCP key can carry a monthly credit cap. A call over the cap returns `KEY_BUDGET_EXCEEDED`.

## Errors

| Error | Meaning | What to do |
|---|---|---|
| `AUTH_REQUIRED` | Missing, mistyped or revoked key | Check the `Bearer anl_mcp_` header, or create a new key |
| `INSUFFICIENT_CREDITS` | Balance is below the task price | Top up or subscribe at /pricing.html |
| `KEY_BUDGET_EXCEEDED` | The task is over this key's monthly cap | Use another key or raise the cap |
| `INVALID_ARGUMENT` | A URL or option is not valid | Fix the argument; e.g. `competitor_urls` needs 1–3 sites |
| `NOT_FOUND` / `REPORT_NOT_FOUND` | No report with that ID for this account | Check the `job_id`, or call `list_my_reports` |
| `MARKDOWN_NOT_READY` | The job is still running | Keep polling the status tool |
| `SERVER_ERROR` | Something failed on our side | Retry; paid jobs that fail are refunded |

## Keys and security

- Create a separate key for each client or device, and name it after the client.
- Keys are stored hashed. The full key is shown once, when you create it.
- Revoke a key at https://www.anyrival.com/docs/mcp.html#key if it leaks or a device is lost. Clients using it stop working immediately; your web session is not affected.
- A key can only read reports of its own account. Published sample reports are the only shared content.

## FAQ

**Do I need to install anything?** No local server. AnyRival runs at the hosted endpoint; only Claude Desktop needs the small `mcp-remote` bridge.

**Does MCP cost more than the web app?** No. Each task costs the same credits on every surface.

**Can I open the report in the browser?** Yes. Reports you run through MCP also appear under your account at https://www.anyrival.com.

**Where do I get help?** Add WeChat 15290810236 or contact us at https://gingiris.com with your `job_id` and the failing call.
