# Keep the receipt and check later mail

After [saving a physical ad](assistant-start.md), use a private terminal. Replace `DIR` with the quoted path to your workspace. No request is sent by these commands.

```sh
python3 -m mail_stop status --data DIR
python3 -m mail_stop track --data DIR
```

`status` shows numbered cases without names. `track` displays private sender and recipient details. Choose a number when prompted, or use `python3 -m mail_stop track --data DIR --case 1` for the first case. A single case opens automatically. Check the displayed label every time. The menu offers only actions available for that case.

| Key | When to use it |
|---|---|
| `d` | Preview an eligible draft before contacting anyone. Check the current official instructions, your authority and the exact channel separately. |
| `s` | You completed a request outside the kit or found evidence the original attempt went through. Enter its actual submission date, including for an older request. |
| `u` | A form timed out or the result is otherwise uncertain. Record that uncertainty and check the original attempt. Do not submit again. |
| `c` | You saved a piece as advertising by mistake. Review the observation before excluding it. |

**Submission timing.** When asked, select only the exact route you actually used. Press Enter for another or unknown route. If an earlier route is already recorded, check it against the receipt and cancel on a mismatch. The [route](routes.md) supplies timing and confirmation hints. It cannot authorize contact. Without a numeric interval, the kit uses a 45-day reminder and the actual timing remains unknown.

An optional review date on or after submission will appear in local status. This schedules no job and leaves the processing interval unchanged. Type `RECORD` only to save a truthful report. A submission, acknowledgment, reported change and observed reduction are separate facts.

**Another envelope.** Run `python3 -m mail_stop check --data DIR` for each new physical ad. A second photo, a preview or a bill cannot establish repeat advertising. Review the original receipt if the next matching ad falls beyond the recorded window.

## Correct a saved ad

```sh
python3 -m mail_stop correct --data DIR
```

You can add `--case 1` to start with the first case. Compare the date and visible wording with the actual piece. Press Enter at the piece prompt if you cannot tell which observation is wrong. Type `EXCLUDE` only to **permanently remove that observation from advertising counts**. The original evidence, prior attempts, receipts and retry restrictions remain. This also excludes other saved readings of the same observation ID.

If that was the only late ad, the follow-up based on it disappears from saved counts. Other reasons to review, such as an uncertain attempt or your chosen date, may remain. Check with `python3 -m mail_stop status --data DIR`. If the piece is still in the staged batch, [fix its classification there](input.md) before saving the batch again. Never invent a new ID to reintroduce a corrected piece.

## Advanced event records

For scripted use or additional evidence such as a provider acknowledgment, get the stable draft ID privately from `python3 -m mail_stop status --data DIR --json`. Keep identifiers and details out of chat and shared shell history. Use `track` for ordinary manual reports.

For example, after an actual acknowledgment of a recorded submission, replace the placeholders and evidence with your own details.

```sh
python3 -m mail_stop record DRAFT_ID --data PRIVATE_FOLDER --event acknowledged --source provider_message --evidence "Provider confirmed receipt."
```

| Event | Suitable source | Meaning |
|---|---|---|
| `submitted` | `user_report`, `provider_message` | A real submission is reported or evidenced. Use this for actions outside the kit. Adapter receipts have their own history. |
| `uncertain` | `user_report`, `local_note` | The outcome of a possible real submission is unknown. Reconcile the existing attempt before retrying. |
| `test_submitted` | `provider_message`, `local_note` | A sandbox/test-mode result. It cannot establish a real acknowledgment or change. |
| `acknowledged` | `provider_message` | The provider acknowledges the request. Requires a recorded real submission. |
| `change_reported` | `provider_message` | The provider says it made a change. Requires a recorded real submission. The effect on deliveries remains unknown. |
| `confirmation_completed` | `user_report`, `provider_message` | A specific provider verification step was completed after a real submission. It does not change the case into a success state. |
| `mail_observed` | `user_report`, `selected_envelope`, `selected_digest` | Another piece was observed. Include `--observed-on YYYY-MM-DD`. A digest image does not establish physical delivery. |
| `closed` | `user_report` | The user is done with the request, regardless of outcome. |

