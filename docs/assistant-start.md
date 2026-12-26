# Start with one envelope

If you need an answer right now, [check the address and wording](still-arriving.md). You can do that without installing anything or sharing a photo.

Want help from an assistant? Replace the choices below with the few facts that fit. Leave out names, addresses, tracking codes and images.

> I’m looking at US paper mail. I have [an envelope in hand / a delivery preview]. The street and unit [match / differ / are unclear]. The label says [a confirmed former resident only / an unfamiliar name / or Current Resident / someone in this household]. It looks like [advertising / something important / unclear]. What should I do with this piece? Explain what changes if it comes again. Do not access my email or contact anyone.

Check the full label yourself, including the area above the window. A preview is a clue. It cannot show what arrived or what a sealed letter contains.

## Try the workflow with fictional mail first

In a checkout, ask Codex for `$mail-stop-kit demo` or Claude Code for `/mail-stop-kit demo`. The [two-session exercise](demo.md) also runs in Python without an agent. Its folder can never be your household workspace.

## Start a private household workspace

Use your own terminal with Python 3.11+. Keep personal data out of the project and any cloud-synced folder. These macOS/Linux commands use a home-directory example. Pick an unsynced location on your device. Store one household per folder.

```sh
DIR="$HOME/.mail-stop-kit"
python3 -m mail_stop setup --data "$DIR"
```

Answer the prompts locally. Include the exact unit. List only confirmed names. Skip former names if uncertain. Use a private terminal. Setup prompts can remain in terminal scrollback. The older `init` command also prints the resulting household. Run setup once. To resume, point to the existing directory.

1. **Choose the evidence.** For the smallest footprint, enter selected exterior cues in the private [mail.json](input.md) using a text editor. To work from a local photo you have the right to use, run `python3 -m mail_stop ingest "/path/to/selected.jpg" --data "$DIR"`. The kit saves a local copy. No OCR runs by default.
2. **Check it yourself.** Run `python3 -m mail_stop ui --data "$DIR" --open` to review staged items in a local browser. Confirm the full address and unit as printed, recipient wording, sender, purpose and delivery date. Check each field you actually read. Correct any file date that differs from delivery. Stop the local server with Ctrl+C when done.
3. **Preview and save.** Run the commands below in order, adding `--save` only if the decisions look right. A conflict blocks the entire save. Check the original record and staged transcription locally. Never invent a new ID to force through a different decision about the same piece.
4. **Keep the receipt.** A draft is local. Before any separate action check [the sender’s official procedure](routes.md) and your authority. Use [record](outcomes.md) to log only what happened. If an attempt timed out, reconcile it before considering anything else.
5. **Next batch.** Give each new physical delivery its own ID and date. Keep the same ID for a repeated scan. Use the same directory in a new session. The full report includes private sender and observation data, so inspect it locally.

```sh
python3 -m mail_stop review --data "$DIR"
python3 -m mail_stop review --data "$DIR" --save
python3 -m mail_stop status --data "$DIR"
python3 -m mail_stop followup --data "$DIR"
```

## How much should the agent see?

Use `$mail-stop-kit status DIR` or `/mail-stop-kit status DIR` for a minimized summary of saved cases. Replace DIR with the quoted folder path. For the staged batch, use `review DIR`. These summaries leave out labels and free text. Case IDs are stable and linkable. Folder names can identify you. A coding agent with filesystem permissions may be able to read more, and your model provider can receive tool output. Run the CLI yourself for a fully offline review.

The [privacy guide](safety-and-limits.md) covers optional services and retention. No inbox connection, photo upload or postal account is needed for manual review.
