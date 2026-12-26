# Start with one envelope

From the repository folder with Python 3.11 or newer, pick the command that fits. No install, network, photo or workspace needed.

| What you have | Run in your own terminal |
|---|---|
| An advertiser’s name | `python3 -m mail_stop lookup "AT&T"` |
| A preference for phone instructions | `python3 -m mail_stop lookup "AT&T" --channel phone` |
| A sealed piece, unclear label or delivery preview | `python3 -m mail_stop check` |
| An ad from a known sender | `python3 -m mail_stop check --sender Valpak` |

Replace the example company with the exact printed advertiser. Leave personal names, addresses and codes out. If you prefer to skip the terminal, [read the envelope guide](still-arriving.md).

**Check above the address window.** Choose the occupant option for “or Current Resident” even beside an old name. Keep uncertain or important mail out of ad removal. On an ordinary ad, enter only brief, visible wording, including any warnings. A preview alone cannot establish delivery.

Check the [listed source](routes.md), who the procedure covers and what it requires. A draft with blanks helps you review the request. Nothing gets saved or submitted by these commands. Stop here for a one-off question.

## Ask an assistant without sharing the label

Want help from an assistant? Replace the choices below with the few facts that fit. Leave out names, addresses, tracking codes and images.

> I’m looking at US paper mail. I have [an envelope in hand / a delivery preview]. The street and unit [match / differ / are unclear]. The label says [a confirmed former resident only / an unfamiliar name / or Current Resident / someone in this household]. It looks like [advertising / something important / unclear]. What should I do with this piece? Explain what changes if it comes again. Do not access my email or contact anyone.

For a public company name, try `$mail-stop-kit lookup Valpak` in Codex or `/mail-stop-kit lookup Valpak` in Claude Code. To try a fictional mailbox, use `$mail-stop-kit demo` or `/mail-stop-kit demo`. The [two-session exercise](demo.md) also runs in Python. Keep the demo folder separate from real mail.

## Start a private household workspace

Use your own terminal with Python 3.11+. Keep personal data out of the project and any cloud-synced folder. These macOS/Linux commands use a home-directory example. Pick an unsynced location on your device. Store one household per folder.

```sh
DIR="$HOME/.mail-stop-kit"
python3 -m mail_stop setup --data "$DIR"
```

Answer one prompt at a time. Here is the format using a fictional address.

| Prompt | Example |
|---|---|
| Street and unit on one line | `100 Example Lane Unit 4` |
| City, two-letter state and ZIP together on the next line | `Exampletown, FL 00000` |
| Current residents, separated by commas | `Alex Example, Sam Example` |
| Confirmed former residents | Leave blank if uncertain or unnecessary |

Read the private preview. Type `SAVE` only when the address, unit and both lists are correct. Any other answer cancels setup. The files are unencrypted and the preview may remain in terminal scrollback. Run setup once. In another shell, set `DIR` to that same folder again.

## Save a delivery and return to it

```sh
python3 -m mail_stop check --data "$DIR"
```

After the draft, choose whether to track this delivery. Compare the full address, including unit and ZIP. For mail addressed solely to you, enter your own printed name exactly as it appears on the current roster. Occupant ads need no name. The guided check stops with handling advice for former or unknown recipients.

Enter the actual day the paper arrived as `YYYY-MM-DD`. The kit shows whether a case already exists for that sender, recipient scope, purpose and address. If the same advertiser and date already appear, verify that this is another physical piece. Type `SAVE` only for a distinct, checked delivery. The staged batch stays untouched.

```sh
python3 -m mail_stop status --data "$DIR"
python3 -m mail_stop track --data "$DIR"
```

Use the numbered menu in a private terminal. To go straight to case 1, use `python3 -m mail_stop track --data "$DIR" --case 1`. Check its identity before acting. Preview the draft, log a request you actually made elsewhere or record an uncertain attempt. If a form timed out, look for the original receipt before considering another attempt.

If another ad arrives, run `python3 -m mail_stop check --data "$DIR"` again. If you saved a bill as an ad, run `python3 -m mail_stop correct --data "$DIR"` instead. Review the exact observation before confirming permanent exclusion from ad counts. [What a correction preserves](outcomes.md).

## Optional batch or photo workflow

1. **Choose the evidence.** Enter selected exterior cues in the private [mail.json](input.md) using a text editor. To work from a local photo you have the right to use, run `python3 -m mail_stop ingest "/path/to/selected.jpg" --data "$DIR"`. The kit saves a local copy. No OCR runs by default.
2. **Check it yourself.** Run `python3 -m mail_stop ui --data "$DIR" --open` to review staged items in a local browser. Confirm the full address and unit as printed, recipient wording, sender, purpose and delivery date. Check each field you actually read. Correct any file date that differs from delivery. Stop the local server with Ctrl+C when done.
3. **Preview and save.** Review first with `python3 -m mail_stop review --data "$DIR"`. Run `python3 -m mail_stop review --data "$DIR" --save` only if the decisions look right. A conflict blocks the entire save. Check the original record and staged transcription locally. Never invent a new ID to force through a different decision about the same piece.
4. **Keep the receipt.** A draft is local. Before any separate action check [the sender’s official procedure](routes.md) and your authority. Use [record](outcomes.md) to log only what happened. If an attempt timed out, reconcile it before considering anything else.
5. **Next batch.** Give each new physical delivery its own ID and date. Keep the same ID for a repeated scan. Use the same directory in a new session. The full report includes private sender and observation data, so inspect it locally.

```sh
python3 -m mail_stop status --data "$DIR"
python3 -m mail_stop followup --data "$DIR"
```

## How much should the agent see?

Use `$mail-stop-kit status DIR` or `/mail-stop-kit status DIR` for a minimized summary of saved cases. Replace DIR with the quoted folder path. For the staged batch, use `review DIR`. These summaries leave out labels and free text. Case IDs are stable and linkable. Folder names can identify you. A coding agent with filesystem permissions may be able to read more, and your model provider can receive tool output. Run the CLI yourself for a fully offline review. Answer all interactive prompts personally.

The [privacy guide](safety-and-limits.md) covers optional services and retention. No inbox connection, photo upload or postal account is needed for manual review.
