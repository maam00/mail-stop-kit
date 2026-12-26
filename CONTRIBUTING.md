# Contributing

Start with a specific mail case, a missing or incorrect official-source procedure, or a reproducible bug. Keep this a local utility. Hosted accounts, broad mailbox ingestion, new provider integrations and autonomous paid execution need separate design discussion. The optional Lob path must retain explicit review and one-attempt semantics.

For a postal/provider procedure, include the official source URL, date checked, exact eligibility and what the source establishes. A page can show a procedure without proving a request succeeded. Avoid hardcoded fees and correction deadlines unless the source explicitly supports them and the UI requires a fresh check before payment.

For code, add a synthetic regression for the behavior that would otherwise mislead or harm a user. Keep unfamiliar names, former residents and Current Resident separate. Preserve unit numbers, protected notices, uncertainty, test-mode outcomes and original evidence. Do not weaken these distinctions to generate more drafts.

Install `.[lob]`, then run `.venv/bin/python -m unittest discover -s tests -v` including the offline adapter tests. No API keys or network should be required. Include a short before/after example and the checks you ran.

Never submit real envelope images, inbox samples, household names or addresses, signatures, private receipts, keys or access links. Recreate the relevant facts with invented data like the examples. Do not use GitHub issues as a support inbox for private mail.

## Public development history

The initial publication commit is a reviewed extraction from earlier private Mailroom work. It is not the full development history; the private service and household archive were deliberately excluded.

Keep new changes in focused commits with a concrete purpose and relevant validation. Separate unrelated fixes and documentation changes so readers can follow how the kit improves. Preserve that public history going forward. Do not reconstruct, backdate or publish private history to make the repository appear older.

## Smallest useful change

Start with a failing fictional envelope. The [100-case evaluation](docs/evaluation.md) documents the schema, expected decisions and how to isolate a case. Make sure an unsafe case cannot produce a draft or a late-delivery alert. Test both the matching ad and its removal. Keep private paths out of recordings. Leave any automatic submission, model call or external download out of the demo.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install ".[lob]"
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -I -m mail_stop demo --without-late
```

On Windows use `.venv\Scripts\python.exe`. For the [project skills](SKILL.md), keep both wrappers thin. Edit the shared procedure once. In a clean session check that each client lists the project skill and can run the two commands in [the replay guide](docs/demo.md). Distinguish discovery from an actual model turn.

The README recording uses real standard output with color and pauses added for readability. Regenerate it on macOS or Linux with [agg](https://github.com/asciinema/agg) 1.9 on PATH and `python3 scripts/record_demo.py`. This is optional. The demo itself has no runtime dependencies beyond Python.
