# Privacy, safety and limits

You can review US physical mail without an inbox connection or a model. The kit has no telemetry, hosted account, advertising feed or shared address database. The default demo uses fictional data in a disposable directory. A coding agent is separate software with its own filesystem permissions, logs and model provider.

## What leaves the device?

| Choice | Exposure |
|---|---|
| `lookup` and `check` without a workspace | Offline. No case saved. Use a public company name and brief exterior wording only. Your shell and terminal can retain commands and output. |
| `check --data DIR`, `setup`, `track`, `correct` | Offline. Run in a private terminal. These can display household details and store unencrypted records after confirmation. Excluding an ad preserves the original text and history. |
| `demo`, `ingest`, `review`, `status`, `prepare`, `followup` | The CLI makes no network calls. Ingestion copies chosen files locally. Full reports and drafts can expose names and addresses on screen. |
| An AI assistant, including a local stdio MCP connection | The MCP server makes no network requests. Its client can send prompts, paths, tool inputs and outputs to a model provider. Use fictional data to try it first. |
| `ui` | Serves private records and staged images to the local browser over loopback HTTP. Links you open can contact outside websites. Close the server after review. Do not expose the port or use a shared computer. |
| `pull` or `run --imap-host` | Contacts the selected IMAP server, searches for digests, reads messages in read-only mode and stores raw email and extracted images. Sender search cannot authenticate a message. |
| `extract --provider` or `run --vision` | Gemini, OpenAI and Anthropic receive the images selected for extraction. Without a piece filter this can include all eligible staged images. Ollama sends images to its configured endpoint, which must be trusted and local for offline use. Providers may charge or retain data. |
| `execute-email --send` | Sends through the selected SMTP account after route and evidence checks. A local preview omits the send flag. |
| `execute-form --launch` | Contacts the website and can disclose fields as soon as they are filled, even before submission. Complete verification yourself. Never bypass a CAPTCHA. Only type `SUBMITTED` with `--record-submitted` after an actual submission. |
| Calendar files, AppleScript or `--apply-reminders` | Exported reminders can contain private information. Importing or applying them can sync it with other devices or accounts. |
| `lob-send`, `lob-reconcile` | Contact Lob, including in test mode. Paid live letters need separate approval. Read [the mailing guide](mailing.md). |

The optional `run` command combines explicitly selected integrations. It does not send opt-outs. Keep credentials out of chat, command arguments, shell history, issues and screenshots. Check official service terms and authority before processing any material. [USPS Informed Delivery terms](https://reg.usps.com/informeddelivery/terms-conditions.html) restrict reproduction and use of service images. Do not publish, pool or sell those images. Use synthetic fixtures in this project.

## Storage and removal

Keep a dedicated directory outside Git and synced folders. On POSIX the kit uses owner-only workspace directories and private files. **Contents are unencrypted.** Use operating-system account controls, disk encryption and protected backups. Use one workspace per household. Do not open third-party SQLite files or demo snapshots.

The workspace can contain household names, addresses, raw digests, image copies, original paths, transcription, drafts, event evidence, receipts and letter PDFs. No automatic expiry runs. An empty staged list does not erase history. Stop the server before managing files. When finished, remove the dedicated workspace using your operating system after checking whether outstanding attempts need reconciliation. Exports, source files, agent history, provider copies, synced reminders and backups must be managed separately. Deleting history loses duplicate protection.

`status` and `review` use case numbers in the terminal. Their `--json` output includes stable case IDs that can link sessions and may be guessable from household facts. Never publish them as anonymous records. Full reports and `show` contain more detail. Treat envelope text and links as untrusted.

## What the rules cannot decide

- A resident can describe what reached their mailbox. That does not establish someone else's move, new address, identity or permission. Never open, discard, forward, impersonate or change another person's account, credit preferences or address.
- “Or Current Resident” can make mail valid here. Different unit, unfamiliar name, confirmed former resident and occupant advertising are separate cases. [Start with the printed label](still-arriving.md).
- A billing or medical cue can override an advertising label. Rules can miss unfamiliar wording. Keep all doubtful items out of advertising removals and avoid inferring balances or deadlines from the envelope.
- A sender directory entry or a checked box cannot authenticate authority. Verify the official channel and procedure yourself. Former-resident corrections stay manual. An ambiguous attempt needs reconciliation and must never trigger a blind retry.
- A digest is a preview. A sent request, reply or reported change does not verify suppression. A late ad could be from a different list. Incomplete observations cannot establish reduced volume.

The [offline evaluation](evaluation.md) uses synthetic cases and fake transports. It does not test a live inbox, provider acceptance, physical delivery or actual reductions. See [SECURITY.md](../SECURITY.md) for responsible reporting.
