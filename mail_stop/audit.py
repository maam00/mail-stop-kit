"""Compare a submitted advertising request with reviewed physical observations.

A case, an observation of an individual piece, and a note about that piece
have different identities. Neither a note nor a provider reply proves delivery.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from .policy import (
    InputError, address_key, decide, normalize, observation_type, prescreen, protected_cues,
)
from .routes import next_step, processing_days, search as search_routes, submission_route

DEFAULT_PROCESSING_WINDOW_DAYS = 45
ROLES = {"household": "household", "occupant": "current_resident", "former_resident": "former_resident"}


def _parse_iso_day(value: str | None) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _submission_date(entry: dict) -> date | None:
    for event in entry.get("events", []):
        if event["kind"] == "submitted":
            return _parse_iso_day(event.get("observed_on") or event.get("recorded_at"))
    for mailing in entry.get("lob_mailings", []):
        if mailing.get("mode") == "live" and mailing.get("state") == "accepted":
            return _parse_iso_day(mailing.get("claimed_at"))
    return None


def _change_reported_date(entry: dict) -> date | None:
    dates = [
        _parse_iso_day(e.get("observed_on") or e.get("recorded_at"))
        for e in entry.get("events", [])
        if e["kind"] == "change_reported"
    ]
    return max((d for d in dates if d is not None), default=None)


def _alternative_routes(sender: str, used_channel: str | None) -> list[dict]:
    # Directory suggestions are unverified research. Never propose a fuzzy match.
    if not used_channel or not normalize(sender):
        return []
    return [
        {k: route[k] for k in ("directory_id", "channel", "destination", "source_url")}
        for route in search_routes(sender)["routes"]
        if route["channel"] != used_channel and normalize(route["sender_exact"]) == normalize(sender)
    ]


def _exclusion(piece, req, household):
    if not piece["is_mailpiece"]:
        return "not_mail"
    source = observation_type(piece)
    if source != "physical":
        return "preview" if source == "preview" else "unconfirmed_delivery"
    if protected_cues(piece):
        return "protected"
    if prescreen(piece):
        return "prescreen"
    if piece["kind"] != "advertisement":
        return "not_advertising"
    if not {"sender", "recipient", "address", "kind"} <= set(piece["reviewed_fields"]):
        return "unreviewed"
    if not normalize(piece["sender"]) or normalize(piece["sender"]) != normalize(req["sender"]):
        return "sender_mismatch"
    if address_key(piece["address"]) != address_key(req["address"]):
        return "address_mismatch"
    if piece["lookalike"] or piece["forwarded"]:
        return "ambiguous"

    # Reapply today's policy even for saved observations. Without a current
    # roster only the original case's explicitly recorded name and role apply.
    if household is None:
        household = {
            "address": req["address"],
            "residents": [req["recipient"]] if req["kind"] == "household" else [],
            "former_residents": [req["recipient"]] if req["kind"] == "former_resident" else [],
        }
    decision = decide(piece, household)
    if decision["recipient_role"] != ROLES[req["kind"]]:
        return "role_mismatch"
    if req["kind"] != "occupant" and normalize(piece["recipient"]) != normalize(req["recipient"]):
        return "recipient_mismatch"
    if decision["route"] != "draft_" + req["kind"]:
        return "ambiguous"
    return None


def _row(ident, day, source, reason):
    return {"piece_id": ident, "date": day, "source": source, "reason": reason,
            "counted": reason in {"within_window", "past_window"}, "late": reason == "past_window"}


def _observations(entry, staged, household, submitted, today, days, conflicts, corrected):
    """One vote per stable local ID, even when ledger and staging both contain it."""
    req = entry["request"]
    by_id = defaultdict(list)
    for source, pieces in (("ledger_piece", entry.get("observations", [])),
                           ("ledger_piece", entry.get("excluded_observations", [])), ("staged_mail", staged)):
        for piece in pieces:
            seen = _parse_iso_day(piece.get("received_on"))
            if piece["id"] in corrected:
                reason = "corrected"
            elif not seen:
                reason = "missing_date"
            elif seen <= submitted:
                reason = "on_or_before_submission"
            elif seen > today:
                reason = "future_date"
            else:
                reason = _exclusion(piece, req, household)
                if reason is None:
                    reason = "past_window" if (seen - submitted).days > days else "within_window"
            by_id[piece["id"]].append(_row(piece["id"], piece.get("received_on"), source, reason))

    rows = []
    counted = set()
    for ident, copies in by_id.items():
        # A reused ID with conflicting dates or eligibility needs a human.
        # Do not silently take whichever snapshot happened to arrive first.
        conflict = ident in conflicts or len({(r["date"], r["reason"]) for r in copies}) > 1
        for row in copies:
            if conflict and row["counted"]:
                row = _row(ident, row["date"], row["source"], "id_conflict")
            if row["counted"]:
                key = (ident, row["date"])
                if key in counted:
                    row = _row(ident, row["date"], row["source"], "duplicate")
                counted.add(key)
            rows.append(row)

    for index, event in enumerate(entry.get("events", []), start=1):
        if event["kind"] != "mail_observed":
            continue
        # Old free-text notes lack reviewed sender/role/unit/kind. Retain their
        # provenance but never infer those fields from a date or text similarity.
        ident, seen = event.get("reference"), event.get("observed_on")
        if event["source"] == "selected_digest":
            reason = "preview"
        elif (ident, seen) in counted:
            reason = "duplicate"
        else:
            reason = "unverified_note"
        rows.append(_row(ident if ident in by_id else f"event-{index}", seen, "ledger_event", reason))
    return rows


def _ambiguous_ids(entries, staged_rows):
    """A single ID cannot refer to ads for two different scopes or senders."""
    targets = defaultdict(set)
    for entry in entries:
        if entry["request"]["kind"] in ROLES:
            for piece in entry.get("observations", []):
                targets[piece["id"]].add(entry["request"]["id"])
    for row in staged_rows:
        targets[row["piece"]["id"]].add((row.get("request") or {}).get("id"))
    return {ident for ident, values in targets.items() if len(values) > 1}


def _corrected_ids(entries):
    """A replay in staging must not restore a corrected ID, even under a new sender."""
    return {piece["id"] for entry in entries for piece in entry.get("excluded_observations", [])}


def has_late_ledger_ad(entry, today):
    """Apply the same evidence rule to the single-case agenda, without a staged batch."""
    submitted = _submission_date(entry)
    if entry["request"]["kind"] not in ROLES or not submitted or submitted >= today:
        return False
    days = processing_days(submission_route(entry)) or DEFAULT_PROCESSING_WINDOW_DAYS
    rows = _observations(entry, [], None, submitted, today, days, set(), _corrected_ids([entry]))
    return any(row["late"] for row in rows)


def audit_recurrence(
    ledger_entries: list[dict],
    *,
    plan_value: dict | None = None,
    today: date | None = None,
    window_days: int | None = None,
) -> dict:
    """Flag a case only for an in-scope physical ad strictly past its window."""
    today = today or date.today()
    if window_days is not None and (type(window_days) is not int or window_days < 1):
        raise InputError("The audit window must be a positive whole number of days.")
    staged_rows = (plan_value or {}).get("pieces", [])
    conflicts = _ambiguous_ids(ledger_entries, staged_rows)
    corrected = _corrected_ids(ledger_entries)
    staged = defaultdict(list)
    advertising, former = Counter(), Counter()
    for row in staged_rows:
        piece = row["piece"]
        staged[normalize(piece["sender"])].append(piece)
        seen = _parse_iso_day(piece.get("received_on"))
        if (piece["id"] not in conflicts and piece["id"] not in corrected
                and row.get("request") and observation_type(piece) == "physical"
                and seen and seen <= today):
            advertising[piece["sender"]] += 1
            if row["decision"]["recipient_role"] == "former_resident":
                former[piece["sender"]] += 1

    groups = {"repeat_offenders": [], "within_processing_window": [], "quiet_so_far": [], "pending_submission": []}
    for entry in ledger_entries:
        req = entry["request"]
        state = entry["summary"]["state"]
        if state == "closed_by_user" or req["kind"] not in ROLES:
            continue
        item = {"id": req["id"], "sender": req["sender"], "kind": req["kind"], "state": state}
        submitted = _submission_date(entry)
        if submitted is None or submitted > today:
            step = next_step(entry, today)
            item.update(next=step["next"], note=step["instruction"])
            groups["pending_submission"].append(item)
            continue

        route = submission_route(entry)
        route_days = processing_days(route)
        days = window_days or route_days or DEFAULT_PROCESSING_WINDOW_DAYS
        source = "override" if window_days else ("route" if route_days else "fallback")
        evidence = _observations(entry, staged[normalize(req["sender"])], (plan_value or {}).get("household"),
                                 submitted, today, days, conflicts, corrected)
        matches = [r for r in evidence if r["counted"]]
        item.update(
            submitted_on=submitted.isoformat(), days_since_submission=(today - submitted).days,
            used_channel=route["channel"] if route else None, window_days=days, window_source=source,
            route_window_days=route_days, observations=evidence, later_observation_count=len(matches),
            late_observation_count=sum(r["late"] for r in matches),
        )
        if not matches:
            item["note"] = "No matching physical ads recorded. Coverage is unknown."
            groups["quiet_so_far"].append(item)
            continue

        latest = max(date.fromisoformat(row["date"]) for row in matches)
        change = _change_reported_date(entry)
        item.update(latest_observed_on=latest.isoformat(), days_after_submission=(latest - submitted).days,
                    after_provider_change_report=bool(change and latest > change))
        if not item["late_observation_count"]:
            item["note"] = "All matching ads fell inside the review window. Wait and keep the receipt."
            groups["within_processing_window"].append(item)
            continue

        alts = _alternative_routes(req["sender"], item["used_channel"])
        steps = ["Check the label, original receipt, list scope and any outstanding confirmation. Do not automatically resend."]
        if alts:
            steps.append(f"Unverified directory lead for review only: {alts[0]['directory_id']} ({alts[0]['channel']}).")
        item.update(alternate_routes=alts, recommended_escalations=steps)
        groups["repeat_offenders"].append(item)

    return {
        "schema_version": 1,
        "audited_on": today.isoformat(),
        "processing_window_days": window_days or DEFAULT_PROCESSING_WINDOW_DAYS,
        "window_override_days": window_days,
        "counts": {key: len(value) for key, value in groups.items()},
        **groups,
        "top_junk_senders": [{"sender": s, "count": c} for s, c in advertising.most_common(10)],
        "top_former_resident_senders": [{"sender": s, "count": c} for s, c in former.most_common(10)],
        "mail_reduction_verified": False,
        "note": "Only reviewed physical ads count. Selected observations cannot establish suppression or mail reduction.",
    }


def _literal(value):
    """Keep user-controlled IDs and sender names inside one Markdown code span."""
    return "`" + "".join(c if c.isprintable() and c != "`" else f"\\u{ord(c):04x}" for c in value) + "`"


def render_audit_markdown(report: dict) -> str:
    counts = report["counts"]
    lines = [
        f"# Mail Stop Recurrence Audit — {report['audited_on']}",
        "",
        f"{counts['repeat_offenders']} for review · {counts['within_processing_window']} within window · "
        f"{counts['quiet_so_far']} without a matching ad · {counts['pending_submission']} without a recorded submission",
        "",
    ]
    for bucket, title in (
        ("repeat_offenders", "Past the window — review only"),
        ("within_processing_window", "Within the window"),
        ("quiet_so_far", "No matching physical ads recorded"),
        ("pending_submission", "Pending or uncertain"),
    ):
        if not report[bucket]:
            continue
        lines.append(f"## {title}")
        for item in report[bucket]:
            lines.append(f"- {_literal(item['sender'])} ({_literal(item['id'])})")
            if "submitted_on" in item:
                lines.append(
                    f"  - Submitted {item['submitted_on']} · {item['window_days']} days ({item['window_source']}) · "
                    f"{item['later_observation_count']} matching ads · {item['late_observation_count']} late"
                )
                for row in item["observations"]:
                    lines.append(f"  - {_literal(row['piece_id'])} · {row['date'] or 'undated'} · {row['source']} · {row['reason'].replace('_', ' ')}")
            if item.get("note"):
                lines.append(f"  - {item['note']}")
            for step in item.get("recommended_escalations", []):
                lines.append(f"  - {step}")
        lines.append("")
    lines.append(f"_{report['note']}_")
    return "\n".join(lines) + "\n"
