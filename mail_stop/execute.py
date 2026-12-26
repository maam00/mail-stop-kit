"""Real opt-out execution engine: direct SMTP email, interactive Playwright form filler, and Apple Reminders.

Zero runtime dependencies for SMTP and Reminders (stdlib smtplib, email, subprocess).
Playwright is an optional extra (`pip install ".[browser]"`).

Safety invariants:
- Never sends without a current verified route matching the draft's exact sender/channel.
- Records a durable uncertain claim before dispatch. A crash requires manual reconciliation.
- Never bypasses CAPTCHAs or anti-bot checks: pauses in a visible browser for human completion.
- Supports dry-run preview by default for every channel.
"""
from __future__ import annotations

import os
import re
import smtplib
import ssl
import subprocess
import sys
from datetime import date
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from .brief import render_reminders_applescript
from .imap_pull import read_secret_file
from .ledger import Ledger, validate_event
from .policy import InputError, require_dispatch_evidence
from .workspace import ensure_active
from .routes import latest as latest_route, ready as route_ready

SMTP_PRESETS = {
    "gmail": ("smtp.gmail.com", 465, True),
    "icloud": ("smtp.mail.me.com", 587, False),
    "fastmail": ("smtp.fastmail.com", 465, True),
    "outlook": ("smtp.office365.com", 587, False),
    "yahoo": ("smtp.mail.yahoo.com", 465, True),
}

LOCKED_STATES = {
    "submission_recorded",
    "submission_uncertain",
    "test_submission_uncertain",
    "provider_acknowledged",
    "provider_reported_change",
    "closed_by_user",
}

US_CITY_STATE_ZIP_RE = re.compile(r"^(?P<city>.+?)[,\s]+(?P<state>[A-Za-z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)$")
UNIT_RE = re.compile(r"\b(?:apt|apartment|unit|suite|ste|#)\s*([A-Za-z0-9-]+)\s*$", re.I)


def resolve_smtp_host(host_or_preset: str, port: int | None = None, use_ssl: bool | None = None) -> tuple[str, int, bool]:
    key = (host_or_preset or "").strip().casefold()
    if not key:
        raise InputError("Specify an SMTP host or preset (gmail, icloud, fastmail, outlook, yahoo).")
    if key in SMTP_PRESETS:
        h, p, s = SMTP_PRESETS[key]
        return h, port or p, (s if use_ssl is None else use_ssl)
    resolved_port = port or 587
    resolved_ssl = (resolved_port == 465) if use_ssl is None else use_ssl
    return host_or_preset.strip(), resolved_port, resolved_ssl


def parse_address_parts(full_address: str) -> dict:
    """Split a US mailing address into structured fields for form pre-filling."""
    lines = [ln.strip() for ln in (full_address or "").splitlines() if ln.strip()]
    street_raw = lines[0] if lines else ""
    unit = ""
    if len(lines) >= 3:
        unit = lines[1]
        csz_line = lines[-1]
    elif len(lines) == 2:
        csz_line = lines[1]
    else:
        csz_line = ""

    unit_match = UNIT_RE.search(street_raw)
    if unit_match and not unit:
        unit = unit_match.group(0).strip()
        street_line1 = street_raw[:unit_match.start()].strip().rstrip(",")
    else:
        street_line1 = street_raw

    city, state, zip_code = "", "", ""
    m = US_CITY_STATE_ZIP_RE.match(csz_line)
    if m:
        city = m.group("city").strip().rstrip(",")
        state = m.group("state").upper()
        zip_code = m.group("zip")
    return {
        "address_line1": street_line1,
        "address_line2": unit,
        "city": city,
        "state": state,
        "zip": zip_code,
        "full_address": full_address,
    }


