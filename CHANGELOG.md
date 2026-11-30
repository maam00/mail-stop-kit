# Changelog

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
