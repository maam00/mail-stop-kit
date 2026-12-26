"""Local-only initialization and mail ingestion for USPS Informed Delivery & photos.

Zero runtime dependencies. Never fetches remote URLs, never contacts a mailbox,
and never marks extracted fields as human-reviewed.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import json
import mailbox
import os
import re
import stat
import tempfile
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from .ledger import Ledger
from .policy import InputError, validate_household, validate_piece

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
DOC_EXTENSIONS = IMAGE_EXTENSIONS | {".pdf"}
MIN_MAILPIECE_BYTES = 1024
NONMAIL_KEYWORDS = (
    "logo", "header", "footer", "banner", "spacer", "pixel", "track", "beacon",
    "icon", "button", "badge", "facebook", "twitter", "instagram", "youtube",
    "linkedin", "pinterest", "social", "ridealong", "ride-along", "ride_along",
    "promo", "advert", "campaign", "usps-logo", "usps_logo", "informed-delivery-logo",
    "package-icon", "arrow", "divider", "transparent",
)
MAILPIECE_ALT_CUES = re.compile(r"\b(?:mailpiece|mail\s*piece|scanned\s*image|letter\s*image|envelope)\b", re.I)
USPS_SENDER_CUES = (
    "informeddelivery.usps.com",
    "usps.gov",
    "usps.com",
)
DIGEST_DATE_PATTERNS = (
    # e.g., "Tuesday, Oct 20, 2026" or "October 20, 2026"
    re.compile(r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}\b", re.I),
    # e.g., "10/20/2026"
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b"),
    # e.g., "2026-10-20"
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
)
FILENAME_DATE_RE = re.compile(r"(20\d{2})[-_](\d{2})[-_](\d{2})")
MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/tiff": ".tif",
    "application/pdf": ".pdf",
}


class _HtmlImgParser(HTMLParser):
    """Collect <img> metadata (src, alt, width, height) and visible text snippets."""

    def __init__(self):
        super().__init__()
        self.images = []
        self.text_chunks = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "img":
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            self.images.append({
                "src": attr_map.get("src", "").strip(),
                "alt": attr_map.get("alt", "").strip(),
                "width": attr_map.get("width", "").strip(),
                "height": attr_map.get("height", "").strip(),
                "class": attr_map.get("class", "").strip(),
                "id": attr_map.get("id", "").strip(),
            })

    def handle_data(self, data):
        cleaned = " ".join(data.split())
        if cleaned:
            self.text_chunks.append(cleaned)


def _private_file_exists(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise InputError("Private files must be regular files with one link.")
    return True


def _write_atomic(path: Path, data: bytes, *, replace: bool) -> None:
    if path.parent.is_symlink():
        raise InputError("Private files need a dedicated directory, not a symlink.")
    if _private_file_exists(path) and not replace:
        if path.read_bytes() == data:
            return
        raise InputError("An existing image has different contents. Check the workspace before continuing.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # mkstemp creates a unique owner-only file on the destination filesystem.
    # Do not chmod the destination after replacement or follow an old .tmp link.
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".mail-stop-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _write_private_json(path: Path, value) -> None:
    data = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    _write_atomic(path, data.encode("utf-8"), replace=True)


def _write_private_bytes(path: Path, data: bytes) -> None:
    _write_atomic(path, data, replace=False)


def _parse_date_token(text_value: str) -> str | None:
    if not text_value:
        return None
    for pattern in DIGEST_DATE_PATTERNS:
        match = pattern.search(text_value)
        if not match:
            continue
        raw = match.group(0).replace(",", "")
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%B %d %Y", "%b %d %Y"):
            try:
                return datetime.strptime(raw, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _parse_email_date(header_value: str | None) -> tuple[str | None, str | None]:
    if not header_value:
        return None, None
    try:
        dt = email.utils.parsedate_to_datetime(header_value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(), dt.date().isoformat()
    except (TypeError, ValueError, IndexError):
        return None, None


def _int_dim(value: str) -> int | None:
    match = re.match(r"^\s*(\d+)", value or "")
    return int(match.group(1)) if match else None


def _is_likely_nonmail(filename: str, cid: str, img_meta: dict | None, size: int) -> tuple[bool, str]:
    if size < MIN_MAILPIECE_BYTES:
        return True, "below_size_threshold"
    meta_alt = (img_meta or {}).get("alt", "")
    if MAILPIECE_ALT_CUES.search(meta_alt):
        return False, "mailpiece_alt_match"
    if img_meta:
        w, h = _int_dim(img_meta.get("width", "")), _int_dim(img_meta.get("height", ""))
        if (w is not None and w <= 60) or (h is not None and h <= 60):
            return True, "small_html_dimension"
    combined = " ".join([
        filename or "",
        cid or "",
        meta_alt,
        (img_meta or {}).get("class", ""),
        (img_meta or {}).get("id", ""),
    ]).casefold()
    for token in NONMAIL_KEYWORDS:
        if token in combined:
            return True, f"keyword:{token}"
    return False, "candidate_mailpiece"


def _verify_informed_delivery(msg) -> bool:
    sender = (msg.get("From") or "").casefold()
    subject = (msg.get("Subject") or "").casefold()
    if any(cue in sender for cue in USPS_SENDER_CUES) and ("informed delivery" in subject or "daily digest" in subject):
        return True
    if "usps informed delivery" in subject or "your daily digest" in subject:
        return True
    return False


def _require_household_workspace(folder: Path):
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise InputError("Use a dedicated directory, not a symlink, for private data.")
    if any(os.path.lexists(folder / name) for name in (".mail-stop-demo-v1", "handoff.sqlite3")):
        raise InputError("Keep the fictional demo separate. Choose a different folder for household data.")


def _read_sources(data_dir: Path) -> dict:
    _require_household_workspace(data_dir)
    sources_path = data_dir / "sources.json"
    if not _private_file_exists(sources_path):
        return {"schema_version": 1, "items": {}}
    try:
        sources = json.loads(sources_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise InputError("Cannot read sources.json. Check the local source records.") from None
    if (not isinstance(sources, dict) or type(sources.get("schema_version")) is not int or sources["schema_version"] != 1
            or not isinstance(sources.get("items"), dict)):
        raise InputError("Unsupported sources.json format.")
    for meta in sources["items"].values():
        if not isinstance(meta, dict) or meta.get("source_type") not in (
                "informed_delivery_email", "email_attachment", "local_scan_or_photo"):
            raise InputError("Invalid source type in sources.json.")
    return sources


def staged_piece(value, source_items):
    """Preserve email provenance across edits, including pre-schema imports."""
    piece = validate_piece(value)
    source = source_items.get(piece["id"])
    if source:
        if source["source_type"] in ("informed_delivery_email", "email_attachment"):
            piece["observation_type"] = "preview"
        else:
            piece.setdefault("observation_type", "unknown")
    return piece


def _validate_staged(raw, sources):
    if not isinstance(raw, list):
        raise InputError("Existing mail.json must be a JSON array.")
    return [staged_piece(item, sources["items"]) for item in raw]


def staged_mail(data_dir, raw) -> list[dict]:
    """Validate staged observations against the workspace's local source records."""
    return _validate_staged(raw, _read_sources(Path(data_dir)))


