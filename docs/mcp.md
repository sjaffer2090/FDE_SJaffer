# Use the data from an AI assistant

`uv run coldchain mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server. An assistant starts it and talks to it over standard input and output, so nothing listens on the network.

| Tool | What it does |
| --- | --- |
| `list_metrics` | Names of the metrics and dimensions that this role may use |
| `query_metric` | One metric, by up to three dimensions |
| `trace_sensor` | What a sensor touched |
| `search_procedures` | Handling rules, with the id of each passage |

## Connect it

**VS Code.** This repo has the entry already, in [`.vscode/mcp.json`](../.vscode/mcp.json). Open the project folder, run **MCP: List Servers** from the Command Palette and start `coldchain`. You need GitHub Copilot in agent mode to call the tools.

**Claude Desktop.** Add this to `claude_desktop_config.json`, with the full path to your copy. On Windows the file is in `%APPDATA%\Claude`. On a Mac it is in `~/Library/Application Support/Claude`. Then quit Claude Desktop completely and open it again.

```json
{
  "mcpServers": {
    "coldchain": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\FDE_SJaffer", "coldchain", "mcp"]
    }
  }
}
```

If the assistant can't find `uv`, use its full path. `where uv` prints it on Windows, `which uv` on a Mac.

**Then ask:** "Which trailer model spoils the most loads?" The answer should be FR-200, at 28.4%. Next, ask for the spoilage rate by driver. The server refuses that.

Your assistant sends what it reads to its own model provider. That is fine for this synthetic data. With real data, settle it before you connect anything.

## Why the assistant gets no new powers

- **Same path as everyone else.** Each call goes through the agent's access rules, metadata check and audit log. The assistant sends a typed query, never SQL.
- **The role is set at start-up** with `--role`. It is not a tool input, so an assistant can't ask for a stronger one.
- **No tool approves anything.** A query on personal data stops and says that a person must act.
- **Every tool only reads.**

## Before real use

This server is for one person on one computer. A shared one needs the HTTP transport, a sign-in, and a role taken from the signed-in user. The audit log is held in memory here, so it ends with the session.
