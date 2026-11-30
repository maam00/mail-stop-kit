# MCP Server Guide

Mail Stop Kit includes a zero-dependency **Model Context Protocol (MCP)** server over stdio (`mail-stop mcp`) so AI coding and desktop agents can triage physical mail, search the 73-route US opt-out directory, generate Morning Briefs, audit repeat offenders, and preview execution plans natively.

## Quick configuration

Install `mail-stop-kit` in a virtual environment (Python 3.11+):

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

Add the server to your MCP client configuration (Claude Desktop, Claude Code, Cursor, Antigravity, Codex, etc.):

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

## Available tools (12 local tools)

| Tool | Purpose | Writes locally? | External network? |
|---|---|---|---|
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
| `mail_stop_audit` | Closed-loop 45-day recurrence & repeat-offender escalation audit | No | No |
| `mail_stop_execute_preview` | Offline dry-run preview of an email or web-form opt-out execution plan | No | No |

## Resources and prompts

- **Resources:** `mail-stop://playbooks`, `mail-stop://routes`
- **Prompt:** `daily-mail-triage`

## Safety boundaries

The MCP server makes **zero outbound network requests** and intentionally keeps live external sends (`execute-email --send`, `execute-form --launch`, `lob-send`) behind explicit human CLI approval.