def _load_existing_staging(data_dir: Path) -> tuple[list[dict], dict]:
    sources = _read_sources(data_dir)
    mail_path = data_dir / "mail.json"
    try:
        raw = json.loads(mail_path.read_text(encoding="utf-8")) if _private_file_exists(mail_path) else []
    except (OSError, ValueError):
        raise InputError("Cannot read the existing mail.json. Check the private workspace.") from None
    return _validate_staged(raw, sources), sources


def _check_workspace_for_write(folder: Path, *, digest_source=False):
    """Validate before mkdir, chmod, ledger setup or replacement of any record."""
    _require_household_workspace(folder)
    for location in (folder, folder.resolve()):
        if any(os.path.lexists(parent / ".git") for parent in (location, *location.parents)):
            raise InputError("Keep private mail outside Git repositories.")
    if not folder.exists():
        return [], {"schema_version": 1, "items": {}}
    names = {p.name for p in folder.iterdir()}
    if "mail-stop.sqlite3" in names:
        raise InputError("A standalone ledger cannot be reused as a household workspace.")
    for name in ("images", "ledger", "digests"):
        if name in names:
            _require_household_workspace(folder / name)
    staging = {"mail.json", "sources.json", "images"}
    # IMAP can save digests before the first ingest. Only accept its own raw
    # folder as this exception, never claim an arbitrary non-empty directory.
    raw_import = digest_source and names == {"digests"} and all(
        re.fullmatch(r"digest-[0-9a-f]{16}\.eml", p.name) and _private_file_exists(p)
        for p in (folder / "digests").iterdir()
    )
    if "household.json" in names:
        db = folder / "ledger" / "mail-stop.sqlite3"
        if not staging <= names or not _private_file_exists(db) or not _private_file_exists(folder / "household.json"):
            raise InputError("Incomplete workspace. Check its private files before continuing.")
        for suffix in ("-journal", "-shm", "-wal"):
            _private_file_exists(db.with_name(db.name + suffix))
        try:
            validate_household(json.loads((folder / "household.json").read_text(encoding="utf-8")))
        except (ValueError, OSError):
            raise InputError("Check the existing household.json before continuing.") from None
    elif names and not raw_import and names - {"digests"} != staging:
        raise InputError("Choose a new or empty directory, or an existing Mail Stop Kit workspace.")
    return _load_existing_staging(folder)


