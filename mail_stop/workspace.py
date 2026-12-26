"""Shared CLI, local review, and agent views over a single household ledger."""
from __future__ import annotations

from pathlib import Path

from .audit import audit_recurrence
from .ledger import Ledger
from .policy import InputError
from .routes import next_step


def ledger_dir(path) -> Path:
    """Accept both a legacy standalone ledger and an initialized workspace."""
    root = Path(path).expanduser().absolute()
    if (root / ".mail-stop-demo-v1").exists() or (root / "handoff.sqlite3").exists():
        raise InputError("Demo snapshots cannot be used as household workspaces.")
    if root.is_symlink():
        raise InputError("Choose a dedicated directory rather than a symlink.")
    if (root / "mail-stop.sqlite3").exists():
        if (root / "ledger" / "mail-stop.sqlite3").exists() or (root / "household.json").exists():
            raise InputError("Ambiguous ledger location. Keep household workspaces and standalone ledgers separate.")
        return root
    if (root / "ledger" / "mail-stop.sqlite3").exists() or (root / "household.json").exists():
        return root / "ledger"
    return root


def case_summary(entry: dict, *, today=None, late_ids=None) -> dict:
    step = next_step(entry, today, late_ids=late_ids)
    return {"id": step["id"], "state": step["case_state"], "next": step["next"],
            "observations": len(entry["observations"])}


def prepare(ledger: Ledger, plan_value: dict) -> dict:
    """Never label a reopened case as a new request."""
    ids = ledger.add_plan(plan_value)
    cases = [case_summary(ledger.get(ident)) for ident in ids]
    states = {case["state"] for case in cases}
    status = next(iter(states)) if len(states) == 1 else ("mixed" if states else "empty")
    return {"draft_ids": ids, "status": status, "cases": cases,
            "submitted_by_this_call": False, "external_actions": 0}


def handoff(data, *, plan_value=None, save=False, today=None, window_days=None):
    """A small handoff for assistants. Never include free text from the household."""
    directory = ledger_dir(data)
    if not (directory / "mail-stop.sqlite3").is_file():
        raise InputError("No ledger here. Check the path or run setup in a new private directory.")
    ledger = Ledger(directory, read_only=not save)
    if save:
        if plan_value is None:
            raise InputError("A reviewed batch is required to save observations.")
        ledger.add_plan(plan_value)
    conflicts = ledger.conflicts(plan_value) if plan_value else []
    entries = ledger.list()
    audit = audit_recurrence(entries, plan_value=plan_value, today=today, window_days=window_days)
    by_id = {row["id"]: row for bucket in ("repeat_offenders", "within_processing_window", "quiet_so_far")
             for row in audit[bucket]}
    flagged = {row["id"] for row in audit["repeat_offenders"]}
    # Explain how each staged piece affected a case, without exposing the source ID.
    findings = {}
    for key, row in by_id.items():
        for observed in row["observations"]:
            if observed["source"] == "staged_mail":
                findings.setdefault(observed["piece_id"], []).append({
                    "case_id": key, "reason": observed["reason"], "counted": observed["counted"],
                })
    cases = []
    for entry in entries:
        case = case_summary(entry, today=today, late_ids=flagged)
        row = by_id.get(case["id"])
        if row:
            case.update(window_days=row["window_days"], window_source=row["window_source"],
                        delivered_ads=row.get("later_observation_count", 0),
                        late_ads=row.get("late_observation_count", 0))
        cases.append(case)

    # Use ordinals for staged pieces. IDs, sender names and evidence can contain arbitrary text.
    existing = {case["id"] for case in cases}
    pieces = []
    for number, item in enumerate((plan_value or {}).get("pieces", []), start=1):
        request = item["request"]
        case_id = request["id"] if request else None
        decision = item["decision"]
        action = "see_case" if case_id in existing else decision["route"]
        reason = decision["reason"]
        if number in conflicts:
            reason = "Compare this label with the saved evidence. The batch cannot be saved until the conflict is resolved."
        elif action == "see_case":
            reason = "An existing case covers this label. Check its history before acting."
        pieces.append({"number": number, "role": decision["recipient_role"], "reason": reason,
                       "matches": findings.get(item["piece"]["id"], []),
                       "action": "resolve_conflict" if number in conflicts else action,
                       "protected": decision["protected"], "case_id": case_id})
    return {"schema_version": 1, "pieces": pieces, "cases": cases,
            "conflicts": conflicts, "saved": save, "external_actions": 0, "mail_reduction_verified": False}


def render_handoff(report):
    lines = [f"Mail Stop Kit  /  {len(report['cases'])} cases  /  {len(report['pieces'])} pieces reviewed"]
    for item in report["pieces"]:
        case = f"  {item['case_id']}" if item["case_id"] else ""
        flag = "  PROTECTED" if item["protected"] else ""
        lines.append(f"  #{item['number']}  {item['role']}  {item['action']}{case}{flag}")
        lines.append(f"    {item['reason']}")
        for match in item["matches"]:
            lines.append(f"    {match['case_id']}  {match['reason']}")
    for case in report["cases"]:
        line = f"  {case['id']}  {case['state']}  ->  {case['next']}"
        if "delivered_ads" in case:
            line += f"  ({case['delivered_ads']} matched, {case['late_ads']} late, {case['window_days']} days)"
        lines.append(line)
    lines.append("Saved locally." if report["saved"] else "No cases changed.")
    lines.append("Nothing sent. A recorded request does not prove that mail stopped.")
    return "\n".join(lines)
