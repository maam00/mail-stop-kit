# Mail Stop Kit

**Did that ad really come back?** Give Codex or Claude Code a local memory for US paper mail. Pick up an old request in a new chat, protect the bills and see which ads actually arrived after the sender's waiting period.

[Holding someone else’s envelope? Start here.](docs/still-arriving.md) · [Try the demo](#try-it) · [See the 100 cases](docs/evaluation.md) · [Privacy](docs/safety-and-limits.md)

![Offline terminal replay. A second session finds one late ad among five Xfinity records. Remove that ad and the alert disappears.](docs/media/demo.gif)

## Try it

From a checkout with Python 3.11 or newer, run one command. No install, account, API key, inbox, network connection or MCP configuration needed for the CLI demo.

```sh
python3 -m mail_stop demo
```

Or open this repository in your coding agent and type one of these prompts.

| Client | Prompt |
|---|---|
| [Codex](.agents/skills/mail-stop-kit/SKILL.md) | `$mail-stop-kit demo` |
| [Claude Code](.claude/skills/mail-stop-kit/SKILL.md) | `/mail-stop-kit demo` |

Both use the [same procedure](SKILL.md). If the skill is missing, start a new session from the repository root or ask the agent to read `SKILL.md` and run the demo. Your agent may use a cloud model. The Python demo uses fictional data and a disposable SQLite database. On Windows you can substitute `py -3` for `python3` with a compatible Python installed.

### Now try to fool it

Xfinity acknowledged a fictional address-based ad request. On day 65, five records mention Xfinity. A name search finds all five. Which deserve a follow-up?

| Record | What happened | Decision |
|---|---|---|
| X1 | The day-50 ad appears in two places | Count it once, inside the 60-day review window |
| X2 | A household member’s service bill was tagged as an ad | Protect the bill |
| X3 | The unit number differs | Return it unmarked to the carrier |
| X4 | A delivery preview appeared | Wait for the physical piece |
| X5 | Another ad for this unit arrived on day 65 | Check the original label and receipt |

```sh
python3 -m mail_stop demo --without-late
```

Removing X5 changes **two matching ads and one follow-up** to **one matching ad and zero follow-ups**. A different sender’s timed-out form still needs a receipt check. Neither run sends anything or claims the mail stopped.

**Switch agents halfway through.** Run `$mail-stop-kit demo start` in Codex. Copy only the returned folder into `/mail-stop-kit demo resume DIR` in a fresh Claude Code session on the same machine. Ask which piece changed the decision. You can also [replay both sessions in a shell](docs/demo.md) or inspect the [actual fixtures and rules](mail_stop/demo.py).

## Use it at home

Start with [one envelope](docs/still-arriving.md) or the [private setup guide](docs/assistant-start.md). You can use the kit without an AI model. It keeps one local case per sender, recipient scope, purpose and address. An unknown person stays unknown. A former resident’s letter and an ad marked “or Current Resident” call for different actions.

| Command after `python3 -m mail_stop` | What it does |
|---|---|
| `setup --data DIR` | Prompt privately for the household and create an unsynced workspace outside Git |
| `review --data DIR` | Check the staged batch without changing saved cases. Add `--save` to keep eligible drafts and observations |
| `status --data DIR` | Resume saved cases by ID without printing names, addresses, raw evidence or images |
| `followup --data DIR` | Inspect the full private evidence, exclusions, source window and next steps |
| `routes --search valpak` | Look up public instructions to verify before acting |

The [directory](docs/routes.md) has 73 routes across 67 distinct sender labels, including registries and services. These are research leads. Where a numeric window is available the audit uses the route recorded at submission. Other cases use a 45-day review reminder. A late match can come from another campaign or a print run already in progress.

**Your files stay under your control.** No telemetry, hosted account or shared address database. The local files are unencrypted. Use a dedicated, unsynced folder. Chat history, cloud vision, IMAP, browser forms, email, reminders and paid letters have separate privacy and cost implications. [Review these boundaries first](docs/safety-and-limits.md). Never open another person’s mail or change their accounts, address or credit preferences.

## Explore and contribute

- [Fictional catalog → correction draft](docs/before-after.md) · [Input schema](docs/input.md) · [Receipts and outcomes](docs/outcomes.md)
- [Printable household notes](docs/household-kit.md) · [Optional letters](docs/mailing.md) · [Optional MCP server](docs/mcp.md)
- [100 synthetic cases](docs/evaluation.md) · [Contributing](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [MIT license](LICENSE)

Found a case the rules miss? Turn it into a fictional example with an expected decision. Keep real mail, screenshots, receipts, codes and names out of issues and pull requests.

```sh
python3 -m unittest discover -s tests -p test_scenarios.py -v
```

For the full offline suite including PDF support, install `.[lob]` in a fresh virtual environment as described in [Contributing](CONTRIBUTING.md). No credentials or live provider calls are needed.
