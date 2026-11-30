# Privacy, Safety, and Limits

Mail Stop Kit is designed so you can pair AI convenience with strict local control over sensitive household mail.

## Local data & permissions

- Private workspaces and SQLite ledgers contain names, street addresses, drafts, staged envelope images, and recorded evidence.
- On POSIX systems, directories are created with mode `0700` and files/databases with mode `0600`. Files are **not encrypted at rest**; store your workspace outside Git repositories, cloud-synced public folders, or shared logs.
- `mail-stop ui` binds strictly to loopback (`127.0.0.1` / `localhost` / `::1`), requires a per-session random CSRF token (`X-MailStop-Token`) on every mutation, sets `Content-Security-Policy` with zero external origins, and validates staged image paths against directory traversal.
- `mail-stop mcp` runs strictly over local stdio with zero outbound network requests and deliberately omits paid Lob submission tools.
- When you pass envelope images or exports to a cloud-hosted LLM/assistant, your assistant's own privacy policy applies; offline kit code does not make a cloud model local.

## What the kit does and does not claim

- **No silent automation:** `plan`, `ingest`, `brief`, `routes`, `prepare`, `next`, and `ui` never email a sender, submit a web form, call a phone number, or spend money.
- **Human review is explicit:** `ingest` always sets `reviewed_fields: []` and `kind: "unknown"`. Model extraction is never treated as human verification.
- **Previews are not delivery proof:** A USPS Informed Delivery preview shows exterior envelope imagery; it does not prove physical delivery, reveal sealed contents, or establish balances/deadlines.
- **Receipts are not suppression proof:** Recording `submitted`, `acknowledged`, or `change_reported` preserves factual evidence while keeping `mail_reduction_verified: false`.
- **Protected notices stay protected:** Visible cues such as Explanation of Benefits, tax/court/jury/collection notices, open enrollment, or payment due override advertising classifications.
- **Former residents:** Never open someone else's sealed mail, change their accounts, file their change of address, or submit `OptOutPrescreen` on their behalf.
- **US scope:** Rules, playbooks, and the route directory apply to United States domestic mail.

## Optional Lob adapter validation scope

- PDF generation and submission/reconciliation state machines are covered by offline unit tests with fake transports.
- Paid live printing and postal delivery require your own Lob account and explicit key file, exact PDF preview, digest approval, fresh account-specific price basis, and `--allow-live`.
- Authenticated test/live API runs against Lob remain a separate user-authorized step; no live Lob delivery is claimed by this release.

See [SECURITY.md](../SECURITY.md) for reporting vulnerabilities.
