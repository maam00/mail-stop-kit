"""Closed-loop recurrence auditor and escalation planner.

Cross-checks newly observed mail against prior ledger submissions to detect
repeat offenders past their processing window, rank top recurring junk/former-
resident senders, and recommend concrete next escalations without ever claiming
unverified mail reduction.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime

from .policy import address_key, normalize
from .routes import search as search_routes

DEFAULT_PROCESSING_WINDOW_DAYS = 45


def _parse_iso_day(value: str | None) -> date | None:
    if not value or not isinstance(value, str):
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
    valid = [d for d in dates if d is not None]
    return max(valid) if valid else None


def _alternative_routes(sender: str, used_channel: str | None) -> list[dict]:
    if not sender.strip():
        return []
    matches = search_routes(sender)["routes"]
    exact = [r for r in matches if normalize(r["sender_exact"]) == normalize(sender)]
    pool = exact or matches
    return [
        {
            "directory_id": r["directory_id"],
            "channel": r["channel"],
            "destination": r["destination"],
            "source_url": r["source_url"],
        }
        for r in pool
        if r["channel"] != used_channel
    ]


def audit_recurrence(
    ledger_entries: list[dict],
    *,
    plan_value: dict | None = None,
    today: date | None = None,
    window_days: int = DEFAULT_PROCESSING_WINDOW_DAYS,
) -> dict:
    """Audit submitted opt-outs against later observations and build an escalation report."""
    today = today or date.today()
    pieces = [row["piece"] for row in (plan_value or {}).get("pieces", [])]
    decisions = {row["piece"]["id"]: row["decision"] for row in (plan_value or {}).get("pieces", [])}

    repeat_offenders = []
    within_window = []
    quiet_so_far = []
    pending_submission = []

    for entry in ledger_entries:
        req = entry["request"]
        state = entry["summary"]["state"]
        if state == "closed_by_user":
            continue
        sub_day = _submission_date(entry)
        if sub_day is None:
            pending_submission.append({
                "id": req["id"],
                "sender": req["sender"],
                "kind": req["kind"],
                "state": state,
            })
            continue

        change_day = _change_reported_date(entry)
        latest_route = entry["routes"][-1] if entry.get("routes") else None
        used_channel = latest_route["channel"] if latest_route else None

        # Gather later observations from BOTH ledger mail_observed events and current staged mail.json.
        later_dates = []
        for ev in entry.get("events", []):
            if ev["kind"] == "mail_observed":
                obs = _parse_iso_day(ev.get("observed_on"))
                if obs and obs > sub_day:
                    later_dates.append({"date": obs.isoformat(), "source": "ledger_event", "evidence": ev["evidence"]})

        target_sender = normalize(req["sender"])
        target_addr = address_key(req["address"])
        for piece in pieces:
            obs = _parse_iso_day(piece.get("received_on"))
            if not obs or obs <= sub_day:
                continue
            if normalize(piece.get("sender", "")) == target_sender and address_key(piece.get("address", "")) == target_addr:
                later_dates.append({
                    "date": obs.isoformat(),
                    "source": "staged_mail",
                    "piece_id": piece["id"],
                    "evidence": piece["evidence"],
                })

        days_elapsed = (today - sub_day).days
        if not later_dates:
            quiet_so_far.append({
                "id": req["id"],
                "sender": req["sender"],
                "kind": req["kind"],
                "submitted_on": sub_day.isoformat(),
                "days_since_submission": days_elapsed,
                "state": state,
                "note": "No later pieces recorded in current batch/ledger; continuous coverage is required before concluding suppression.",
            })
            continue

        latest_seen = max(date.fromisoformat(x["date"]) for x in later_dates)
        days_after_sub = (latest_seen - sub_day).days
        past_change = bool(change_day and latest_seen > change_day)
        past_window = days_after_sub >= window_days

        if past_window or past_change:
            alts = _alternative_routes(req["sender"], used_channel)
            escalation_options = []
            if alts:
                escalation_options.append(f"Try alternate verified channel: {alts[0]['directory_id']} ({alts[0]['channel']}: {alts[0]['destination']})")
            if req["kind"] == "former_resident":
                escalation_options.append("Prepare a local USPS delivery office complaint (`mail-stop office-draft`) with dated envelope evidence.")
            escalation_options.append("Check whether the new piece uses a different name variation, list source, or uncompleted confirmation link.")
            repeat_offenders.append({
                "id": req["id"],
                "sender": req["sender"],
                "kind": req["kind"],
                "submitted_on": sub_day.isoformat(),
                "latest_observed_on": latest_seen.isoformat(),
                "days_after_submission": days_after_sub,
                "after_provider_change_report": past_change,
                "later_observation_count": len(later_dates),
                "used_channel": used_channel,
                "alternate_routes": alts,
                "recommended_escalations": escalation_options,
            })
        else:
            within_window.append({
                "id": req["id"],
                "sender": req["sender"],
                "kind": req["kind"],
                "submitted_on": sub_day.isoformat(),
                "latest_observed_on": latest_seen.isoformat(),
                "days_after_submission": days_after_sub,
                "window_days": window_days,
                "note": f"Observed within {window_days}-day print-cycle lag; wait before escalating or resending.",
            })

    # Rank recurring junk & former-resident senders in the current batch.
    junk_counter: Counter[str] = Counter()
    former_counter: Counter[str] = Counter()
    for p in pieces:
        dec = decisions.get(p["id"], {})
        sender = p.get("sender") or "(unidentified)"
        if p.get("kind") == "advertisement":
            junk_counter[sender] += 1
        if dec.get("recipient_role") == "former_resident":
            former_counter[sender] += 1

    return {
        "schema_version": 1,
        "audited_on": today.isoformat(),
        "processing_window_days": window_days,
        "counts": {
            "repeat_offenders": len(repeat_offenders),
            "within_processing_window": len(within_window),
            "quiet_so_far": len(quiet_so_far),
            "pending_submission": len(pending_submission),
        },
        "repeat_offenders": repeat_offenders,
        "within_processing_window": within_window,
        "quiet_so_far": quiet_so_far,
        "pending_submission": pending_submission,
        "top_junk_senders": [{"sender": s, "count": c} for s, c in junk_counter.most_common(10)],
        "top_former_resident_senders": [{"sender": s, "count": c} for s, c in former_counter.most_common(10)],
        "mail_reduction_verified": False,
        "note": "Audit compares recorded ledger submissions against observed mail dates; silence alone does not prove permanent suppression.",
    }


def render_audit_markdown(report: dict) -> str:
    c = report["counts"]
    lines = [
        f"# Mail Stop Recurrence Audit — {report['audited_on']}",
        "",
        (
            f"**Status:** {c['repeat_offenders']} repeat offender(s) past {report['processing_window_days']}d · "
            f"{c['within_processing_window']} within print-cycle lag · "
            f"{c['quiet_so_far']} quiet since submission · "
            f"{c['pending_submission']} pending submission"
        ),
        "",
    ]
    if report["repeat_offenders"]:
        lines.append("## Repeat Offenders — Escalation Recommended")
        for item in report["repeat_offenders"]:
            lines.append(
                f"- **{item['sender']}** (`{item['id']}`): submitted {item['submitted_on']}, "
                f"still observed on {item['latest_observed_on']} ({item['days_after_submission']} days later)"
            )
            for step in item["recommended_escalations"]:
                lines.append(f"  - {step}")
        lines.append("")
    if report["within_processing_window"]:
        lines.append("## Within Print-Cycle Lag (Wait — Do Not Resend Yet)")
        for item in report["within_processing_window"]:
            lines.append(
                f"- **{item['sender']}**: submitted {item['submitted_on']}, observed {item['latest_observed_on']} "
                f"({item['days_after_submission']}/{item['window_days']} days)"
            )
        lines.append("")
    if report["top_junk_senders"]:
        lines.append("## Top Recurring Advertising Senders (Current Batch)")
        for row in report["top_junk_senders"]:
            lines.append(f"- {row['sender']}: {row['count']}")
        lines.append("")
    lines.append(f"_{report['note']}_")
    return "\n".join(lines) + "\n"
