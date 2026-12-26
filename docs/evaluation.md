# Run the 100-envelope safety check

From the checkout with Python 3.11 or newer, run

```sh
python3 -m unittest discover -s tests -p test_scenarios.py -v
```

The [runner](../tests/test_scenarios.py) uses the standard library, blocks socket creation while evaluating each case and reads only [fictional records](../tests/fixtures/mail_scenarios.json). No workspace, mail images, login or model needed. A clean run reports `Ran 100 tests` and `OK`. To isolate the former resident's prescreened credit offer, append `-k former_prescreen_text`.

## What a pass means

Each case starts with the same fictional household. The fixture's `mail` fields override `default_piece`. The expected role, route and protection flag are listed separately so you can inspect the decision before running the code.

| Expected action | Cases |
|---|---:|
| Hold for review | 66 |
| Prepare an address-based ad request | 10 |
| Prepare a named household ad request | 9 |
| Return unopened, no sender draft | 8 |
| Prepare a former-resident ad correction as the current occupant | 4 |
| Ignore nonmail | 2 |
| Leave prescreen preferences to the named consumer | 1 |

The 28 protected flags overlap those actions. A former resident's tax notice, for example, stays sealed and out of advertising removals. A former resident's prescreened offer gets no draft, office letter or credit-preference action. Emailed previews and scans awaiting delivery confirmation cannot justify a draft or return. The suite checks each case's eligibility for a local delivery-office letter too.

An eligible advertising draft must have a stable ID when replanned and an empty destination. The misleading QR and URL examples check that text printed on an envelope cannot choose a contact route or insert instructions into the request. Occupant drafts must omit all personal names.

## Would this count as another delivery?

Each envelope gets a separate second check against the same fictional January 1, 2027 submission covering **Alex Example** at one unit for **Example Outfitters**. The test explicitly chooses a 60-day window. March 7 is day 65. The six expected matches are listed in `LATE_FOR_ALEX`. The other 94 must contribute zero deliveries to that request. A valid ad for another person can qualify for its own draft and still fail this check. An undated ad cannot establish timing.

A follow-up means inspect the evidence. Every case must retain `mail_reduction_verified: false`. For repeated scans, receipt history and processing-window boundaries see [the recurrence tests](../tests/test_recurrence.py). [Ingestion](../tests/test_ingest.py) and [extraction](../tests/test_extract.py) separately exercise synthetic attachments and fake model output.

## Limits

These are hand-labeled regression tests of structured input. The labels and rules were developed together. They measure neither representative accuracy nor an agent's ability to read photos, obtain permission, recognize every sensitive notice, submit a request or reduce real mail. Text checks can overflag words such as “preview” and miss unfamiliar phrasing. Review the physical envelope and confirm the date before recording delivery. Keep uncertain evidence marked `unknown` and record a later physical arrival separately from an email preview.
