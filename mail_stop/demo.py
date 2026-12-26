"""A fictional two-session mailbox. Never open a household ledger or a provider."""
from __future__ import annotations

import hashlib
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path

from . import routes
from .audit import audit_recurrence
from .ledger import Ledger
from .policy import InputError, plan


_START = date(2027, 1, 1)
_HOME = {
    "address": "100 Example Lane Unit 4\nExampletown, FL 00000",
    "residents": ["Alex Example", "Sam Example"],
    "former_residents": ["Taylor Former"],
}
_MARKER = ".mail-stop-demo-v1"
_SNAPSHOT = "handoff.sqlite3"
_HEADER = b"Mail Stop Kit | synthetic data only | v1\n"


def _piece(ident, day, evidence, **fields):
    # Simulated human review is confined to these fixtures. Never accept user mail.
    return {
        "id": ident, "sender": "Xfinity", "recipient": "Current Resident",
        "address": _HOME["address"], "kind": "advertisement", "evidence": evidence,
        "observation_type": "physical", "received_on": (_START + timedelta(days=day)).isoformat(),
        "reviewed_fields": ["sender", "recipient", "address", "kind", "evidence"],
        **fields,
    }


def _first_batch():
    return plan(_HOME, [
        _piece("benefits", 0, "Explanation of Benefits", sender="Example Health", recipient="Alex Example"),
        _piece("letter", 0, "Sealed letter", sender="Example Bank", recipient="Taylor Former",
               kind="unknown", mail_class="first_class"),
        _piece("unknown", 0, "Catalog", sender="Example Shop", recipient="Jamie Unknown"),
        _piece("X0", 0, "Internet offer", recipient="Taylor Former or Current Resident"),
        _piece("V0", 0, "Coupon envelope", sender="Valpak"),
    ])


def _day_fifty():
    return _piece("X1", 50, "Internet promotion in the mailbox")


def _second_batch(without_late):
    pieces = [
        _day_fifty(),  # Same observation ID as the one in the ledger.
        _piece("X2", 65, "Service bill. Payment due", recipient="Sam Example"),
        _piece("X3", 65, "Internet offer", address=_HOME["address"].replace("Unit 4", "Unit 9")),
        _piece("X4", 65, "Digest preview only. Never delivered.", observation_type="preview"),
    ]
    if not without_late:
        pieces.append(_piece("X5", 65, "New internet promotion in the mailbox"))
    return plan(_HOME, pieces)


def _seed(ledger, first):
    ledger.add_plan(first)
    ids = {row["piece"]["id"]: row["request"]["id"] for row in first["pieces"] if row["request"]}
    for key, provider in (("X0", "xfinity"), ("V0", "valpak")):
        # These confirmations belong solely to the fictional scenario.
        route = dict(routes.template(provider), checked_on=_START.isoformat(), verification="verified",
                     scope_confirmed=True, authority_confirmed=True, steps_confirmed=True)
        routes.attach(ledger, ids[key], route, today=_START)
    for key, kind, source, note in (
        ("X0", "submitted", "user_report", "Household requested advertising removal."),
        ("X0", "acknowledged", "provider_message", "Request received."),
        ("V0", "uncertain", "user_report", "Form timed out before confirmation."),
    ):
        ledger.record(ids[key], {"kind": kind, "source": source, "observed_on": _START.isoformat(),
                                 "evidence": "SIMULATION ONLY. " + note})
    ledger.add_plan(plan(_HOME, [_day_fifty()]))


def _marker(snapshot):
    return _HEADER + hashlib.sha256(snapshot).hexdigest().encode()


def _load_handoff(folder, resume):
    """Accept only a complete demo pair. No SQLite connection to a user path."""
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise InputError("Use a dedicated demo directory, never a file or symlink.")
    names = {path.name for path in folder.iterdir()} if folder.exists() else set()
    if not names:
        if resume:
            raise InputError("No demo handoff found. Run demo --stage start with the same --data directory.")
        return None
    if names != {_MARKER, _SNAPSHOT}:
        raise InputError("This directory contains other files. Nothing changed. Use a new, empty demo directory.")
    for name, size_limit in ((_MARKER, 256), (_SNAPSHOT, 1_000_000)):
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > size_limit:
            raise InputError("Unsafe demo files. Start the demo in a new directory.")
    marker = (folder / _MARKER).read_bytes()
    if not marker.startswith(_HEADER):
        raise InputError("Missing demo marker. Start in a new, empty directory.")
    snapshot = (folder / _SNAPSHOT).read_bytes()
    if marker != _marker(snapshot):
        raise InputError("Demo handoff changed. Start the demo in a new directory.")
    return snapshot


def _write_new(path, data):
    # Exclusive creation also protects a concurrent start from being overwritten.
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as handle:
        handle.write(data)