def _require_executable_route(ledger: Ledger, draft_id: str, expected_channel: str, *, today: date | None = None) -> tuple[dict, dict]:
    entry = ledger.get(draft_id)
    ensure_active(entry)
    state = entry["summary"]["state"]
    if state in LOCKED_STATES:
        raise InputError(f"Case is already in state '{state}'. Reconcile or inspect it instead of resending.")
    with ledger.db() as db:
        route = latest_route(db, draft_id)
    if not route_ready(route, today):
        raise InputError("Attach a currently verified route (scope_confirmed + authority_confirmed within 30 days) before executing.")
    if not route["steps_confirmed"]:
        raise InputError("Confirm the route's required steps (steps_confirmed=true) before executing.")
    if route["channel"] != expected_channel:
        raise InputError(f"Attached route channel is '{route['channel']}', not '{expected_channel}'.")
    return entry, route


def execute_email(
    ledger: Ledger,
    draft_id: str,
    *,
    from_email: str,
    smtp_host: str = "gmail",
    smtp_port: int | None = None,
    use_ssl: bool | None = None,
    username: str | None = None,
    password: str | None = None,
    password_file=None,
    password_env: str = "MAIL_STOP_SMTP_PASSWORD",
    send: bool = False,
    today: date | None = None,
    smtp_factory=None,
) -> dict:
    """Preview (default) or send an opt-out email directly from the user's own SMTP account."""
    if not from_email or "@" not in from_email:
        raise InputError("Provide a valid --from-email address.")
    entry, route = _require_executable_route(ledger, draft_id, "email", today=today)
    req = entry["request"]
    to_email = route["destination"]
    msg_id = make_msgid(domain=from_email.split("@", 1)[1])

    msg = EmailMessage()
    msg["From"] = from_email
    msg["To"] = to_email
    msg["Subject"] = req["subject"]
    msg["Message-ID"] = msg_id
    msg.set_content(req["body"])

    preview = {
        "draft_id": draft_id,
        "channel": "email",
        "from": from_email,
        "to": to_email,
        "subject": req["subject"],
        "body": req["body"],
        "message_id": msg_id,
        "route_source_url": route["source_url"],
    }
    if not send:
        return {
            **preview,
            "mode": "dry_run",
            "submitted": False,
            "note": "Dry run only. Pass --send after reviewing recipient, subject, and body to dispatch via your SMTP account.",
        }

    require_dispatch_evidence(entry, today=today)
    host, port, ssl_mode = resolve_smtp_host(smtp_host, smtp_port, use_ssl)
    login_user = (username or from_email).strip()
    secret = password
    if not secret and password_file:
        secret = read_secret_file(password_file)
    if not secret and password_env:
        secret = os.environ.get(password_env, "").strip()
    if not secret:
        raise InputError(f"SMTP password required via --password-file or {password_env} env var.")

    def _default_factory(h, p, is_ssl):
        ctx = ssl.create_default_context()
        if is_ssl:
            return smtplib.SMTP_SSL(h, p, timeout=30, context=ctx)
        client = smtplib.SMTP(h, p, timeout=30)
        client.starttls(context=ctx)
        return client

    factory = smtp_factory or _default_factory
    dispatched = False
    try:
        client = factory(host, port, ssl_mode)
        try:
            client.login(login_user, secret)
            ledger.claim_attempt(
                draft_id, "SMTP dispatch started. Check the existing message before any retry.",
                reference=msg_id, expected_route=route,
            )
            dispatched = True
            client.send_message(msg)
        finally:
            try:
                client.quit()
            except Exception:
                pass
    except InputError:
        raise
    except Exception:
        if dispatched:
            raise InputError("SMTP send outcome is uncertain and recorded in the ledger. Check your Sent folder; do not auto-retry.") from None
        raise InputError("SMTP login/connection failed before sending. Check host, port, and app password.") from None

    ledger.record(draft_id, validate_event(
        "submitted",
        "user_report",
        f"Sent reviewed opt-out email directly to {to_email} via {host}.",
        reference=msg_id,
    ))
    return {
        **preview,
        "mode": "live",
        "submitted": True,
        "summary": ledger.get(draft_id)["summary"],
        "note": "Email dispatched from your own account and recorded as submitted. Acceptance does not prove suppression.",
    }


