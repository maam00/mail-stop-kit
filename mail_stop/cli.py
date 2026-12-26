"""Local-first US physical mail agent CLI: pull, extract, review, execute, audit, UI, MCP, and optional Lob."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import webbrowser
from importlib.resources import files
from pathlib import Path

from . import __version__
from .workspace import ledger_dir as _resolve_ledger_dir, prepare, handoff, render_handoff
from .ledger import EVENTS, SOURCES, Ledger, validate_event
from .policy import InputError, household_kit, office_draft, plan


def load(path):
    source = Path(path)
    if source.stat().st_size > 2_000_000:
        raise InputError("Input files must be at most 2 MB; select a smaller batch.")
    with source.open(encoding="utf-8") as handle:
        return json.load(handle)


def output(value):
    print(json.dumps(value, indent=2, ensure_ascii=False))


def table(plan_value):
    # Render private input as data, not terminal control sequences or commands.
    for row in plan_value["pieces"]:
        p, d = row["piece"], row["decision"]
        print(f"{p['id']} | {d['recipient_role']} | {d['route']}")
        print(f"  {d['reason']}")
        if row["request"]:
            print(f"  Draft ID: {row['request']['id']}")
        if d["return_note"]:
            print(f"  {d['return_note']}")
    print("\nLocal review only. Nothing contacted, submitted, or paid.")


def _resolve_workspace_inputs(args):
    """Allow passing either explicit --household/--mail or a workspace folder via --data."""
    data_path = Path(args.data).expanduser().absolute() if getattr(args, "data", None) else None
    hh_path = Path(args.household) if getattr(args, "household", None) else (data_path / "household.json" if data_path else None)
    mail_path = Path(args.mail) if getattr(args, "mail", None) else (data_path / "mail.json" if data_path else None)
    if not hh_path or not mail_path:
        raise InputError("Provide --household and --mail, or pass an initialized workspace with --data.")
    return hh_path, mail_path


def _load_plan(household_path, mail_path):
    from .ingest import staged_mail
    path = Path(mail_path).expanduser()
    return plan(load(household_path), staged_mail(path.parent, load(path)))


def _prompt_init():
    print("Mail Stop Kit — local private workspace setup (stored locally with 0700/0600 permissions).\n", file=sys.stderr)
    line1 = input("Street address (include unit/apt if applicable): ").strip()
    line2 = input("City, state and ZIP on ONE line (Example, OR 97000): ").strip()
    if not line1 or not re.fullmatch(r".+?[, ]+\s*[A-Za-z]{2}\s+\d{5}(?:-\d{4})?", line2):
        raise InputError("Use one street line, then a single city, two-letter state and ZIP line like Example, OR 97000. Nothing saved.")
    address = f"{line1}\n{line2}"
    res_raw = input("Current household residents (comma-separated): ").strip()
    residents = [x.strip() for x in res_raw.split(",") if x.strip()]
    former_raw = input("Confirmed former residents (comma-separated, optional): ").strip()
    former = [x.strip() for x in former_raw.split(",") if x.strip()]
    if any(not field.isprintable() for field in [line1, line2, *residents, *former]):
        raise InputError("Check for nonprinting characters. Nothing saved.")
    print("Private preview · stored locally without encryption", file=sys.stderr)
    print(f"{line1} / {line2}", file=sys.stderr)
    print("Current residents:", ", ".join(residents) or "(none)", file=sys.stderr)
    print("Confirmed former residents:", ", ".join(former) or "(none)", file=sys.stderr)
    if input("Type SAVE to confirm these exact details: ").strip() != "SAVE":
        raise InputError("Setup canceled. Nothing saved.")
    return address, residents, former


def parser():
    root = argparse.ArgumentParser(
        description="Review US physical mail, preserve case history and check for repeats. Try demo with fictional mail first."
    )
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)

    lookup = commands.add_parser("lookup", help="Find public sender instructions offline. No workspace needed.")
    lookup.add_argument("sender", nargs="+", help="Printed sender or keyword. Quote names like 'AT&T'.")
    lookup.add_argument("--channel", choices=("form", "email", "phone", "postal"))
    check = commands.add_parser("check", help="Check one envelope interactively. Nothing saved by default.")
    check.add_argument("--sender", help="Public sender label only.")
    check.add_argument("--data", help="Offer to track a reviewed ad in your private workspace.")
    for action, description in (("track", "Inspect drafts and record manual outcomes privately."),
                                ("correct", "Exclude a mistaken ad from follow-ups and keep its history.")):
        cmd = commands.add_parser(action, help=description)
        cmd.add_argument("--data", required=True, help="Private workspace. Shows household information on screen.")
        cmd.add_argument("--case", type=int, help="Current number from status. Check the displayed case before continuing.")

    demo = commands.add_parser("demo", help="Replay 65 days of fictional mail offline. No setup or accounts.")
    demo.add_argument("--stage", choices=("start", "resume", "all"), default="all")
    demo.add_argument("--data", help="Dedicated folder for the synthetic handoff. Required with start or resume.")
    demo.add_argument("--without-late", action="store_true", help="Remove the only late ad to test the result.")
    demo.add_argument("--json", action="store_true")

    for action in ("review", "status"):
        cmd = commands.add_parser(action, help="Review the staged batch." if action == "review" else "Resume saved cases without opening images.")
        cmd.add_argument("--data", required=True, help="Initialized private workspace.")
        cmd.add_argument("--json", action="store_true", help="Emit case IDs and decisions, omitting household text.")
        cmd.add_argument("--on", help="Evaluate follow-ups on YYYY-MM-DD.")
        if action == "review":
            cmd.add_argument("--save", action="store_true", help="Store eligible reviewed drafts and observations locally.")

    init_cmd = commands.add_parser("init", aliases=["setup"], help="Initialize a private local workspace (household.json, staging folder, and ledger).")
    init_cmd.add_argument("--data", required=True, help="Dedicated private workspace directory outside any Git repo.")
    init_cmd.add_argument("--address", help="Full household street address (include unit/apt and ZIP).")
    init_cmd.add_argument("--resident", action="append", default=[], help="Confirmed current resident name (repeatable).")
    init_cmd.add_argument("--former-resident", action="append", default=[], help="Confirmed former resident name (repeatable).")
    init_cmd.add_argument("--force", action="store_true", help="Overwrite an existing household.json in this workspace.")

    pull_cmd = commands.add_parser("pull", help="Pull USPS Informed Delivery digests read-only over IMAPS and ingest locally.")
    pull_cmd.add_argument("--data", required=True, help="Private workspace directory.")
    pull_cmd.add_argument("--host", default="gmail", help="IMAP preset (gmail, icloud, fastmail, outlook, yahoo) or hostname.")
    pull_cmd.add_argument("--port", type=int, help="Optional IMAP port (default: 993).")
    pull_cmd.add_argument("--username", required=True, help="Email address for IMAP login.")
    pull_cmd.add_argument("--password-file", help="Owner-only (chmod 600) app password file; otherwise uses MAIL_STOP_IMAP_PASSWORD.")
    pull_cmd.add_argument("--mailbox", default="INBOX", help="Mailbox folder to inspect read-only (default: INBOX).")
    pull_cmd.add_argument("--days", type=int, default=7, help="Lookback window in days (1-365, default: 7).")
    pull_cmd.add_argument("--max-messages", type=int, default=30, help="Maximum digests to fetch (default: 30).")
    pull_cmd.add_argument("--include-nonmail", action="store_true")

    ingest_cmd = commands.add_parser("ingest", help="Parse local USPS Informed Delivery .eml/.mbox files or scanned envelope photos into a workspace.")
    ingest_cmd.add_argument("source", help="Path to a .eml file, .mbox archive, image/PDF, or directory of files.")
    ingest_cmd.add_argument("--data", required=True, help="Private workspace directory.")
    ingest_cmd.add_argument("--include-nonmail", action="store_true", help="Keep filtered non-mailpiece images marked is_mailpiece=false.")

    extract_cmd = commands.add_parser("extract", help="Extract sender/recipient/cues from staged envelope images using BYOK Vision LLM (Gemini, OpenAI, Anthropic, or local Ollama).")
    extract_cmd.add_argument("--data", required=True, help="Private workspace directory.")
    extract_cmd.add_argument("--provider", choices=("gemini", "openai", "anthropic", "ollama"), required=True,
                             help="Required. Cloud providers receive selected images. Use a trusted local endpoint for Ollama.")
    extract_cmd.add_argument("--model", help="Optional model override for the selected provider.")
    extract_cmd.add_argument("--api-key-file", help="Owner-only (chmod 600) API key file; otherwise reads provider env var.")
    extract_cmd.add_argument("--ollama-url", default="http://127.0.0.1:11434", help="Local Ollama endpoint (default: http://127.0.0.1:11434).")
    extract_cmd.add_argument("--piece-id", action="append", help="Optional specific piece ID(s) to extract.")
    extract_cmd.add_argument("--force", action="store_true", help="Re-extract unreviewed pieces that already ran vision extraction.")

    exec_email_cmd = commands.add_parser("execute-email", help="Preview (default) or send a verified email opt-out directly from your own SMTP account.")
    exec_email_cmd.add_argument("id", help="Draft ID from the local ledger.")
    exec_email_cmd.add_argument("--data", required=True, help="Private workspace or ledger directory.")
    exec_email_cmd.add_argument("--from-email", required=True, help="Your own sender email address.")
    exec_email_cmd.add_argument("--smtp-host", default="gmail", help="SMTP preset (gmail, icloud, fastmail, outlook, yahoo) or hostname.")
    exec_email_cmd.add_argument("--smtp-port", type=int, help="Optional SMTP port.")
    exec_email_cmd.add_argument("--username", help="Optional SMTP username (defaults to --from-email).")
    exec_email_cmd.add_argument("--password-file", help="Owner-only (chmod 600) SMTP app password file; otherwise uses MAIL_STOP_SMTP_PASSWORD.")
    exec_email_cmd.add_argument("--send", action="store_true", help="Actually dispatch the reviewed email via SMTP (omit for dry-run preview).")

    exec_form_cmd = commands.add_parser("execute-form", help="Preview a verified web opt-out form fill plan (default) or launch an interactive visible Playwright browser.")
    exec_form_cmd.add_argument("id", help="Draft ID from the local ledger.")
    exec_form_cmd.add_argument("--data", required=True, help="Private workspace or ledger directory.")
    exec_form_cmd.add_argument("--contact-name", default="", help="Name to pre-fill on the form (only defaults to the recipient for your own mail).")
    exec_form_cmd.add_argument("--contact-email", default="", help="Contact email for providers that require one.")
    exec_form_cmd.add_argument("--contact-phone", default="", help="Optional contact phone for providers that require one.")
    exec_form_cmd.add_argument("--launch", action="store_true", help="Launch visible Chromium via optional Playwright extra (never bypasses CAPTCHAs).")
    exec_form_cmd.add_argument("--record-submitted", action="store_true", help="Ask for SUBMITTED after the browser session. Enter it only after a confirmed submission.")

    audit_cmd = commands.add_parser("audit", aliases=["followup"], help="Check for reviewed physical ads arriving after the original request window.")
    audit_cmd.add_argument("--data", required=True, help="Private workspace or ledger directory.")
    audit_cmd.add_argument("--household", help="Optional explicit household.json path.")
    audit_cmd.add_argument("--mail", help="Optional explicit mail.json path.")
    audit_cmd.add_argument("--window-days", type=int, help="Explicit review window. Default uses sender guidance, then 45 days.")
    audit_cmd.add_argument("--format", choices=("markdown", "json"), default="markdown")
    audit_cmd.add_argument("--on", help="Audit as of YYYY-MM-DD; defaults to today.")

    run_cmd = commands.add_parser("run", help="One-command daily pipeline: optional IMAP pull -> optional Vision extract -> recurrence audit -> Morning Brief (and optional UI).")
    run_cmd.add_argument("--data", required=True, help="Private workspace directory.")
    run_cmd.add_argument("--imap-host", help="Optional IMAP host/preset to pull fresh USPS Informed Delivery digests first.")
    run_cmd.add_argument("--imap-user", help="Email username for --imap-host.")
    run_cmd.add_argument("--imap-password-file", help="Optional chmod-600 IMAP password file.")
    run_cmd.add_argument("--days", type=int, default=7, help="IMAP lookback days (default: 7).")
    run_cmd.add_argument("--vision", choices=("gemini", "openai", "anthropic", "ollama"), help="Optional BYOK Vision provider to read newly staged envelopes.")
    run_cmd.add_argument("--vision-model", help="Optional model override for --vision.")
    run_cmd.add_argument("--vision-key-file", help="Optional chmod-600 API key file for --vision.")
    run_cmd.add_argument("--apply-reminders", action="store_true", help="On macOS, add needs-attention items directly to Apple Reminders.")
    run_cmd.add_argument("--ui", action="store_true", help="Launch the local Approval UI after running the pipeline.")
    run_cmd.add_argument("--port", type=int, default=8765, help="Port when --ui is enabled.")

    brief_cmd = commands.add_parser("brief", help="Generate a daily Physical Mail Brief, calendar (.ics), or Apple Reminders script.")
    brief_cmd.add_argument("--household", help="Path to household.json (optional if --data points to an initialized workspace).")
    brief_cmd.add_argument("--mail", help="Path to mail.json (optional if --data points to an initialized workspace).")
    brief_cmd.add_argument("--data", help="Optional workspace or ledger directory to include pending follow-ups.")
    brief_cmd.add_argument("--format", choices=("markdown", "json", "ics", "applescript"), default="markdown")
    brief_cmd.add_argument("--list-name", default="Physical Mail", help="Apple Reminders list name for --format applescript or --apply-reminders.")
    brief_cmd.add_argument("--apply-reminders", action="store_true", help="On macOS, execute the generated AppleScript to create Reminders.")
    brief_cmd.add_argument("--on", help="Review as of YYYY-MM-DD; defaults to today.")
    brief_cmd.add_argument("--out", help="Write brief output to a private local file (mode 0600) instead of stdout.")

    ui_cmd = commands.add_parser("ui", help="Start the local-only (127.0.0.1) Approval & Review UI.")
    ui_cmd.add_argument("--data", required=True, help="Private workspace directory.")
    ui_cmd.add_argument("--household", help="Optional explicit household.json path.")
    ui_cmd.add_argument("--mail", help="Optional explicit mail.json path.")
    ui_cmd.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default: 127.0.0.1).")
    ui_cmd.add_argument("--port", type=int, default=8765, help="Local port (default: 8765).")
    ui_cmd.add_argument("--open", action="store_true", help="Open the local UI in your default web browser.")

    commands.add_parser("mcp", help="Run the zero-dependency local stdio MCP server for AI coding/desktop agents.")

    for name, help_text in (("plan", "Review a selected batch without writing anything."),
                            ("prepare", "Save eligible drafts and observations to a private ledger."),
                            ("office-draft", "Prepare a letter for a verified local delivery office.")):
        p = commands.add_parser(name, help=help_text)
        p.add_argument("--household", required=name == "office-draft", help="JSON file with user-confirmed household names and address.")
        p.add_argument("--mail", required=name == "office-draft", help="JSON array of selected observations; see docs/input.md.")
        if name == "plan":
            p.add_argument("--data", help="Use household.json and mail.json from this workspace.")
            p.add_argument("--json", action="store_true", help="Print the full plan, including private draft text, as JSON.")
        else:
            p.add_argument("--data", required=True, help="Dedicated private ledger directory, preferably outside the checkout.")
        if name == "office-draft":
            p.add_argument("--piece-id", action="append", required=True)
            p.add_argument("--office-address", required=True, help="Local delivery office address you independently verified.")
    for name, help_text in (("list", "List drafts and their recorded outcomes."), ("show", "Show a draft and its event history."),
                            ("export", "Print a plain-text draft for review, email or printing."),
                            ("record", "Record evidence of an action performed outside this kit.")):
        p = commands.add_parser(name, help=help_text)
        p.add_argument("--data", required=True)
        if name != "list":
            p.add_argument("id", help="Draft ID returned by plan or prepare.")
        if name == "record":
            p.add_argument("--event", required=True, choices=sorted(EVENTS))
            p.add_argument("--source", required=True, choices=sorted(SOURCES))
            p.add_argument("--evidence", required=True, help="Short factual note; do not paste credentials.")
            p.add_argument("--reference", help="Optional non-secret provider/message reference. Never fetched.")
            p.add_argument("--observed-on", help="Actual submission or observation date, YYYY-MM-DD.")
            p.add_argument("--receipt-route", help="Exact directory ID used for a reported submission. Timing only.")
            p.add_argument("--review-on", help="Your optional local review date for a reported submission, YYYY-MM-DD.")
    kit = commands.add_parser("household-kit", help="Prepare two paper mailbox notes to print or mail to a current resident.")
    kit.add_argument("--household", required=True)
    kit.add_argument("--recipient", required=True, help="A confirmed current resident who will receive the paper kit.")
    kit.add_argument("--data", required=True)
    kit.add_argument("--updated-on", help="Date printed on the notes, YYYY-MM-DD; defaults to today.")
    routes = commands.add_parser("routes", help="Show or search researched public route suggestions, never automatically applied.")
    routes.add_argument("--id", help="Return one exact directory entry as an editable attachment template.")
    routes.add_argument("--search", help="Filter directory entries by sender, scope, or keyword.")
    routes.add_argument("--channel", choices=("form", "email", "phone", "postal"), help="Filter directory entries by contact channel.")
    route = commands.add_parser("attach-route", help="Record a researched or verified route for one exact sender/case.")
    route.add_argument("id")
    route.add_argument("--route", required=True, help="Local JSON route file; see docs/routes.md.")
    route.add_argument("--data", required=True)
    agenda = commands.add_parser("next", aliases=["agenda"], help="Show local next steps; no jobs, external contact or automatic retries.")
    agenda.add_argument("--data", required=True)
    agenda.add_argument("--id", help="Optional exact case ID; omit to show every case.")
    agenda.add_argument("--on", help="Review as of YYYY-MM-DD; defaults to today.")
    commands.add_parser("playbooks", help="Print dated official-source procedures; this does not verify a live form.")
    for name, help_text in (("lob-prepare", "Prepare a local PDF and address/service/price manifest; default test mode."),
                            ("lob-preview", "Export the exact stored content PDF for review."),
                            ("lob-approve", "Record approval for one immutable preview digest."),
                            ("lob-send", "Submit one approved letter to Lob; live mode may incur account charges."),
                            ("lob-status", "Inspect local mailing evidence without a provider request."),
                            ("lob-reconcile", "Read Lob evidence for an already claimed attempt; never resend.")):
        p = commands.add_parser(name, help=help_text)
        p.add_argument("id", help="Draft ID for lob-prepare; mailing ID for other lob commands.")
        p.add_argument("--data", required=True)
        if name == "lob-prepare":
            p.add_argument("--addresses", required=True)
            p.add_argument("--mode", choices=("test", "live"), default="test")
            p.add_argument("--service", choices=("none", "certified", "certified_return_receipt"), default="none")
            p.add_argument("--price", help="Live account-specific price basis JSON; not an enforced cap.")
            p.add_argument("--replace-unsubmitted", action="store_true")
        elif name == "lob-approve":
            p.add_argument("--digest", required=True)
            p.add_argument("--reviewed-pdf-addresses-service", action="store_true")
            p.add_argument("--accept-variable-price", action="store_true")
        elif name in {"lob-send", "lob-reconcile"}:
            p.add_argument("--key-file", required=True, help="Explicit owner-only key file, never an inline key.")
            if name == "lob-send":
                p.add_argument("--allow-live", action="store_true")
    return root


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    args = parser().parse_args(argv)
    try:
        if args.command == "lookup":
            from .lookup import render_lookup
            print(render_lookup(" ".join(args.sender), channel=args.channel))
        elif args.command == "check":
            from .guided import check
            check(data=args.data, sender=args.sender)
        elif args.command in {"track", "correct"}:
            from .tracking import track
            track(args.data, number=args.case, correction=args.command == "correct")
        elif args.command == "demo":
            from .demo import run_demo, render_demo
            try:
                result = run_demo(data=Path(args.data).expanduser() if args.data else None,
                                  stage=args.stage, without_late=args.without_late)
            except ValueError as exc:
                raise InputError(str(exc)) from exc
            if args.json:
                output(result)
            else:
                resume = None
                if args.stage == "start" and args.data.isprintable():
                    import shlex
                    path = shlex.quote(args.data) if os.name != "nt" else "'" + args.data.replace("'", "''") + "'"
                    resume = f"python3 -m mail_stop demo --stage resume --data {path}"
                print(render_demo(result, resume_command=resume))
        elif args.command in ("review", "status"):
            from .routes import day
            batch = _load_plan(*_resolve_workspace_inputs(args)) if args.command == "review" else None
            report = handoff(args.data, plan_value=batch, save=getattr(args, "save", False),
                             today=day(args.on) if args.on else None)
            if args.json:
                output(report)
            else:
                print(render_handoff(report))
        elif args.command in ("init", "setup"):
            from .ingest import init_workspace
            if args.address:
                address, residents, former = args.address, args.resident, args.former_resident
            else:
                address, residents, former = _prompt_init()
            result = init_workspace(args.data, address=address, residents=residents, former_residents=former, force=args.force)
            if args.command == "setup":
                result = {"initialized": True, "external_actions": 0,
                          "next": "Check a paper ad with python3 -m mail_stop check --data DIR or use ingest for a selected photo."}
            output(result)
        elif args.command == "pull":
            from .imap_pull import pull_informed_delivery
            output(pull_informed_delivery(
                args.data,
                host=args.host,
                port=args.port,
                username=args.username,
                password_file=args.password_file,
                mailbox_name=args.mailbox,
                days=args.days,
                max_messages=args.max_messages,
                include_nonmail=args.include_nonmail,
            ))
        elif args.command == "ingest":
            from .ingest import ingest_path
            output(ingest_path(args.source, args.data, include_nonmail=args.include_nonmail))
        elif args.command == "extract":
            from .extract import extract_workspace
            output(extract_workspace(
                args.data,
                provider=args.provider,
                model=args.model,
                api_key_file=args.api_key_file,
                ollama_url=args.ollama_url,
                piece_ids=args.piece_id,
                force=args.force,
            ))
        elif args.command == "execute-email":
            from .execute import execute_email
            ledger = Ledger(_resolve_ledger_dir(args.data))
            output(execute_email(
                ledger,
                args.id,
                from_email=args.from_email,
                smtp_host=args.smtp_host,
                smtp_port=args.smtp_port,
                username=args.username,
                password_file=args.password_file,
                send=args.send,
            ))
        elif args.command == "execute-form":
            from .execute import execute_form
            ws_dir = Path(args.data).expanduser().absolute()
            ledger = Ledger(_resolve_ledger_dir(ws_dir))
            output(execute_form(
                ledger,
                args.id,
                contact_name=args.contact_name,
                contact_email=args.contact_email,
                contact_phone=args.contact_phone,
                launch=args.launch,
                record_submitted=args.record_submitted,
                receipts_dir=ws_dir / "receipts",
            ))
        elif args.command in ("audit", "followup"):
            from .audit import audit_recurrence, render_audit_markdown
            from .routes import day
            ldir = _resolve_ledger_dir(args.data)
            ledger_entries = Ledger(ldir, read_only=True).list() if (ldir / "mail-stop.sqlite3").exists() else []
            plan_value = None
            data_path = Path(args.data).expanduser().absolute()
            hh_path = Path(args.household) if args.household else (data_path / "household.json")
            mail_path = Path(args.mail) if args.mail else (data_path / "mail.json")
            if hh_path.exists() and mail_path.exists():
                plan_value = _load_plan(hh_path, mail_path)
            report = audit_recurrence(
                ledger_entries,
                plan_value=plan_value,
                today=day(args.on) if args.on else None,
                window_days=args.window_days,
            )
            if args.format == "json":
                output(report)
            else:
                sys.stdout.write(render_audit_markdown(report))
        elif args.command == "run":
            from .audit import audit_recurrence
            from .brief import build_brief, render_markdown
            from .execute import apply_reminders
            summary = {"workspace": str(Path(args.data).expanduser().absolute())}
            if args.imap_host:
                if not args.imap_user:
                    raise InputError("--imap-user is required when --imap-host is specified.")
                from .imap_pull import pull_informed_delivery
                summary["pull"] = pull_informed_delivery(
                    args.data,
                    host=args.imap_host,
                    username=args.imap_user,
                    password_file=args.imap_password_file,
                    days=args.days,
                )
            if args.vision:
                from .extract import extract_workspace
                summary["extract"] = extract_workspace(
                    args.data,
                    provider=args.vision,
                    model=args.vision_model,
                    api_key_file=args.vision_key_file,
                )
            ws = Path(args.data).expanduser().absolute()
            hh_path, mail_path = ws / "household.json", ws / "mail.json"
            if not hh_path.exists():
                raise InputError("Workspace missing household.json. Run `mail-stop init --data <folder>` first.")
            plan_value = _load_plan(hh_path, mail_path) if mail_path.exists() else plan(load(hh_path), [])
            ldir = _resolve_ledger_dir(ws)
            ledger_entries = Ledger(ldir, read_only=True).list() if (ldir / "mail-stop.sqlite3").exists() else []
            brief = build_brief(plan_value, ledger_entries=ledger_entries)
            audit_report = audit_recurrence(ledger_entries, plan_value=plan_value)
            summary["brief_counts"] = brief["counts"]
            summary["audit_counts"] = audit_report["counts"]
            if args.apply_reminders:
                summary["reminders"] = apply_reminders(brief, apply=True)
            sys.stdout.write(render_markdown(brief) + "\n")
            if audit_report["counts"]["repeat_offenders"] > 0:
                from .audit import render_audit_markdown
                sys.stdout.write(render_audit_markdown(audit_report) + "\n")
            if args.ui:
                from .ui import create_server
                server, _ = create_server(data_dir=ws, host="127.0.0.1", port=args.port)
                bound_host, bound_port = server.server_address[:2]
                url = f"http://{bound_host}:{bound_port}/"
                print(f"Mail Stop Kit Approval UI running at {url} (Ctrl+C to stop)", flush=True)
                webbrowser.open(url)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    server.server_close()
        elif args.command == "brief":
            from .brief import build_brief, render_ics, render_markdown, render_reminders_applescript
            from .execute import apply_reminders
            from .routes import day
            hh_path, mail_path = _resolve_workspace_inputs(args)
            plan_value = _load_plan(hh_path, mail_path)
            ledger_entries = None
            if args.data:
                ldir = _resolve_ledger_dir(args.data)
                if (ldir / "mail-stop.sqlite3").exists():
                    ledger_entries = Ledger(ldir, read_only=True).list()
            brief = build_brief(plan_value, ledger_entries=ledger_entries, today=day(args.on) if args.on else None)
            if args.apply_reminders:
                output(apply_reminders(brief, list_name=args.list_name, apply=True))
                return 0
            if args.format == "json":
                rendered = json.dumps(brief, indent=2, ensure_ascii=False) + "\n"
            elif args.format == "ics":
                rendered = render_ics(brief)
            elif args.format == "applescript":
                rendered = render_reminders_applescript(brief, list_name=args.list_name)
            else:
                rendered = render_markdown(brief)
            if args.out:
                out_path = Path(args.out).expanduser().absolute()
                out_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(rendered)
                output({"written_to": str(out_path), "format": args.format, "counts": brief["counts"]})
            else:
                sys.stdout.write(rendered)
        elif args.command == "ui":
            from .ui import create_server
            server, _ = create_server(
                data_dir=args.data,
                household_path=args.household,
                mail_path=args.mail,
                host=args.host,
                port=args.port,
            )
            bound_host, bound_port = server.server_address[:2]
            url = f"http://{bound_host}:{bound_port}/"
            print(f"Mail Stop Kit local review UI running at {url} (loopback only; press Ctrl+C to stop)", flush=True)
            if args.open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
        elif args.command == "mcp":
            from .mcp_server import serve_stdio
            return serve_stdio()
        elif args.command in {"plan", "prepare", "office-draft"}:
            result = _load_plan(*_resolve_workspace_inputs(args))
            if args.command == "plan":
                output(result) if args.json else table(result)
            elif args.command == "prepare":
                output(prepare(Ledger(_resolve_ledger_dir(args.data)), result))
            else:
                request, observations = office_draft(result, args.piece_id, args.office_address)
                ident = Ledger(_resolve_ledger_dir(args.data)).add(request, observations)
                output({"draft_id": ident, "status": "draft", "submitted": False})
        elif args.command == "household-kit":
            request = household_kit(load(args.household), args.recipient, args.updated_on)
            ident = Ledger(_resolve_ledger_dir(args.data)).add(request, [])
            output({"draft_id": ident, "kind": "household_kit", "status": "draft", "submitted": False})
        elif args.command == "routes":
            from .routes import directory, search as search_routes, template
            if args.id:
                output(template(args.id))
            elif args.search is not None or args.channel is not None:
                output(search_routes(args.search or "", channel=args.channel))
            else:
                output(directory())
        elif args.command == "playbooks":
            output(json.loads(files("mail_stop").joinpath("playbooks.json").read_text(encoding="utf-8")))
        else:
            ledger = Ledger(_resolve_ledger_dir(args.data))
            if args.command == "attach-route":
                from .routes import attach, next_step
                changed = attach(ledger, args.id, load(args.route))
                output({"route_added": changed, "next_step": next_step(ledger.get(args.id))})
            elif args.command in {"next", "agenda"}:
                from .routes import day, next_step
                entries = [ledger.get(args.id)] if args.id else ledger.list()
                output([next_step(e, day(args.on) if args.on else None) for e in entries])
            elif args.command.startswith("lob-"):
                from . import lob
                if args.command == "lob-prepare":
                    result = lob.prepare(ledger, args.id, load(args.addresses), mode=args.mode, service=args.service,
                                         price=load(args.price) if args.price else None, replace=args.replace_unsubmitted)
                    result = lob.preview(ledger, result["id"])
                elif args.command == "lob-preview":
                    result = lob.preview(ledger, args.id)
                elif args.command == "lob-approve":
                    result = lob.approve(ledger, args.id, args.digest, reviewed=args.reviewed_pdf_addresses_service,
                                         accept_variable_price=args.accept_variable_price)
                elif args.command == "lob-send":
                    result = lob.send(ledger, args.id, args.key_file, allow_live=args.allow_live)
                elif args.command == "lob-reconcile":
                    result = lob.reconcile(ledger, args.id, args.key_file)
                else:
                    result = lob.status(ledger, args.id)
                output(result)
            elif args.command == "list":
                output([{"id": entry["request"]["id"], "kind": entry["request"]["kind"],
                         "sender": entry["request"]["sender"], "summary": entry["summary"], "lob_mailings": entry["lob_mailings"]} for entry in ledger.list()])
            elif args.command == "show":
                output(ledger.get(args.id))
            elif args.command == "export":
                from .workspace import ensure_active
                entry = ledger.get(args.id)
                ensure_active(entry)
                request = entry["request"]
                print("DRAFT — review the recipient, wording, and official contact route before sending.\n")
                if request["destination"]:
                    print(f"To: {request['destination']['name']}\n{request['destination']['address']}\n")
                else:
                    print(f"Intended organization: {request['sender']}\nContact route: not verified by this kit.\n")
                print(f"Subject: {request['subject']}\n\n{request['body']}")
            elif args.command == "record":
                event = validate_event(args.event, args.source, args.evidence, args.observed_on, args.reference)
                added = ledger.record(args.id, event, receipt_route_id=args.receipt_route, review_on=args.review_on)
                output({"event_added": added, "summary": ledger.get(args.id)["summary"]})
        return 0
    except (EOFError, KeyboardInterrupt):
        print("Interrupted. Check the local history before trying again.", file=sys.stderr)
        return 2
    except (InputError, json.JSONDecodeError, OSError, sqlite3.Error) as exc:
        # Do not echo bad JSON, source observations, or SQL with household data.
        message = str(exc) if isinstance(exc, InputError) else "Unable to read input or private ledger. Check paths, JSON syntax, and permissions."
        print(f"mail-stop: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
