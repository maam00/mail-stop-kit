"""Review one envelope locally. Only an explicit save can create an observation."""
from __future__ import annotations

import json
import os
import shlex
from datetime import date
from pathlib import Path
from uuid import uuid4

from . import policy
from .ingest import _check_workspace_for_write
from .ledger import Ledger
from .lookup import render_lookup
from .workspace import ledger_dir


def _yes(question):
    return input(question + " [y/N] ").strip().casefold() in {"y", "yes"}


def _choice(question, options):
    """Invalid keys can be corrected. A blank response never approves a step."""
    while True:
        value = input(question).strip().casefold()
        if value in {"", "?"} or value in options:
            return value
        print("Choose a listed letter, or ? if unsure. Press Enter to stop.")


def _field(value, label, limit):
    if not value.strip():
        return ""
    if not value.isprintable():
        raise policy.InputError(f"Use a single line of printable text for {label}.")
    return policy.text(value, label, limit)


def _preview(sender):
    """Use visibly redacted fields in a throwaway plan. Never store this plan."""
    print("One envelope · offline. Keep it sealed. Leave out names, addresses and codes.")
    if not _yes("Do you have the delivered paper piece in hand?"):
        print("A preview does not prove delivery. Check again if the physical envelope arrives.")
        return
    match = _choice("Street, unit and ZIP — [m] match, [d] different, [?] unclear or forwarded: ",
                    {"m", "match", "d", "different"})
    if match in {"d", "different"}:
        print("Wrong address or unit. Give it back to the carrier unopened and unmarked.")
        return
    if match not in {"m", "match"}:
        print("Check with the carrier before marking or acting on this piece.")
        return
    print("Check above the window, too. Choose [o] for “or Current Resident” even beside an old name.")
    role = _choice("[o] Resident or Occupant  [m] my name only  [f] confirmed former only  [?] other: ",
                   {"o", "m", "f"})
    if role == "f":
        print(policy.RETURN_NOTE)
        print("Never use their identity or change their accounts, address or credit preferences.")
        return
    if role not in {"m", "o"}:
        print("An unfamiliar name does not establish a move. Ask your household or carrier. Keep it sealed.")
        return
    if role == "o":
        print("This can be delivered here. Do not mark it as a former resident’s mail.")
    print("Exclude bills, notices, health, financial, legal, government, prescreened or suspicious mail.")
    if _choice("Is this clearly an ordinary ad? [a] ad  [?] anything else: ", {"a", "n", "no"}) != "a":
        print("Keep this piece out of ad removals. Leave personal mail for the named recipient.")
        return
    brand = _field(sender or input("Advertiser as printed, company only: "), "sender", 400)
    if not policy.normalize(brand):
        print("Check the advertiser on the outside before proceeding.")
        return
    cue = _field(input("Short wording visible outside, including any warning (no personal details): "),
                 "visible wording", 2000)
    if not policy.normalize(cue):
        print("Only use words you can see. Leave unclear pieces out of ad removals.")
        return
    print(f"Advertiser: {brand}  ·  Label: {'occupant wording' if role == 'o' else 'my name only'}")
    print("Outside wording for review only:", json.dumps(cue, ensure_ascii=False))
    if not _yes("Checked advertiser, label, full address, ad type and wording on the piece?"):
        return

    # No printed name is needed for an occupant ad. The boolean records the
    # reviewed scope without inventing a transcription of the recipient line.
    address, name = "[your full mailing address including unit]", "[your name]"
    fields = dict(sender=brand, evidence=cue, kind="advertisement", observation_type="physical",
                  reviewed_fields=["sender", "recipient", "address", "kind", "evidence"],
                  current_resident=role == "o")
    preview = policy.plan({"address": address, "residents": [name]}, [
        dict(fields, id="preview-only", address=address, recipient="" if role == "o" else name)
    ])["pieces"][0]
    if not preview["request"]:
        print(preview["decision"]["reason"])
        return
    print(render_lookup(brand))
    print("\nDraft only · verify the official instructions and check for prior requests.\n")
    print(preview["request"]["body"])
    return fields


def _track(data, fields):
    folder = Path(data).expanduser().absolute()
    staged, _ = _check_workspace_for_write(folder)
    path = folder / "household.json"
    if not path.is_file() or path.stat().st_size > 2_000_000:
        raise policy.InputError("Choose a private workspace initialized with setup.")
    household = policy.validate_household(json.loads(path.read_text(encoding="utf-8")))
    directory = ledger_dir(folder)
    ledger = Ledger(directory, read_only=True)
    address = household["address"]
    if not address.replace("\n", " ").isprintable():
        raise policy.InputError("Check the workspace address for nonprinting characters.")
    print("\nPrivate address:", " / ".join(address.splitlines()))
    if not _yes("Exact match including unit and ZIP, with no forwarding?"):
        print("Do not use this workspace for a different or uncertain address.")
        return
    recipient = ""
    if not fields["current_resident"]:
        recipient = _field(input("Your own name exactly as printed, matching your current roster: "), "name", 150)
        if not recipient or recipient not in household["residents"]:
            print("No exact match to a current resident. Check your roster privately.")
            return
    received = input("When did this paper piece arrive? YYYY-MM-DD (blank to cancel): ").strip()
    if not received:
        return
    piece = dict(fields, id="check-" + uuid4().hex, address=address, recipient=recipient, received_on=received)
    reviewed = policy.plan(household, [piece])
    row = reviewed["pieces"][0]
    if date.fromisoformat(received) > date.today():
        raise policy.InputError("Use the actual delivery date, not a future date.")
    request = row["request"]
    expected = "occupant" if fields["current_resident"] else "household"
    if not request or request["kind"] != expected:
        print("Check the recipient wording and the original label. No matching ad scope.")
        return

    entries = ledger.list()
    existing = next((e for e in entries if e["request"]["id"] == request["id"]), None)
    if existing:
        print(f"Existing case · previous observations: {len(existing['observations'])}. Original draft preserved.")
        print("Check the history before acting. Do not repeat a previous request.")
    else:
        print("New case · the draft above will use the confirmed address.")
    print(f"{received} · {fields['sender']} · {request['recipient']} · {fields['evidence']}")
    saved = [p for entry in entries for p in entry["observations"] + entry["excluded_observations"]]
    if any(p.get("received_on") == received and policy.normalize(p.get("sender", "")) == policy.normalize(fields["sender"])
           for p in saved + staged):
        print("Possible duplicate. This advertiser and date already appear in saved or staged mail.")
        if not _yes("Have you verified this is a separate physical piece?"):
            return
    if input("Type SAVE only for a new, checked delivery, never a rescan or correction: ").strip() != "SAVE":
        return
    Ledger(directory).add_plan(reviewed)
    print("Saved locally. Nothing sent.")
    location = shlex.quote(str(folder)) if os.name == "posix" and str(folder).isprintable() else "DIR"
    print(f"Resume with python3 -m mail_stop track --data {location}")
    return True


def check(data=None, sender=None):
    """Interactive terminal entry point. A blank or interrupted save never opts in."""
    try:
        fields = _preview(sender)
        if fields and data is not None:
            print("\nTracking shows your address on screen and stores it unencrypted.")
            if _yes("Track this delivery in your private workspace?"):
                if _track(data, fields):
                    return
        elif fields:
            print("\nOptional tracking: run check again with --data DIR after setup.")
    except (EOFError, KeyboardInterrupt):
        print("\nReview interrupted. Check local history before entering the piece again.")
        return
    print("Nothing saved. Nothing sent.")