def build_form_fill_plan(entry: dict, route: dict, *, contact_name: str = "", contact_email: str = "", contact_phone: str = "") -> dict:
    """Build a structured pre-fill plan for an official opt-out web form."""
    req = entry["request"]
    addr = parse_address_parts(req["address"])
    # A former addressee is never the person authorizing this request.
    full_name = contact_name.strip()
    if not full_name and req["kind"] == "household":
        full_name = req["recipient"].strip()
    parts = full_name.split()
    first_name = parts[0] if parts else ""
    last_name = " ".join(parts[1:]) if len(parts) > 1 else ""
    return {
        "draft_id": req["id"],
        "sender": req["sender"],
        "url": route["destination"],
        "source_url": route["source_url"],
        "required_steps": route["required_steps"],
        "fields": {
            "full_name": full_name,
            "first_name": first_name,
            "last_name": last_name,
            "address_line1": addr["address_line1"],
            "address_line2": addr["address_line2"],
            "city": addr["city"],
            "state": addr["state"],
            "zip": addr["zip"],
            "email": contact_email.strip(),
            "phone": contact_phone.strip(),
            "message": req["body"],
        },
    }


def _detect_captcha_in_page(page) -> bool:
    selectors = (
        'iframe[src*="recaptcha"]',
        'iframe[src*="hcaptcha"]',
        'iframe[src*="turnstile"]',
        '[class*="g-recaptcha"]',
        '[class*="h-captcha"]',
        '[class*="cf-turnstile"]',
        'input[name*="captcha" i]',
    )
    for sel in selectors:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            continue
    return False


def _autofill_visible_inputs(page, fields: dict) -> list[str]:
    """Conservatively pre-fill standard visible text inputs by label/name/id/placeholder."""
    field_patterns = [
        ("first_name", ("first name", "firstname", "fname", "first_name")),
        ("last_name", ("last name", "lastname", "lname", "last_name")),
        ("full_name", ("full name", "your name", "name")),
        ("email", ("email", "e-mail")),
        ("phone", ("phone", "telephone", "mobile")),
        ("address_line1", ("street address", "address line 1", "address1", "street", "address")),
        ("address_line2", ("apt", "apartment", "unit", "suite", "address line 2", "address2")),
        ("city", ("city", "town")),
        ("zip", ("zip", "postal code", "postcode")),
        ("message", ("comments", "message", "request details", "description")),
    ]
    filled = []
    inputs = page.locator("input:visible, textarea:visible")
    count = min(inputs.count(), 60)
    for idx in range(count):
        loc = inputs.nth(idx)
        try:
            itype = (loc.get_attribute("type") or "text").casefold()
            if itype in {"hidden", "submit", "button", "checkbox", "radio", "file", "password"}:
                continue
            attrs = " ".join(filter(None, [
                loc.get_attribute("name"),
                loc.get_attribute("id"),
                loc.get_attribute("placeholder"),
                loc.get_attribute("aria-label"),
                loc.get_attribute("autocomplete"),
            ])).casefold()
            for field_key, needles in field_patterns:
                val = fields.get(field_key, "")
                if not val or field_key in filled:
                    continue
                if any(needle in attrs for needle in needles):
                    loc.fill(val)
                    filled.append(field_key)
                    break
        except Exception:
            continue
    return filled


