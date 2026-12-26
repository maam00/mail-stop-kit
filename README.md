# Mail Stop Kit

**Whose mail is this, and what can I do about it?** Check a US envelope, find an advertiser’s removal instructions or see whether another ad arrived after a request. Keep someone else’s mail sealed.

[Read the envelope guide](docs/still-arriving.md) · [Track repeat mail](docs/assistant-start.md) · [Try the demo](#try-it) · [Privacy](docs/safety-and-limits.md)

## Start with one envelope

From the repository folder with Python 3.11 or newer, pick one command. Both run offline with no install, account, API key or AI model. On Windows, `py -3` can replace `python3`.

**Know the advertiser?** Look up the company name. Keep quotes around names with spaces or an ampersand.

```sh
python3 -m mail_stop lookup "AT&T"
```

You’ll see a form and a phone option, who can use each, the dated official source and the estimated wait. Add `--channel phone` to narrow it down. Verify the current procedure and your authority yourself. If that answers your question, you’re done.

**Unsure what to do with the piece?** Answer a few questions about the outside.

```sh
python3 -m mail_stop check
```

Leave out names, addresses, photos and codes. Give a wrong-unit envelope back to the carrier unmarked. “Or Current Resident” can make the piece deliverable here even if the named person moved. For a clear ad addressed to you or the current occupant, you can preview a draft with blanks for personal details. Neither command saves a case or contacts anyone.

**Already asked and still getting ads?** [Keep a private history](docs/assistant-start.md) of the receipt and later physical pieces. You can do this in the terminal without editing JSON or copying IDs.

## Try it

See how a later session checks a fictional mailbox. The demo uses a disposable SQLite database.

```sh
python3 -m mail_stop demo
```

![Offline terminal replay. A second session finds one late ad among five Xfinity records. Remove that ad and the alert disappears.](docs/media/demo.gif)

Or open this repository in your coding agent and type one of these prompts.

| Client | Prompt |
|---|---|
| [Codex](.agents/skills/mail-stop-kit/SKILL.md) | `$mail-stop-kit demo` |
| [Claude Code](.claude/skills/mail-stop-kit/SKILL.md) | `/mail-stop-kit demo` |

Both use the [same procedure](SKILL.md). If the skill is missing, start a new session from the repository root or ask the agent to read `SKILL.md` and run the demo. Your agent may use a cloud model. Run private prompts in your own terminal.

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

For repeated ads, choose a dedicated, unsynced folder outside Git. Here’s a macOS or Linux example. Run setup once and check the address and roster carefully before typing `SAVE`.

```sh
DIR="$HOME/.mail-stop-kit"
python3 -m mail_stop setup --data "$DIR"
```

Check each new physical delivery. You decide whether to save it after seeing the draft.

```sh
python3 -m mail_stop check --data "$DIR"
```

Open a numbered case to inspect the draft, record a request made elsewhere or flag a timeout.

```sh
python3 -m mail_stop track --data "$DIR"
```

You can also [correct a piece](docs/outcomes.md) you mistakenly saved as an ad. The original evidence stays in the history.

| Command after `python3 -m mail_stop` | What it does |
|---|---|
| `status --data DIR` | Check numbered cases without printing names, addresses, raw evidence or images |
| `track --data DIR --case 1` | Open the first case privately. Check the sender and recipient scope before choosing an action |
| `correct --data DIR` | Exclude an incorrectly saved ad from future counts after reviewing it |
| `review --data DIR` | Check the staged batch without changing saved cases. Add `--save` to keep eligible drafts and observations |
| `followup --data DIR` | Inspect the full private evidence, exclusions, source window and next steps |
| `routes --search valpak` | Inspect the underlying directory records as JSON |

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
