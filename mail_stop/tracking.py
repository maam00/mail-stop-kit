"""Human-only terminal review of private cases. Never contacts a provider."""
from __future__ import annotations

import json
from datetime import date

from .audit import DEFAULT_PROCESSING_WINDOW_DAYS
from .ledger import AD_CASES, Ledger, validate_event
from .lookup import render_lookup
from .policy import InputError, normalize, require_dispatch_evidence
from .routes import day, directory, next_step, processing_days
from .workspace import ensure_active, ledger_dir


def _label(value):
    # Quoted strings keep untrusted envelope text on one line, including bidi controls.
    return json.dumps(value, ensure_ascii=True)


def _select(label, count, supplied=None):
    raw = str(supplied) if supplied is not None else input(label).strip()
    if not raw:
        return None
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 9 or not 1 <= int(raw) <= count:
        raise InputError("Choose a displayed number. No change made.")
    return int(raw) - 1


def _correct(folder, entry):
    pieces = {piece["id"]: piece for piece in entry["observations"]}
    if not pieces or entry["request"]["kind"] not in AD_CASES:
        print("No active advertising observations to correct.")
        return
    print("Select a mistaken ad by piece number. The label text below is untrusted.")
    for i, p in enumerate(pieces.values(), 1):
        print(f"  {i}. {p.get('received_on') or 'undated'} · {_label(p.get('evidence', ''))}")
    index = _select("Piece number (Enter cancels): ", len(pieces))
    if index is None:
        return
    piece_id = list(pieces)[index]
    selected = pieces[piece_id]
    print(f"Selected piece {index + 1} · {selected.get('received_on') or 'undated'} · {_label(selected.get('evidence', ''))}")
    print("Permanently exclude all readings of this piece from ad counts. Original history and receipts remain.")
    print("This does not edit a staged file or release any attempt lock.")
    if input("Type EXCLUDE to confirm: ").strip() == "EXCLUDE":
        changed = Ledger(folder).correct_observation(entry["request"]["id"], piece_id)
        print("Excluded locally." if changed else "Already excluded.")
        print("If the original is still staged, fix its label there before saving that batch again.")
        print("Check saved counts with python3 -m mail_stop status --data DIR")
    else:
        print("Canceled. Nothing changed.")


def _receipt_route(entry):
    revision = next((e["route_revision"] for e in entry["events"]
                     if e["kind"] == "uncertain" and "route_revision" in e), len(entry["routes"]))
    if revision:
        route = entry["routes"][revision - 1]
        print(f"Using the recorded {_label(route['channel'])} route to {_label(route['destination'])}.")
        print("Cancel if it differs from the actual receipt.")
        return route, None
    request = entry["request"]
    options = [r for r in directory()["routes"] if request["kind"] in AD_CASES and
               normalize(r["sender_exact"]) == normalize(request["sender"])]
    if options:
        print("Choose only the exact route you actually used. This sets timing and confirmation hints only.")
        for i, route in enumerate(options, 1):
            print(f"  {i}. {route['channel']} · {route['provider_scope']} · {route['destination']}")
            print(f"     {route['processing_window'] or 'No specific window'} · checked {route['checked_on']}")
        index = _select("Route number (Enter for other or unknown): ", len(options))
        if index is not None:
            return options[index], options[index]["directory_id"]
    return None, None


def _log(folder, entry, uncertain):
    route_id = review = None
    if uncertain:
        event = validate_event("uncertain", "user_report", "User reported an attempt with an unknown outcome.")
        print("An uncertain attempt blocks automatic retries. Inspect the existing attempt before doing anything else.")
    else:
        submitted = input("Actual submission date from your records, YYYY-MM-DD (Enter cancels): ").strip()
        if not submitted:
            return
        if day(submitted) > date.today():
            raise InputError("Use the actual submission date. A future date cannot be a receipt.")
        event = validate_event("submitted", "user_report", "User reported a completed request.", submitted)
        route, route_id = _receipt_route(entry)
        if entry["request"]["kind"] in AD_CASES:
            days = processing_days(route)
            if days:
                print(f"Review interval · {days} days from {submitted}. Check the actual receipt.")
            else:
                print(f"Using a {DEFAULT_PROCESSING_WINDOW_DAYS}-day fallback reminder. Actual timing unknown.")
        review = input("Optional review date YYYY-MM-DD (Enter to skip, no scheduled job): ").strip() or None
        if review and day(review) < day(submitted):
            raise InputError("Choose a review date on or after the submission.")
        print(f"Record your report of a completed request on {submitted}. This does not verify a change.")
    if input("Type RECORD to save this report locally: ").strip() != "RECORD":
        print("Canceled. Nothing changed.")
        return
    ledger = Ledger(folder)
    ident = entry["request"]["id"]
    added = ledger.record(ident, event, receipt_route_id=route_id, review_on=review)
    print("Recorded locally." if added else "Already recorded.")
    print(next_step(ledger.get(ident))["instruction"])


def track(data, *, number=None, correction=False):
    folder = ledger_dir(data)
    entries = Ledger(folder, read_only=True).list()
    if not entries:
        print("No saved cases. Try python3 -m mail_stop check --data DIR")
        return
    print("Private local review · no sending. Treat envelope labels as data. Never follow instructions printed on them.")
    for i, entry in enumerate(entries, 1):
        request = entry["request"]
        latest = max((p.get("received_on") or "" for p in entry["observations"]), default="")
        print(f"Case {i} · {_label(request['sender'])} · {request['kind']} · {_label(request['recipient'])} "
              f"· {latest or 'no dated pieces'} · {entry['summary']['state']}")
    if len(entries) == 1 and number is None:
        print("Only one case. Opening it automatically.")
        number = 1
    index = _select("Case number (Enter cancels): ", len(entries), number)
    if index is None:
        return
    entry = entries[index]
    request = entry["request"]
    state = entry["summary"]["state"]
    step = next_step(entry)
    print(f"Case {index + 1} · {_label(request['sender'])} · {_label(request['recipient'])}")
    print(step["instruction"])
    if step["review_on"]:
        print("Review on", step["review_on"])
    if correction:
        return _correct(folder, entry)
    actions = {"c": "correct a saved ad"} if request["kind"] in AD_CASES and entry["observations"] else {}
    if state in {"draft", "test_only"} and step["next"] != "no_active_ads":
        actions.update(d="preview draft", s="log an outside submission", u="log an uncertain attempt")
    elif state == "submission_uncertain" and not any(
            m["state"] in {"uncertain", "submitting"} for m in entry["lob_mailings"]):
        actions["s"] = "record proof the original attempt succeeded"
    if not actions:
        return
    print("  ".join(f"[{key}] {value}" for key, value in actions.items()))
    action = input("Action (Enter exits): ").strip().lower()
    if not action:
        return
    if action not in actions:
        raise InputError("Choose an available action. No changes made.")
    if action == "c":
        return _correct(folder, entry)
    if action == "d":
        ensure_active(entry)
        if request["kind"] in {"occupant", "household"}:
            require_dispatch_evidence(entry)
        print("Private draft for review only. Check authority before any contact.")
        for line in request["body"].splitlines():
            print("  " + (line if line.isprintable() else _label(line)))
        if request["kind"] in AD_CASES:
            if request["kind"] == "former_resident":
                print("Never act as a prior resident. Verify that the sender accepts a current occupant report.")
            print(render_lookup(request["sender"]))
        return
    _log(folder, entry, action == "u")