def init_workspace(data_dir, *, address: str, residents: list[str], former_residents: list[str] | None = None, force: bool = False) -> dict:
    """Create a private local workspace directory with household.json, ledger, and staging files."""
    folder = Path(data_dir).expanduser().absolute()
    household = validate_household({
        "address": address,
        "residents": residents,
        "former_residents": former_residents or [],
    })
    _check_workspace_for_write(folder)
    household_path = folder / "household.json"
    if household_path.exists() and not force:
        raise InputError("household.json already exists in this folder. Pass --force to replace it.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    ledger_dir = folder / "ledger"
    Ledger(ledger_dir)
    os.chmod(folder, 0o700)
    (folder / "images").mkdir(mode=0o700, exist_ok=True)
    os.chmod(folder / "images", 0o700)
    _write_private_json(household_path, household)
    mail_path = folder / "mail.json"
    if not mail_path.exists():
        _write_private_json(mail_path, [])
    sources_path = folder / "sources.json"
    if not sources_path.exists():
        _write_private_json(sources_path, {"schema_version": 1, "items": {}})
    return {
        "workspace": str(folder),
        "household_file": str(household_path),
        "mail_file": str(mail_path),
        "sources_file": str(sources_path),
        "images_dir": str(folder / "images"),
        "ledger_dir": str(ledger_dir),
        "household": household,
    }


def _extract_from_email_message(msg, *, origin_label: str, images_dir: Path, include_nonmail: bool = False) -> tuple[list[dict], dict[str, dict], dict]:
    message_id = (msg.get("Message-ID") or "").strip()
    subject = (msg.get("Subject") or "").strip()
    sender_header = (msg.get("From") or "").strip()
    email_iso, email_day = _parse_email_date(msg.get("Date"))
    verified_usps = _verify_informed_delivery(msg)

    html_parts = []
    text_parts = []
    binary_parts = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = (part.get_content_type() or "").casefold()
        if ctype == "text/html":
            try:
                html_parts.append(part.get_content())
            except Exception:
                payload = part.get_payload(decode=True) or b""
                html_parts.append(payload.decode("utf-8", errors="replace"))
        elif ctype == "text/plain":
            try:
                text_parts.append(part.get_content())
            except Exception:
                payload = part.get_payload(decode=True) or b""
                text_parts.append(payload.decode("utf-8", errors="replace"))
        elif ctype.startswith("image/") or ctype == "application/pdf":
            payload = part.get_payload(decode=True)
            if payload:
                cid = (part.get("Content-ID") or "").strip().strip("<>")
                filename = part.get_filename() or ""
                binary_parts.append({
                    "ctype": ctype,
                    "cid": cid,
                    "filename": filename,
                    "payload": payload,
                })

    img_by_cid = {}
    parsed_text = []
    for html in html_parts:
        parser = _HtmlImgParser()
        parser.feed(html)
        parsed_text.extend(parser.text_chunks)
        for img in parser.images:
            src = img["src"]
            if src.lower().startswith("cid:"):
                img_by_cid[src[4:].strip().strip("<>")] = img

    digest_date = (
        _parse_date_token(subject)
        or _parse_date_token(" ".join(parsed_text[:40]))
        or _parse_date_token(" ".join(text_parts)[:1000])
        or email_day
    )
    msg_fingerprint = message_id or hashlib.sha256((origin_label + "|" + subject + "|" + (email_iso or "")).encode()).hexdigest()[:16]

    pieces = []
    source_entries = {}
    stats = {"verified_usps_digest": verified_usps, "kept_mailpieces": 0, "filtered_nonmail": 0, "text_only": len(binary_parts) == 0}

    for idx, part in enumerate(binary_parts):
        img_meta = img_by_cid.get(part["cid"]) if part["cid"] else None
        is_nonmail, filter_reason = _is_likely_nonmail(part["filename"], part["cid"], img_meta, len(part["payload"]))
        if is_nonmail:
            stats["filtered_nonmail"] += 1
            if not include_nonmail:
                continue
        else:
            stats["kept_mailpieces"] += 1

        img_sha = hashlib.sha256(part["payload"]).hexdigest()
        piece_id = "id-" + hashlib.sha256(f"{msg_fingerprint}|{idx}|{img_sha}".encode()).hexdigest()[:16]
        ext = MIME_EXT.get(part["ctype"], Path(part["filename"]).suffix.lower() or ".bin")
        if ext not in DOC_EXTENSIONS:
            ext = ".jpg"
        image_name = f"{piece_id}{ext}"
        image_path = images_dir / image_name
        _write_private_bytes(image_path, part["payload"])

        evidence_bits = [
            f"USPS Informed Delivery preview image (digest {digest_date or 'date unknown'})"
            if verified_usps
            else f"Email image preview from {origin_label}",
            "physical delivery unverified",
            f"staged image: {image_name}",
        ]
        if is_nonmail:
            evidence_bits.append(f"flagged non-mailpiece ({filter_reason})")

        piece = validate_piece({
            "id": piece_id,
            "sender": "",
            "recipient": "",
            "address": "",
            "kind": "unknown",
            "is_mailpiece": not is_nonmail,
            "observation_type": "preview",
            "evidence": "; ".join(evidence_bits),
            "reviewed_fields": [],
            "received_on": digest_date,
        })
        pieces.append(piece)
        source_entries[piece_id] = {
            "source_type": "informed_delivery_email" if verified_usps else "email_attachment",
            "verified_usps_digest": verified_usps,
            "origin": origin_label,
            "message_id": message_id or None,
            "subject": subject[:200],
            "from_header": sender_header[:200],
            "digest_date": digest_date,
            "email_received_at": email_iso,
            "image_file": image_name,
            "image_path": str(image_path),
            "image_sha256": img_sha,
            "original_filename": part["filename"] or None,
            "content_type": part["ctype"],
            "size_bytes": len(part["payload"]),
            "classification_hint": filter_reason,
        }

    return pieces, source_entries, stats


def _extract_from_image_file(file_path: Path, *, images_dir: Path, scan_hashes: set[str]) -> tuple[dict, dict] | None:
    data = file_path.read_bytes()
    if len(data) == 0:
        raise InputError(f"Empty image/document file: {file_path.name}")
    img_sha = hashlib.sha256(data).hexdigest()
    if img_sha in scan_hashes:
        return None
    match = FILENAME_DATE_RE.search(file_path.name)
    if match:
        observed = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
        try:
            date.fromisoformat(observed)
        except ValueError:
            observed = None
    else:
        observed = None
    date_source = "filename" if observed is not None else "file_mtime"
    if observed is None:
        observed = datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc).date().isoformat()
    # A filename, copy date or extension change is not another delivery.
    piece_id = "scan-" + img_sha[:16]
    ext = file_path.suffix.lower()
    image_name = f"{piece_id}{ext}"
    image_path = images_dir / image_name
    _write_private_bytes(image_path, data)
    piece = validate_piece({
        "id": piece_id,
        "sender": "",
        "recipient": "",
        "address": "",
        "kind": "unknown",
        "is_mailpiece": True,
        "observation_type": "unknown",
        "evidence": f"Local scan/photo ({file_path.name}); awaiting transcription and human review; staged image: {image_name}",
        "reviewed_fields": [],
        "received_on": observed,
    })
    source = {
        "source_type": "local_scan_or_photo",
        "origin": str(file_path),
        "original_filename": file_path.name,
        "observed_date_source": date_source,
        "observed_on": observed,
        "image_file": image_name,
        "image_path": str(image_path),
        "image_sha256": img_sha,
        "size_bytes": len(data),
    }
    return piece, source


