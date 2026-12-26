# Optional MCP server

The [project skills](../SKILL.md) run the CLI directly. No MCP server is required for the demo or review. Add this local stdio server only when you want individual tools in a trusted client. An assistant can share tool input and output with a remote model, including unredacted evidence. Review [privacy and permissions](safety-and-limits.md).

## Configure a client

Install in a virtual environment from the checkout with Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

For [Codex](https://developers.openai.com/codex/mcp/), add the following to a trusted local configuration such as `.codex/config.toml`. Replace the example path with your actual installed executable.

```toml
[mcp_servers.mail-stop-kit]
command = "/absolute/path/to/mail-stop-kit/.venv/bin/mail-stop"
args = ["mcp"]
```

For [Claude Code](https://code.claude.com/docs/en/mcp) or a client supporting `mcpServers`, use the equivalent JSON in a private local configuration. Keep paths and credentials out of the repository.

```json
{
  "mcpServers": {
    "mail-stop-kit": {
      "command": "/absolute/path/to/mail-stop-kit/.venv/bin/mail-stop",
      "args": ["mcp"]
    }
  }
}
```

You can also invoke it without installing via `python3 -m mail_stop mcp` with `cwd` set to the repository directory.

## Available tools (13 local tools)

| Tool | Purpose | Writes locally? | External network? |
|---|---|---|---|
| `mail_stop_status` | Resume saved cases by ID, omitting household text and images | No | No |
| `mail_stop_plan` | Run conservative USPS/opt-out policy rules | No | No |
| `mail_stop_brief` | Generate Markdown, JSON, `.ics`, or Apple Reminders brief | No | No |
| `mail_stop_search_routes` | Search the 73-entry US postal opt-out directory | No | No |
| `mail_stop_get_playbooks` | Read dated official-source US mail playbooks | No | No |
| `mail_stop_ingest` | Parse local `.eml`/`.mbox` Informed Delivery exports or envelope photo folders | Yes (workspace) | No |
| `mail_stop_prepare` | Save eligible reviewed drafts into the local SQLite ledger | Yes (ledger) | No |
| `mail_stop_list_cases` | List saved ledger cases and states | No | No |
| `mail_stop_export_draft` | Print exact plain-text draft for human review | No | No |
| `mail_stop_next_steps` | Show local follow-up agenda | No | No |
| `mail_stop_record_event` | Record factual outcome or later mail observation | Yes (ledger) | No |
| `mail_stop_audit` | Compare dated physical ads with each request’s review window | No | No |
| `mail_stop_execute_preview` | Offline dry-run preview of an email or web-form opt-out execution plan | No | No |

## Resources and prompts

- **Resources:** `mail-stop://playbooks`, `mail-stop://routes`
- **Prompt:** `daily-mail-triage`

## Safety boundaries

Begin with `mail_stop_status` and the path to an initialized workspace. Use `mail_stop_prepare` only for checked observations you explicitly want saved. The same directory works in the CLI and the MCP tools. No tool sends mail, opens a provider form, starts image extraction or records an outcome without a separate tool call. Case IDs are stable and sensitive. Full plans and drafts contain private text.
