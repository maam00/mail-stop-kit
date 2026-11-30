"""Read-only IMAP puller scoped strictly to USPS Informed Delivery Daily Digests.

Zero runtime dependencies (stdlib imaplib + ssl). Never marks messages read,
never modifies/deletes mailbox state (opens folders readonly=True), and saves
raw .eml digests locally before passing them through `ingest_path`.
"""
from __future__ import annotations

import hashlib
import imaplib
import os
import ssl
import stat
from datetime import date, timedelta
from pathlib import Path

from .ingest import ingest_path
from .policy import InputError

DEFAULT_USPS_SENDERS = (
    "USPSInformeddelivery@email.informeddelivery.usps.com",
    "USPSInformedDelivery@usps.gov",
    "informeddelivery.usps.com",
)
IMAP_PRESETS = {
    "gmail": ("imap.gmail.com", 993),
    "icloud": ("imap.mail.me.com", 993),
    "fastmail": ("imap.fastmail.com", 993),
    "outlook": ("outlook.office365.com", 993),
    "yahoo": ("imap.mail.yahoo.com", 993),
}


def read_secret_file(path) -> str:
    """Read an owner-only secret file (mode 0600 on POSIX) without logging its contents."""
    target = Path(path).expanduser()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (
                os.name == "posix" and (info.st_mode & 0o077 or info.st_uid != os.getuid())
            ):
                raise InputError("Credential file must be an owner-only regular file (chmod 600).")
            raw = handle.read(4096)
    except OSError:
        raise InputError("Unable to open credential file.") from None
    secret = raw.decode("utf-8", errors="strict").strip()
    if not secret:
        raise InputError("Credential file is empty.")
    return secret


def resolve_imap_host(host_or_preset: str, port: int | None = None) -> tuple[str, int]:
    key = (host_or_preset or "").strip().casefold()
    if not key:
        raise InputError("Specify an IMAP host or preset (gmail, icloud, fastmail, outlook, yahoo).")
    if key in IMAP_PRESETS:
        preset_host, preset_port = IMAP_PRESETS[key]
        return preset_host, port or preset_port
    return host_or_preset.strip(), port or 993


def _imap_since_token(days: int, today: date | None = None) -> str:
    if not isinstance(days, int) or not 1 <= days <= 365:
        raise InputError("Days lookback must be an integer between 1 and 365.")
    cutoff = (today or date.today()) - timedelta(days=days)
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return f"{cutoff.day:02d}-{months[cutoff.month - 1]}-{cutoff.year}"


def pull_informed_delivery(
    data_dir,
    *,
    host: str,
    username: str,
    password: str | None = None,
    password_file=None,
    password_env: str = "MAIL_STOP_IMAP_PASSWORD",
    port: int | None = None,
    mailbox_name: str = "INBOX",
    days: int = 7,
    max_messages: int = 30,
    include_nonmail: bool = False,
    today: date | None = None,
    imap_factory=None,
) -> dict:
    """Connect read-only over IMAPS, fetch USPS Informed Delivery digests, and ingest locally."""
    if not username or not isinstance(username, str) or "@" not in username:
        raise InputError("Provide a valid email username for IMAP login.")
    if not isinstance(max_messages, int) or not 1 <= max_messages <= 200:
        raise InputError("max_messages must be between 1 and 200.")

    resolved_host, resolved_port = resolve_imap_host(host, port)
    secret = password
    if not secret and password_file:
        secret = read_secret_file(password_file)
    if not secret and password_env:
        secret = os.environ.get(password_env, "").strip()
    if not secret:
        raise InputError(f"IMAP password required via --password-file or {password_env} env var.")

    folder = Path(data_dir).expanduser().absolute()
    if folder.is_symlink():
        raise InputError("Use a dedicated directory, not a symlink, for private data.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    raw_dir = folder / "digests"
    raw_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(raw_dir, 0o700)

    since_token = _imap_since_token(days, today=today)
    factory = imap_factory or (lambda h, p: imaplib.IMAP4_SSL(h, p, ssl_context=ssl.create_default_context()))

    fetched_files = []
    matched_uids = set()
    try:
        client = factory(resolved_host, resolved_port)
        try:
            client.login(username, secret)
            status, _ = client.select(mailbox_name, readonly=True)
            if status != "OK":
                raise InputError("Unable to open mailbox in read-only mode.")

            # Search strictly for USPS Informed Delivery messages in the bounded window.
            for sender_filter in DEFAULT_USPS_SENDERS:
                st, data = client.uid("search", None, "SINCE", since_token, "FROM", f'"{sender_filter}"')
                if st == "OK" and data and data[0]:
                    for uid in data[0].split():
                        matched_uids.add(uid)

            # Take most recent up to max_messages.
            ordered_uids = sorted(matched_uids, key=lambda u: int(u) if u.isdigit() else 0)[-max_messages:]
            for uid in ordered_uids:
                # BODY.PEEK[] never flips the \Seen flag even on servers that ignore readonly.
                st, msg_data = client.uid("fetch", uid, "(BODY.PEEK[])")
                if st != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                        raw_bytes = bytes(part[1])
                        break
                if not raw_bytes:
                    continue
                digest_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
                out_eml = raw_dir / f"digest-{digest_hash}.eml"
                if not out_eml.exists():
                    fd = os.open(out_eml, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as handle:
                        handle.write(raw_bytes)
                        handle.flush()
                        os.fsync(handle.fileno())
                fetched_files.append(str(out_eml))
        finally:
            try:
                client.logout()
            except Exception:
                pass
    except InputError:
        raise
    except Exception:
        raise InputError("IMAP read-only pull failed. Check host, app password, and IMAP access settings.") from None

    ingest_summary = ingest_path(raw_dir, folder, include_nonmail=include_nonmail) if fetched_files else {
        "added_count": 0,
        "skipped_duplicates": 0,
        "filtered_nonmail_images": 0,
        "total_staged_pieces": 0,
    }
    return {
        "host": resolved_host,
        "mailbox": mailbox_name,
        "readonly": True,
        "days": days,
        "digests_matched": len(matched_uids),
        "digests_fetched": len(fetched_files),
        "digests_dir": str(raw_dir),
        "ingest": ingest_summary,
        "note": "Read-only IMAP search scoped to USPS Informed Delivery senders. No inbox flags were modified.",
    }
