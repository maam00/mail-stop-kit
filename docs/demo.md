# Does this ad warrant a follow-up?

Try the same fictional mailbox twice from a checkout with Python 3.11 or newer.

```sh
python3 -m mail_stop demo
python3 -m mail_stop demo --without-late
```

The second command removes one physical ad. The follow-up count should fall from **one to zero**. Both runs use the kit's policy, SQLite ledger, packaged routes and recurrence audit. Each run creates a temporary ledger and discards it when finished. The demo reads no mailbox, images or credentials and contacts nobody.

## Give the second batch to a fresh session

Use a new, empty directory solely for the simulation. In a macOS or Linux shell, run

```sh
demo_dir="$(mktemp -d)"
python3 -m mail_stop demo --stage start --data "$demo_dir"
printf '%s\n' "$demo_dir"
```

Keep the printed directory path. In a fresh session from the same checkout, set `demo_dir` to that path and run

```sh
python3 -m mail_stop demo --stage resume --data "$demo_dir"
python3 -m mail_stop demo --stage resume --data "$demo_dir" --without-late
python3 -m mail_stop demo --stage resume --data "$demo_dir" --json
```

Ask the second session which records counted, whether a retry is safe and what would change if X5 had never arrived. It needs only the checkout and the path, with no first-session transcript.

## Check the evidence

On day 0 the household keeps a benefits notice out of ad removal, returns a confirmed former resident's letter sealed and holds an unfamiliar name for review. An ad addressed to that same former resident **or Current Resident** qualifies for an address-based request. The simulation supplies an Xfinity acknowledgment and an uncertain Valpak attempt. The latter needs reconciliation before any retry.

| Record | Evidence at day 65 | Audit result |
|---|---|---|
| X1 | Physical ad delivered on day 50, also in the second batch | Count once, within the route's 60-day window |
| X2 | Spouse's bill labeled as advertising | Protect the bill |
| X3 | Different unit | Exclude from this household's request |
| X4 | Informed Delivery preview only | Exclude until physical delivery is confirmed |
| X5 | New, matching physical ad on day 65 | Review the original receipt and mailing label |

In JSON, compare `cases[].id` between sessions. The Xfinity case moves from `audit.within_processing_window` to `audit.repeat_offenders` only with X5. Look inside that case's `observations` for each record's source, date, exclusion reason and whether it counted. An acknowledgment cannot establish that mail volume fell. A late observation alone cannot prove the sender failed.

## What persists

Explicit `--data` freezes the **day 50** history as `handoff.sqlite3` and a checksum marker named `.mail-stop-demo-v1`. Later runs use a disposable copy. The day 65 batch stays outside the saved history so you can run either version repeatedly. Existing handoffs are never reset in place. Omit `--data` for a fresh run or choose another empty folder.

Use only a demo handoff you created. The checksum catches accidental changes, without authenticating the creator. Keep both files separate from household workspaces. The simulated approvals and receipts are fictional inputs to the audit. They authorize no actions.

## Why sixty days?

[Xfinity’s communications guide](https://www.xfinity.com/support/articles/add-to-do-not-call-list) allows up to 60 days for promotional mail after opting out. It also distinguishes service communications. The [preference page](https://pc2.mypreferences.com/Comcast/OptOut/Default.aspx) describes the promotional mailing window. Both pages were checked December 26, 2026. The household, submission, acknowledgment and deliveries in this replay are fictional. No request was made to either provider.