Use `--reference` for a non-secret message, case, or provider ID. References are never fetched. Do not paste credentials, private access URLs, SSNs, signatures, or a whole inbox message.

These fictional examples show a timeout, later evidence of the original request and a delivery preview. Record only events that actually happened.

```sh
python3 -m mail_stop record DRAFT_ID --data PRIVATE_FOLDER --event uncertain --source local_note --evidence "Form result unclear. No retry made."
python3 -m mail_stop record DRAFT_ID --data PRIVATE_FOLDER --event submitted --source provider_message --evidence "Located the existing receipt." --observed-on 2026-10-01 --reference "case-example-123"
python3 -m mail_stop record DRAFT_ID --data PRIVATE_FOLDER --event mail_observed --source selected_digest --evidence "Digest showed another envelope. Delivery unverified." --observed-on 2026-10-19
```

Only `record --event submitted --source user_report` accepts `--receipt-route DIRECTORY_ID` and `--review-on YYYY-MM-DD`. Supply the real submission date with `--observed-on YYYY-MM-DD`. A receipt route must match the sender and cannot override an existing route for the attempt. A provider-message source means you supplied evidence. The kit does not authenticate it.

The same event and evidence are recorded once. The ledger refuses a second submission and preserves the original attempt. A later import cannot downgrade a provider’s reported change to acknowledgment. Closing a case leaves suppression unverified. Later observations can be recorded without reopening the case.

`latest_mail_observation` uses the observation date even if you import older digests later. The summary keeps `mail_reduction_verified: false`. Measuring a change in volume requires a defined observation period and knowledge of how often someone checked the mailbox. Selected examples alone cannot establish that.

## Lob mailing history

`show` includes `lob_mailings` alongside the manual-event summary. [The mailing guide](mailing.md) explains how to inspect the address and service manifest, immutable digest, minimal receipt and audit history. A matched live Lob resource establishes `submission_recorded` and permits a later sender `acknowledged` or `change_reported` event. A test resource establishes only `test_only`. An interrupted test is `test_submission_uncertain`. Native attempts cannot be relabeled with a manual submission event. Use `lob-reconcile` for their uncertainty, and never promote a test-mode object to a real submission.

Lob states are `prepared`, `approved`, `submitting`, `uncertain`, and `accepted`. After an interruption, treat `submitting` as uncertain and do not retry. `accepted` in test mode means no physical mail or charge. Live `accepted` means a matching letter resource exists at Lob, including resources whose rendering later failed. Inspect the saved provider status. Acceptance alone cannot prove printing, postal handoff, delivery or correction. Render failure still does not authorize a duplicate.

Use `next`/`agenda` for a local view of what remains. A user-chosen review date is not a provider deadline or an automatic retry instruction. Provider processing-window text is retained without converting it into a guaranteed date. See [routes](routes.md).


## Resume without replaying an action

`status --data DIR` works from saved records alone. `review --data DIR` includes the current staged batch. A saved case can therefore be quiet in status and show a new late ad in review. Only `review --save` persists the eligible observations from that review. Both commands omit names, addresses, source IDs and notes from their summaries. Stable case IDs remain sensitive. Full `show`, `brief` and `followup` reports contain household information.

A `mail_observed` note cannot stand in for a reviewed piece. Supply an explicit physical observation with the sender, recipient, full address, kind and actual date. Check [the input schema](input.md). The audit compares that date with the first real submission date. For a manual event, provide the known `--observed-on` date when recording an earlier submission. Otherwise the local event timestamp is used.

An SMTP dispatch or a form prefill first records an uncertain attempt. A crash or ambiguous result blocks automatic retries. Verify the original receipt before recording any confirmed submission. Never create another ledger to get around a lock. The separate Lob adapter keeps its own reconciliation rules.