def ingest_path(source_path, data_dir, *, include_nonmail: bool = False, default_address: str = "") -> dict:
    """Ingest .eml, .mbox, or scanned envelope images/PDFs into a private workspace.

    Idempotent: existing piece IDs already in mail.json are preserved untouched so
    prior human review or transcription is never overwritten.
    """
    src = Path(source_path).expanduser().absolute()
    if src.is_symlink() or not src.exists():
        raise InputError("Choose an existing ingest source rather than a symlink.")
    folder = Path(data_dir).expanduser().absolute()
    existing_pieces, sources = _check_workspace_for_write(folder, digest_source=(src == folder / "digests"))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    images_dir = folder / "images"
    images_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(images_dir, 0o700)
    # If the first import fails partway, keep the staging area recognizable
    # for a retry. No existing file is reset.
    if not (folder / "mail.json").exists():
        _write_private_json(folder / "mail.json", [])
    if not (folder / "sources.json").exists():
        _write_private_json(folder / "sources.json", sources)

    existing_ids = {p["id"] for p in existing_pieces}
    # Older scan IDs included filenames and dates. Preserve those IDs, edits
    # and ledger links. A digest preview never consumes a local scan identity.
    scan_hashes = {
        meta["image_sha256"] for meta in sources["items"].values()
        if meta["source_type"] == "local_scan_or_photo" and isinstance(meta.get("image_sha256"), str)
    }

    # Optionally prefill address from household.json? No — never fabricate observed envelope text;
    # keep address empty unless explicitly supplied, and NEVER mark it in reviewed_fields.
    candidate_files = sorted(src.rglob("*")) if src.is_dir() else [src]
    added_ids = []
    repaired_source = False
    skipped_duplicates = 0
    filtered_nonmail_total = 0
    emails_processed = 0
    text_only_emails = 0
    images_processed = 0

    def register(piece, source_meta):
        nonlocal skipped_duplicates, repaired_source
        if default_address and not piece["address"]:
            piece = validate_piece({**piece, "address": default_address})
        if piece["id"] in existing_ids:
            skipped_duplicates += 1
            if piece["id"] not in sources["items"]:
                sources["items"][piece["id"]] = source_meta
                repaired_source = True
            return
        existing_pieces.append(piece)
        existing_ids.add(piece["id"])
        sources["items"][piece["id"]] = source_meta
        added_ids.append(piece["id"])

    for item in candidate_files:
        if item.is_symlink() or not item.is_file() or item.name.startswith("."):
            continue
        if item.is_relative_to(images_dir):
            # A broad input folder may contain the destination too. A staged
            # digest image is never an independent scan of a physical piece.
            continue
        suffix = item.suffix.lower()
        if suffix == ".eml":
            emails_processed += 1
            with item.open("rb") as handle:
                msg = email.message_from_binary_file(handle, policy=email.policy.default)
            pieces, metas, stats = _extract_from_email_message(
                msg, origin_label=item.name, images_dir=images_dir, include_nonmail=include_nonmail
            )
            filtered_nonmail_total += stats["filtered_nonmail"]
            if stats["text_only"]:
                text_only_emails += 1
            for piece in pieces:
                register(piece, metas[piece["id"]])
        elif suffix == ".mbox":
            mbox = mailbox.mbox(str(item))
            try:
                for msg_index, raw_msg in enumerate(mbox):
                    emails_processed += 1
                    msg = email.message_from_bytes(bytes(raw_msg), policy=email.policy.default)
                    pieces, metas, stats = _extract_from_email_message(
                        msg, origin_label=f"{item.name}#{msg_index}", images_dir=images_dir, include_nonmail=include_nonmail
                    )
                    filtered_nonmail_total += stats["filtered_nonmail"]
                    if stats["text_only"]:
                        text_only_emails += 1
                    for piece in pieces:
                        register(piece, metas[piece["id"]])
            finally:
                mbox.close()
        elif suffix in DOC_EXTENSIONS:
            images_processed += 1
            scan = _extract_from_image_file(item, images_dir=images_dir, scan_hashes=scan_hashes)
            if scan is None:
                skipped_duplicates += 1
                continue
            piece, meta = scan
            scan_hashes.add(meta["image_sha256"])
            register(piece, meta)

    _write_private_json(folder / "mail.json", existing_pieces)
    # Revalidate mail above, but preserve unchanged source records byte for
    # byte on duplicate imports, including legacy Windows line endings.
    if added_ids or repaired_source:
        _write_private_json(folder / "sources.json", sources)
    return {
        "workspace": str(folder),
        "mail_file": str(folder / "mail.json"),
        "sources_file": str(folder / "sources.json"),
        "emails_processed": emails_processed,
        "text_only_emails": text_only_emails,
        "images_processed": images_processed,
        "added_count": len(added_ids),
        "added_ids": added_ids,
        "skipped_duplicates": skipped_duplicates,
        "filtered_nonmail_images": filtered_nonmail_total,
        "total_staged_pieces": len(existing_pieces),
        "human_review_required": True,
        "note": "Staged pieces have reviewed_fields=[] and kind='unknown'. Transcribe and confirm fields in `mail-stop ui` or mail.json before preparing drafts.",
    }
