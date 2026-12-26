# Changelog

## 0.4.0rc2 — local release candidate

- Look up a public sender offline or check one envelope without setting up an account, a ledger or a JSON file. Save only a reviewed ad with explicit confirmation.
- Preview the private roster before setup. Distinguish new and existing cases, use numbered menus and record the date and route of an outside request. Label the 45-day fallback as a reminder.
- Exclude a mistaken ad from future counts while retaining the original observation, receipt and attempt history. A draft with no active evidence stays archived.
- Hold more kinds of financial, medical, tax and service notices for review. Distinguish exact sender labels from aliases and narrow short searches such as AT&T.
- The new workflows run offline. No analytics or household reporting service is included.

## 0.4.0rc1 — local release candidate

- Try a 65-day synthetic mailbox with `python3 -m mail_stop demo`. Resume the original day-50 case history in a fresh process, then remove the only late ad with `--without-late`.
- Add native project skills for Codex and Claude Code, a shared procedure, guided setup, minimized review and status output and the `mail_stop_status` MCP tool.
- Match reviewed physical ads by recipient scope, address and unit, sender and date. Use the original route’s review interval. Distinguish duplicate observations, conflicting identifiers, previews, protected notices and unverified notes.
- Preserve case state across CLI, MCP and browser review. Require separate route checks, refuse automatic former-resident dispatch, lock uncertain SMTP and form attempts, and recheck older drafts before provider use.
- Require an explicit vision provider. Refuse unsafe workspaces, altered images and accidental promotion of digest previews. Deduplicate renamed scans with identical bytes.
- Add [100 synthetic cases](docs/evaluation.md) and regression checks covering saved handoffs, protected mail, submission attempts, packaging and client entry points.

### Upgrading

Keep a private backup of your ledger. Existing drafts and history remain. Earlier manual observations lacking `observation_type` can appear in local planning but no longer count as confirmed deliveries. Record actual new physical observations separately. Legacy ledgers predating schema v3 require migration through a write-enabled command before read-only status. No new service, migration of private data to a server or automatic job is involved.

## 0.3.0 — 2026-11-30

- **Read-only IMAP Informed Delivery puller (`mail-stop pull`):** Zero-dependency `imaplib` IMAPS client (presets for Gmail, iCloud, Fastmail, Outlook, Yahoo) scoped strictly to USPS Informed Delivery senders using `readonly=True` and `BODY.PEEK[]` so inbox flags are never altered.
- **BYOK Vision envelope extractor (`mail-stop extract`):** Zero-dependency REST clients for Gemini, OpenAI, Anthropic Claude, and local Ollama (`llama3.2-vision`). Extracts structured candidate fields into `mail.json` while keeping `reviewed_fields: []` until human confirmation and never clobbering already-reviewed pieces.
- **Real opt-out execution engine (`mail-stop execute-email`, `mail-stop execute-form`, `mail-stop brief --apply-reminders`):**
  - Direct SMTP opt-out dispatch from the user's own email account (dry-run by default; `--send` dispatches, records `submitted` + `Message-ID`, and locks ambiguous failures as `uncertain`).
  - Interactive Playwright web-form filler (`pip install ".[browser]"`) that opens official opt-out forms in a visible window, pre-fills approved household fields, detects and pauses for CAPTCHAs/final human review, and captures private confirmation screenshots.
  - Optional macOS Apple Reminders application via `osascript`.
- **Closed-loop recurrence & escalation auditor (`mail-stop audit`):** Cross-checks new observations against prior ledger submissions to detect repeat offenders past the 45-day print-cycle window, recommends alternate verified routes or local USPS delivery office complaints, and ranks recurring junk/former-resident senders.
- **One-command daily pipeline (`mail-stop run`):** Chains optional IMAP pull → optional Vision extraction → recurrence audit → Morning Brief → optional 1-Tap Approval UI.
- **Expanded MCP server (12 local tools) & upgraded Review UI:** Added `mail_stop_audit`, `mail_stop_execute_preview`, live Recurrence Audit UI tab, and `/api/execute-preview`.

## 0.2.0 — 2026-11-29

- Workspace initialization (`mail-stop init`), local `.eml`/`.mbox`/photo ingestion (`mail-stop ingest`), 73 researched US opt-out routes with search, Morning Brief & `.ics`/Apple Reminders export (`mail-stop brief`), local loopback Review UI (`mail-stop ui`), and zero-dependency stdio MCP server (`mail-stop mcp`).

## 0.1.0rc3 — 2026-10-19

- Initial public alpha release: local review core, conservative US postal rules, append-only SQLite ledger, dated playbooks, optional BYOK Lob letter adapter, household mailbox paper kit, and assistant-start guide.
