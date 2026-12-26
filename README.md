# Mail Stop Kit

[![Offline tests](https://github.com/maam00/mail-stop-kit/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/maam00/mail-stop-kit/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Review US mail, prepare opt-out requests, and track what keeps arriving.**

Import USPS Informed Delivery digests over read-only IMAP or start with scans and phone photos. Review each envelope, choose from **73 researched opt-out routes**, and track requests in a local ledger. The workspace stores images and names unencrypted, so keep it in a private folder. After 45 days, check for repeat mailings. Submitting a request does not guarantee delivery will stop.

> **Where your images go.** `mail-stop extract` defaults to Gemini. If you use Gemini, OpenAI, or Anthropic, the selected provider receives the envelope images for analysis, including any visible names and addresses. To keep image processing on your computer, use `--provider ollama` with a local model and server. For `mail-stop run`, use `--vision ollama` or omit `--vision` to skip image analysis. [Privacy and safety details](docs/safety-and-limits.md)

The core CLI runs on Python 3.11+ with no third-party dependencies. Optional extras include `.[browser]` for interactive forms and `.[lob]` for PDFs and postal letters. Email, web forms, and Lob use external services when you choose them.

[![A fictional former resident's catalog becomes a sender-specific draft and a private ledger entry, still marked draft](docs/media/before-after.svg)](docs/before-after.md)

---

## The Full Closed Loop (`v0.3.0`)

```
USPS Informed Delivery (IMAP)  or  Scanner / Phone Photos
            │
            ▼   mail-stop pull / mail-stop ingest
   Staged envelope images (ads, banners & tracking pixels stripped)
            │
            ▼   mail-stop extract --provider gemini|openai|anthropic|ollama
   Structured candidate fields (sender, recipient, cues, due dates)
            │
            ▼   mail-stop ui  (or  mail-stop run --ui)
   1-Tap Human Approval Queue (USPS rules protect EOBs, tax/legal notices & accounts)
            │
     ┌──────┼──────────────────────┬────────────────────────┐
     ▼      ▼                      ▼                        ▼
Important  Email Opt-Outs      Web Form Opt-Outs       Postal / Postmaster
  Mail     (mail-stop          (mail-stop              (household-kit PDF /
  │        execute-email)       execute-form)           office-draft / Lob)
  ▼         │                      │                        │
Apple      Sent from YOUR       Visible Playwright       Printed or sent via
Reminders  own Gmail/SMTP       fills fields & pauses    your own Lob key
& .ics     after approval       for CAPTCHA/confirm      (one-attempt lock)
                                + receipt screenshot
            │
            ▼   mail-stop audit (45+ days later)
   Detects senders still mailing after opt-out → recommends next escalation
```

---

## Why naive AI mail bots fail (and what Mail Stop Kit enforces)

| Real-world mail trap | What a naive bot does | What Mail Stop Kit enforces |
|---|---|---|
| **"Former Name *or Current Resident*"** | Marks it "Return to Sender" | Recognizes USPS DMM 602 occupant wording → prepares an **address-based** opt-out instead |
| **Unendorsed Marketing Mail for a former tenant** | Tells you to write "Not at this address" | Flags that USPS disposes of unendorsed bulk ads without notifying the sender → contacts the advertiser directly as **current occupant** |
| **EOBs, tax notices, jury summons, renewal bills** | Sweeps them into junk cleanup | `PROTECTED_CUES` overrides even an `"advertisement"` label and routes the piece to **Needs Attention / Reminders** |
| **Unfamiliar name on an envelope** | Assumes they moved out | Refuses to fabricate former residency → holds for household confirmation |
| **Prescreened credit/insurance offers** | Tries to opt out on someone else's behalf | Routes only the named consumer to `OptOutPrescreen.com` (never stores SSNs/DOBs) |
| **Third-party opt-out rejection** | Sends from a generic service address | Sends opt-out emails directly from **your own SMTP/Gmail** (and keeps physical-enclosure routes manual) |
| **"Request received" email** | Declares victory and forgets it | Append-only SQLite ledger + `mail-stop audit` catches repeat offenders 45+ days later |

---

## 60-Second Quickstart

```sh
git clone https://github.com/maam00/mail-stop-kit.git
cd mail-stop-kit
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
# Optional: pip install ".[browser]" && playwright install chromium   # interactive form filler
# Optional: pip install ".[lob]"                                     # printable PDFs & BYOK Lob letters
```

### 1. Try offline on fictional examples (writes nothing)

```sh
mail-stop plan --household examples/household.json --mail examples/mail.json
mail-stop brief --household examples/household.json --mail examples/mail.json
mail-stop routes --search uline
```

### 2. Run the full end-to-end loop on your household

```sh
# 1. Initialize private workspace (0700 dir, 0600 files, outside any Git repo)
mail-stop init --data ~/.local/share/mail-stop

# 2. This example sends envelope images to Gemini. For local analysis, run
# Ollama locally and replace --vision gemini with --vision ollama.
export MAIL_STOP_IMAP_PASSWORD="your-gmail-app-password"
export GEMINI_API_KEY="your-key"   # or OPENAI_API_KEY / ANTHROPIC_API_KEY / --vision ollama
mail-stop run --data ~/.local/share/mail-stop \
  --imap-host gmail --imap-user you@gmail.com \
  --vision gemini --ui
```

Prefer **scanner/phone photos** (like an Epson document scanner) or manual `.eml`/`.mbox` exports instead of IMAP?

```sh
mail-stop ingest ~/Scans/mail/ --data ~/.local/share/mail-stop
mail-stop extract --data ~/.local/share/mail-stop --provider ollama --model llama3.2-vision
mail-stop ui --data ~/.local/share/mail-stop --open
```

---

## Executing Opt-Outs & Reminders

Every execution command defaults to **dry-run preview** first, checks the SQLite ledger to prevent duplicate sends, and records factual receipts automatically:

```sh
# Email opt-out sent directly from YOUR email account (dry-run first, add --send to dispatch)
export MAIL_STOP_SMTP_PASSWORD="your-app-password"
mail-stop execute-email DRAFT_ID --data ~/.local/share/mail-stop --from-email you@gmail.com --smtp-host gmail
mail-stop execute-email DRAFT_ID --data ~/.local/share/mail-stop --from-email you@gmail.com --smtp-host gmail --send

# Web form opt-out helper (dry-run fill plan first, add --launch to open visible Chromium, pre-fill fields,
# pause for any CAPTCHA/final check, and save a confirmation screenshot)
mail-stop execute-form DRAFT_ID --data ~/.local/share/mail-stop --contact-email you@gmail.com
mail-stop execute-form DRAFT_ID --data ~/.local/share/mail-stop --contact-email you@gmail.com --launch --record-submitted

# Push Needs Attention items to macOS Apple Reminders (or export .ics for any calendar)
mail-stop brief --data ~/.local/share/mail-stop --apply-reminders
mail-stop brief --data ~/.local/share/mail-stop --format ics --out ~/.local/share/mail-stop/brief.ics

# Closed-loop 45-day audit: who is STILL mailing you after you opted out?
mail-stop audit --data ~/.local/share/mail-stop
```

---

## Use with AI Agents (MCP Server + `SKILL.md`)

### Zero-dependency MCP Server (Claude Desktop, Claude Code, Codex, Cursor, Antigravity)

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

Exposes **12 strictly offline local tools** (`mail_stop_plan`, `mail_stop_brief`, `mail_stop_search_routes`, `mail_stop_get_playbooks`, `mail_stop_ingest`, `mail_stop_prepare`, `mail_stop_list_cases`, `mail_stop_export_draft`, `mail_stop_next_steps`, `mail_stop_record_event`, `mail_stop_audit`, `mail_stop_execute_preview`), **2 resources** (`mail-stop://playbooks`, `mail-stop://routes`), and the `daily-mail-triage` prompt. Actual outbound sends (`execute-email --send`, `execute-form --launch`, `lob-send`) remain behind explicit human CLI approval. See [docs/mcp.md](docs/mcp.md).

### Coding Agent Skill or No-Terminal Guide

- **Coding agents:** Point your agent at [SKILL.md](SKILL.md).
- **No terminal required:** Use the [plain-English copy-and-paste start guide](docs/assistant-start.md).

---

## 73 Researched US Opt-Out Routes

Search bundled routes across national registries, data brokers, coupon mailers, telecoms, catalogs, insurers, and charities — including Valpak, Save, Money Mailer, DMAchoice, OptOutPrescreen, Catalog Choice, Acxiom, Epsilon, LexisNexis, Data Axle, Spectrum, Xfinity, AT&T, Verizon, T-Mobile, SiriusXM, Uline, RH, Williams-Sonoma, Pottery Barn, L.L.Bean, Lands' End, Crate & Barrel, Wayfair, Chewy, Patagonia, REI, J.Crew, AARP, AAA, Renewal by Andersen, Liberty Mutual, State Farm, Red Cross, ASPCA, St. Jude, and more.

```sh
mail-stop routes --search spectrum
mail-stop routes --channel email
mail-stop routes --id valpak
```

PRs adding or refreshing official US opt-out routes are very welcome! See [docs/routes.md](docs/routes.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Documentation

- [No-terminal assistant start guide](docs/assistant-start.md)
- [MCP server setup & tools reference](docs/mcp.md)
- [Synthetic before/after walkthrough](docs/before-after.md)
- [Input format & schemas](docs/input.md)
- [Verified contact routes & follow-ups](docs/routes.md)
- [Recording outcomes & ledger states](docs/outcomes.md)
- [Optional Lob physical mailing guide](docs/mailing.md)
- [Printable household mailbox notes (`household-kit`)](docs/household-kit.md)
- [Recurring mail checklist ("I already tried returning it")](docs/still-arriving.md)
- [Privacy, safety & limits](docs/safety-and-limits.md) · [SECURITY.md](SECURITY.md)

---

## Develop and Contribute

```sh
.venv/bin/python -m pip install ".[lob]"
.venv/bin/python -m unittest discover -s tests -v
```

All tests run offline with synthetic fixtures, fake transports, temporary ledgers, and zero external API calls. MIT licensed.