def execute_form(
    ledger: Ledger,
    draft_id: str,
    *,
    contact_name: str = "",
    contact_email: str = "",
    contact_phone: str = "",
    launch: bool = False,
    record_submitted: bool = False,
    receipts_dir=None,
    today: date | None = None,
) -> dict:
    """Preview a form fill plan (default) or launch an interactive visible browser helper.

    Never attempts to solve CAPTCHAs or click final Submit silently: always lets
    the human review pre-filled fields and complete submission in the visible window.
    """
    entry, route = _require_executable_route(ledger, draft_id, "form", today=today)
    fill_plan = build_form_fill_plan(
        entry, route, contact_name=contact_name, contact_email=contact_email, contact_phone=contact_phone
    )
    if not launch:
        return {
            **fill_plan,
            "mode": "dry_run",
            "launched": False,
            "submitted": False,
            "note": "Dry run only. Pass --launch to open the official form in a visible Playwright browser with fields pre-filled for your review.",
        }

    require_dispatch_evidence(entry, today=today)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise InputError('Interactive form automation needs the optional browser extra: pip install ".[browser]" && playwright install chromium') from None

    screenshot_path = None
    captcha_detected = False
    filled_fields = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(route["destination"], wait_until="domcontentloaded", timeout=30_000)
        ledger.claim_attempt(draft_id, "Interactive form opened for review. Verify the outcome before retrying.",
                             expected_route=route)
        filled_fields = _autofill_visible_inputs(page, fill_plan["fields"])
        captcha_detected = _detect_captcha_in_page(page)
        print(
            f"\nOpened official form: {route['destination']}\n"
            f"Pre-filled fields: {', '.join(filled_fields) or '(none matched automatically)'}\n"
            f"CAPTCHA detected: {'YES — complete it directly in the browser' if captcha_detected else 'none detected'}\n"
            "Review every field in the browser window, complete any verification, and submit if ready.\n"
            + ("Type SUBMITTED only after you have submitted the form. Otherwise press ENTER. "
             if record_submitted else "Press ENTER when finished. Record any submission separately. "),
            file=sys.stderr,
            flush=True,
        )
        try:
            confirmed = input().strip() == "SUBMITTED"
        except EOFError:
            confirmed = False
        record_submitted = bool(record_submitted and confirmed)
        if receipts_dir:
            rdir = Path(receipts_dir).expanduser().absolute()
            rdir.mkdir(mode=0o700, parents=True, exist_ok=True)
            shot = rdir / f"receipt-{draft_id}.png"
            page.screenshot(path=str(shot), full_page=False)
            os.chmod(shot, 0o600)
            screenshot_path = str(shot)
        browser.close()

    if record_submitted:
        ledger.record(draft_id, validate_event(
            "submitted",
            "user_report",
            f"Completed reviewed official form at {route['destination']} via interactive browser helper.",
            reference=Path(screenshot_path).name if screenshot_path else None,
        ))
    return {
        **fill_plan,
        "mode": "interactive_browser",
        "launched": True,
        "filled_fields": filled_fields,
        "captcha_detected": captcha_detected,
        "receipt_screenshot": screenshot_path,
        "submitted": bool(record_submitted),
        "summary": ledger.get(draft_id)["summary"],
    }


def apply_reminders(brief: dict, *, list_name: str = "Physical Mail", apply: bool = False, runner=None) -> dict:
    """Preview (default) or run the generated Apple Reminders AppleScript on macOS."""
    script = render_reminders_applescript(brief, list_name=list_name)
    actionable = len(brief["needs_attention"]) + sum(
        1 for f in brief["ledger_followups"]
        if f["next"] in {"review_due", "confirmation_needed", "reconcile", "review_new_observation"}
    )
    if not apply:
        return {
            "mode": "dry_run",
            "applied": False,
            "list_name": list_name,
            "items_count": actionable,
            "script": script,
        }
    if runner is None and sys.platform != "darwin":
        raise InputError("Applying Apple Reminders directly is supported on macOS only; use --format ics on other platforms.")
    if actionable == 0:
        return {"mode": "live", "applied": False, "list_name": list_name, "items_count": 0, "note": "No actionable items to add."}

    exec_fn = runner or (lambda s: subprocess.run(["osascript", "-"], input=s, text=True, capture_output=True, check=True, timeout=30))
    try:
        exec_fn(script)
    except Exception:
        raise InputError("osascript failed to add Apple Reminders. Check macOS Automation permission for Reminders.") from None
    return {
        "mode": "live",
        "applied": True,
        "list_name": list_name,
        "items_count": actionable,
        "note": f"Added {actionable} item(s) to Apple Reminders list '{list_name}'.",
    }