def run_demo(data: Path | str | None = None, stage: str = "all", without_late: bool = False) -> dict:
    """Run on disposable SQLite. Optionally freeze or reopen the day-50 handoff."""
    if stage not in {"all", "start", "resume"}:
        raise InputError("Choose --stage all, start or resume.")
    if stage != "all" and not data:
        raise InputError("Use --data with a dedicated demo directory for start or resume.")
    if stage == "start" and without_late:
        raise InputError("--without-late applies to the second batch. Use --stage resume or all.")
    folder = Path(data).expanduser().absolute() if data else None
    snapshot = _load_handoff(folder, stage == "resume") if folder else None
    handoff = "reopened" if snapshot is not None else ("saved" if folder else "temporary")
    first = _first_batch()
    with tempfile.TemporaryDirectory(prefix="mail-stop-demo-") as temp:
        if snapshot is not None:
            _write_new(Path(temp) / "mail-stop.sqlite3", snapshot)
        ledger = Ledger(temp)
        if snapshot is None:
            _seed(ledger, first)
            if folder:
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                snapshot = ledger.path.read_bytes()
                _write_new(folder / _SNAPSHOT, snapshot)
                _write_new(folder / _MARKER, _marker(snapshot))
        entries = ledger.list()

    expected = [row["request"] for row in first["pieces"] if row["request"]]
    if len(entries) != len(expected) or any(entry["request"] not in expected for entry in entries):
        raise InputError("This handoff does not match the demo. Start in a new directory.")
    day = _START + timedelta(days=50 if stage == "start" else 65)
    batch = None if stage == "start" else _second_batch(without_late)
    audit = audit_recurrence(entries, plan_value=batch, today=day)
    flagged = {row["id"] for row in audit["repeat_offenders"]}
    cases = [
        {"id": entry["request"]["id"], "sender": entry["request"]["sender"],
         "state": entry["summary"]["state"],
         "next": ("review_new_observation" if entry["request"]["id"] in flagged
                  else routes.next_step(entry, today=day)["next"]),
         "events": [event["kind"] for event in entry["events"]]}
        for entry in entries
    ]
    return {
        "schema_version": 1, "synthetic": True, "external_actions": 0,
        "stage": stage, "without_late": without_late, "handoff": handoff, "cases": cases,
        "day_zero": [{"id": row["piece"]["id"], **row["decision"]} for row in first["pieces"]],
        "audit": audit,
    }


def render_demo(result: dict, *, resume_command=None) -> str:
    """Narrate the policy and auditor's decisions, including the negative control."""
    audit = result["audit"]
    cases = {case["sender"]: case for case in result["cases"]}
    decisions = {row["id"]: row for row in result["day_zero"]}
    lines = ["MAIL STOP KIT   /   OFFLINE DEMO       Fictional mail. Nothing sent.", ""]
    if result["stage"] == "resume":
        lines.append(f"RESUMED   {len(cases)} cases from day 50. Original handoff unchanged.")
    else:
        if result["handoff"] == "reopened":
            lines.extend(["REPLAY    Existing demo found. Original handoff unchanged.", ""])
        lines.append("DAY 0     Five envelopes at a new address")
        if decisions["benefits"]["protected"]:
            lines.append("  PROTECT   Alex's benefits notice overrides a mistaken ad label.")
        if decisions["letter"]["route"] == "return_unopened":
            lines.append('  RETURN    Taylor moved out. Keep sealed. Mark "Not at this address".')
        if decisions["unknown"]["recipient_role"] == "unknown":
            lines.append("  HOLD      Jamie is unfamiliar. Ask the household first.")
    if decisions["X0"]["route"] == "draft_occupant" and cases["Xfinity"]["state"] == "provider_acknowledged":
        lines.append('  XFINITY   "Taylor Former or Current Resident" -> ad-only request acknowledged.')
    if cases["Valpak"]["next"] == "reconcile":
        lines.append("  VALPAK    Form timed out. Check the first attempt. Do not retry.")

    reports = audit["repeat_offenders"] + audit["within_processing_window"] + audit["quiet_so_far"]
    report = next(item for item in reports if item["id"] == cases["Xfinity"]["id"])
    window = report["window_days"]
    records = report["observations"]
    lines.append("")
    if any(row["piece_id"] == "X1" and row["reason"] == "within_window" for row in records):
        lines.append(f"DAY 50    X1 arrived inside Xfinity's {window}-day window. Wait.")
    if result["stage"] == "start":
        lines.extend(["", "NEXT      " + (resume_command or "Run demo --stage resume with the same --data directory.")])
    else:
        labels = {
            "duplicate": "SKIP      Same scan as day 50. Count it once.",
            "protected": "PROTECT   Spouse's service bill. Keep it out of ad removal.",
            "address_mismatch": "RETURN    Wrong unit. Give it back to the carrier unmarked.",
            "preview": "SKIP      Informed Delivery preview. No delivery confirmed.",
            "past_window": f"REVIEW    New ad for this unit, {65 - window} days past the window.",
        }
        lines.extend(["", "DAY 65    Which Xfinity records warrant a follow-up?"])
        for row in sorted(records, key=lambda r: r["piece_id"]):
            if row["reason"] in labels:
                lines.append(f"  {row['piece_id']}   {labels[row['reason']]}")
        ads = report["later_observation_count"]
        late = report["late_observation_count"]
        flags = audit["counts"]["repeat_offenders"]
        lines.extend(["", f"RESULT    {ads} matching ad{'s' if ads != 1 else ''}  /  {late} late  /  "
                          f"{flags} follow-up{'s' if flags != 1 else ''} for review (ads only)"])
        if flags:
            lines.append("          Check the label against the original receipt before acting.")
    lines.append("          No automatic resend. Mail reduction remains unverified.")
    if result["handoff"] == "saved":
        lines.append("          Day 50 handoff saved in the demo directory.")
    return "\n".join(lines)
