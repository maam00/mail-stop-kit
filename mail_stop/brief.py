"""Local morning brief, action triage, and calendar/Reminders export.

Separates important/protected mail from advertising opt-outs, former-resident
returns, and ledger follow-ups without inventing unseen contents or deadlines.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone

from .audit import audit_recurrence
from .policy import normalize
from .routes import directory, next_step

OBSERVED_DATE_PATTERNS = (
    re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b"),
    re.compile(r"\b(\d{1,2}/\d{1,2}/20\d{2})\b"),
    re.compile(
        r"\b((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+20\d{2})\b",
        re.I,
    ),
)


def _extract_observed_date(text_value: str) -> str | None:
    if not text_value:
        return None
    for pattern in OBSERVED_DATE_PATTERNS:
        match = pattern.search(text_value)
        if not match:
            continue
        raw = match.group(1).replace(",", "")
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%B %d %Y", "%b %d %Y"):
            try:
                return datetime.strptime(raw, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _suggest_routes(sender: str) -> list[dict]:
    """Return unverified directory suggestions whose sender_exact matches conservatively."""
    if not sender.strip():
        return []
    norm_sender = normalize(sender)
    if not norm_sender:
        return []
    matches = []
    for entry in directory()["routes"]:
        entry_norm = normalize(entry["sender_exact"])
        if entry_norm == norm_sender:
            matches.append({
                "directory_id": entry["directory_id"],
                "sender_exact": entry["sender_exact"],
                "channel": entry["channel"],
                "destination": entry["destination"],
                "verification": entry["verification"],
                "exact_name_match": entry_norm == norm_sender,
            })
    return matches


def build_brief(plan_value: dict, *, ledger_entries: list[dict] | None = None, today: date | None = None) -> dict:
    """Turn a reviewed or staged plan (+ optional ledger) into an actionable morning brief."""
    today = today or date.today()
    needs_attention = []
    junk_opt_outs = []
    tracked = []
    known = {entry["request"]["id"]: entry for entry in (ledger_entries or [])}
    excluded = {piece["id"] for entry in known.values() for piece in entry.get("excluded_observations", [])}
    audit = audit_recurrence(ledger_entries or [], plan_value=plan_value, today=today)
    late = {item["id"] for item in audit["repeat_offenders"]}
    steps = {k: next_step(entry, today, late_ids=late) for k, entry in known.items()}
    return_to_sender = []
    awaiting_review = []
    ignored_nonmail = []

    for row in plan_value["pieces"]:
        piece = row["piece"]
        decision = row["decision"]
        request = row["request"]
        route = decision["route"]

        item_base = {
            "id": piece["id"],
            "sender": piece["sender"] or "(unidentified sender)",
            "recipient": piece["recipient"] or "(unidentified recipient)",
            "recipient_role": decision["recipient_role"],
            "kind": piece["kind"],
            "received_on": piece["received_on"],
            "route": route,
            "reason": decision["reason"],
            "evidence": piece["evidence"],
            "protected": decision["protected"],
        }

        if route == "ignore_nonmail":
            ignored_nonmail.append(item_base)
            continue

        if request and piece["id"] in excluded:
            awaiting_review.append({**item_base, "route": "review", "missing_review_fields": [],
                                    "reason": "This ad was excluded. Check the staged label before saving."})
            continue
        if request and request["id"] in known:
            entry = known[request["id"]]
            tracked.append({**item_base, "draft_id": request["id"], "state": entry["summary"]["state"],
                            "next": steps[request["id"]]["next"]})
            continue

        if route in {"draft_household", "draft_occupant", "draft_former_resident", "self_service_prescreen"}:
            junk_opt_outs.append({
                **item_base,
                "draft_id": request["id"] if request else None,
                "suggested_directory_routes": _suggest_routes(piece["sender"]),
            })
            continue

        if route == "return_unopened":
            return_to_sender.append({
                **item_base,
                "return_note": decision["return_note"],
            })
            continue

        # route == "review": separate protected/important/personal/lookalike/forwarded from incomplete review.
        reviewed = set(piece["reviewed_fields"])
        is_important_or_flagged = (
            decision["protected"]
            or piece["kind"] in {"potentially_important", "personal"}
            or piece["lookalike"]
            or piece["forwarded"]
            or (decision["recipient_role"] == "unknown" and {"recipient", "address"} <= reviewed)
        )
        if is_important_or_flagged:
            observed_cue_date = _extract_observed_date(piece["evidence"])
            needs_attention.append({
                **item_base,
                "observed_cue_date": observed_cue_date,
                "date_note": (
                    "Date extracted literally from visible evidence text; inspect the physical piece to confirm any real deadline."
                    if observed_cue_date
                    else "No date observed in visible cues."
                ),
            })
        else:
            missing = [f for f in ("recipient", "address", "sender", "kind") if f not in reviewed]
            awaiting_review.append({
                **item_base,
                "missing_review_fields": missing,
            })

    followups = []
    if ledger_entries:
        for entry in ledger_entries:
            step = steps[entry["request"]["id"]]
            if step["next"] in {"reconcile", "confirmation_needed", "review_due", "review_new_observation", "ready_for_review"}:
                followups.append({
                    "id": step["id"],
                    "sender": step["sender"],
                    "kind": step["kind"],
                    "next": step["next"],
                    "instruction": step["instruction"],
                    "review_on": step["review_on"],
                    "channel": (step["route"] or {}).get("channel"),
                    "destination": (step["route"] or {}).get("destination"),
                })

    return {
        "schema_version": 1,
        "generated_on": today.isoformat(),
        "household_address": plan_value["household"]["address"],
        "counts": {
            "total_pieces": len(plan_value["pieces"]),
            "needs_attention": len(needs_attention),
            "junk_opt_outs": len(junk_opt_outs),
            "tracked": len(tracked),
            "return_to_sender": len(return_to_sender),
            "awaiting_review": len(awaiting_review),
            "ignored_nonmail": len(ignored_nonmail),
            "ledger_followups": len(followups),
        },
        "needs_attention": needs_attention,
        "junk_opt_outs": junk_opt_outs,
        "tracked": tracked,
        "return_to_sender": return_to_sender,
        "awaiting_review": awaiting_review,
        "ignored_nonmail": ignored_nonmail,
        "ledger_followups": followups,
        "note": "Local brief only. Preview images do not prove physical delivery or reveal sealed contents; nothing was contacted or submitted.",
    }


def render_markdown(brief: dict) -> str:
    c = brief["counts"]
    lines = [
        f"# Physical Mail Brief — {brief['generated_on']}",
        "",
        (
            f"**Summary:** {c['needs_attention']} needs attention · "
            f"{c['junk_opt_outs']} ad preferences to review · "
            f"{c['return_to_sender']} return unopened · "
            f"{c['awaiting_review']} awaiting review · "
            f"{c['ledger_followups']} ledger follow-ups"
        ),
        "",
    ]

    if brief["needs_attention"]:
        lines.append("## Needs Attention (Protected / Important / Flagged)")
        for item in brief["needs_attention"]:
            cue = f" (observed date cue: {item['observed_cue_date']})" if item["observed_cue_date"] else ""
            lines.append(f"- **{item['sender']}** → {item['recipient']} [{item['kind']}]{cue}")
            lines.append(f"  - Why: {item['reason']}")
            if item["evidence"]:
                lines.append(f"  - Visible cues: {item['evidence']}")
        lines.append("")

    if brief["junk_opt_outs"]:
        lines.append("## Advertising preferences to review")
        for item in brief["junk_opt_outs"]:
            route_hint = ""
            if item["suggested_directory_routes"]:
                first = item["suggested_directory_routes"][0]
                route_hint = f" · suggested route: `{first['directory_id']}` ({first['channel']}: {first['destination']})"
            draft_label = f" · draft `{item['draft_id']}`" if item["draft_id"] else ""
            lines.append(f"- **{item['sender']}** ({item['recipient_role']} → `{item['route']}`){draft_label}{route_hint}")
        lines.append("")

    if brief.get("tracked"):
        lines.append("## Already tracked · check existing case before taking action")
        for item in brief["tracked"]:
            lines.append(f"- **{item['sender']}** · {item['state']} · {item['next']} · `{item['draft_id']}`")
        lines.append("")

    if brief["return_to_sender"]:
        lines.append("## Former Resident — Return Unopened")
        for item in brief["return_to_sender"]:
            lines.append(f"- **{item['sender']}** addressed to {item['recipient']} ({item['received_on'] or 'date unrecorded'})")
            lines.append(f"  - Action: {item['return_note']}")
        lines.append("")

    if brief["awaiting_review"]:
        lines.append("## Awaiting Human Review")
        for item in brief["awaiting_review"]:
            missing = ", ".join(item["missing_review_fields"]) or "manual check"
            lines.append(f"- `{item['id']}` — {item['sender']} / {item['recipient']} (needs review: {missing})")
        lines.append("")

    if brief["ledger_followups"]:
        lines.append("## Ledger Follow-Ups")
        for item in brief["ledger_followups"]:
            lines.append(f"- **{item['sender']}** (`{item['id']}`) → `{item['next']}`: {item['instruction']}")
        lines.append("")

    lines.append(f"_{brief['note']}_")
    return "\n".join(lines) + "\n"


def _ics_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", r"\;")
        .replace(",", r"\,")
        .replace("\r\n", r"\n")
        .replace("\n", r"\n")
    )


def render_ics(brief: dict) -> str:
    """Export needs-attention pieces and review-due ledger follow-ups as an RFC 5545 .ics calendar."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    today_iso = brief["generated_on"]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Mail Stop Kit//Local Physical Mail Brief//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    def add_event(uid_seed: str, day_iso: str, summary_text: str, description_text: str):
        start_day = date.fromisoformat(day_iso)
        end_day = start_day + timedelta(days=1)
        uid = hashlib.sha256(uid_seed.encode()).hexdigest()[:24] + "@mail-stop-kit.local"
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{start_day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{end_day.strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_escape(summary_text)}",
            f"DESCRIPTION:{_ics_escape(description_text)}",
            "END:VEVENT",
        ])

    for item in brief["needs_attention"]:
        target_day = item["observed_cue_date"] or item["received_on"] or today_iso
        desc = f"Recipient: {item['recipient']}\nReason: {item['reason']}\nVisible cues: {item['evidence']}\nNote: Inspect the physical envelope before acting."
        add_event(f"attention:{item['id']}:{target_day}", target_day, f"Mail: Review {item['sender']}", desc)

    for item in brief["ledger_followups"]:
        if item["next"] in {"review_due", "confirmation_needed", "reconcile", "review_new_observation"}:
            target_day = item["review_on"] or today_iso
            desc = f"Case ID: {item['id']}\nNext: {item['next']}\n{item['instruction']}"
            add_event(f"followup:{item['id']}:{item['next']}:{target_day}", target_day, f"Mail Follow-up: {item['sender']}", desc)

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _applescript_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def render_reminders_applescript(brief: dict, *, list_name: str = "Physical Mail") -> str:
    """Generate an inspectable macOS Apple Reminders script (never auto-executed by this kit)."""
    safe_list = _applescript_escape(list_name)
    lines = [
        "-- Generated locally by Mail Stop Kit. Review before running with `osascript`.",
        'tell application "Reminders"',
        f'  if not (exists list "{safe_list}") then',
        f'    make new list with properties {{name:"{safe_list}"}}',
        "  end if",
        f'  set targetList to list "{safe_list}"',
    ]
    count = 0
    for item in brief["needs_attention"]:
        count += 1
        title = _applescript_escape(f"Review mail from {item['sender']} ({item['recipient']})")
        body_parts = [item["reason"]]
        if item["evidence"]:
            body_parts.append(f"Visible cues: {item['evidence']}")
        if item["observed_cue_date"]:
            body_parts.append(f"Observed date cue: {item['observed_cue_date']} (verify on physical mail)")
        body = _applescript_escape(" | ".join(body_parts))
        lines.append(f'  make new reminder at end of targetList with properties {{name:"{title}", body:"{body}"}}')

    for item in brief["ledger_followups"]:
        if item["next"] in {"review_due", "confirmation_needed", "reconcile", "review_new_observation"}:
            count += 1
            title = _applescript_escape(f"Mail follow-up ({item['next']}): {item['sender']}")
            body = _applescript_escape(f"Case {item['id']}: {item['instruction']}")
            lines.append(f'  make new reminder at end of targetList with properties {{name:"{title}", body:"{body}"}}')

    if count == 0:
        lines.append("  -- No actionable mail or follow-up items in this brief.")
    lines.append("end tell")
    return "\n".join(lines) + "\n"
