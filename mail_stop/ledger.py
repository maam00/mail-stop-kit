"""Private, append-only observations and outcomes; this module never submits mail."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .policy import InputError, normalize, observation_type, require_dispatch_evidence, text

EVENTS = {"submitted", "uncertain", "acknowledged", "change_reported", "mail_observed", "test_submitted", "closed", "confirmation_completed"}
SOURCES = {"user_report", "provider_message", "selected_envelope", "selected_digest", "local_note"}
AD_CASES = {"occupant", "household", "former_resident"}
# Intentionally outside EVENTS. Only correct_observation can append this event.
CORRECTION = "observation_corrected"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def now():
    return datetime.now(timezone.utc).isoformat()


def validate_event(kind, source, evidence, observed_on=None, reference=None):
    if kind not in EVENTS or source not in SOURCES:
        raise InputError("Unsupported event or evidence source.")
    if kind in {"acknowledged", "change_reported"} and source != "provider_message":
        raise InputError("Acknowledgment or a provider-reported change requires a provider message; a user report is not a provider receipt.")
    allowed = {"submitted": {"user_report", "provider_message"}, "uncertain": {"user_report", "local_note"},
               "test_submitted": {"provider_message", "local_note"}, "closed": {"user_report"},
               "confirmation_completed": {"user_report", "provider_message"},
               "mail_observed": {"user_report", "selected_envelope", "selected_digest"}}
    if kind in allowed and source not in allowed[kind]:
        raise InputError("That evidence source is not suitable for this event.")
    result = {"kind": kind, "source": source, "evidence": text(evidence, "Evidence note", 2000)}
    if kind == "mail_observed" and observed_on is None:
        raise InputError("A mail observation needs --observed-on YYYY-MM-DD.")
    if observed_on is not None:
        from datetime import date
        try:
            if not isinstance(observed_on, str) or date.fromisoformat(observed_on).isoformat() != observed_on:
                raise ValueError
        except ValueError:
            raise InputError("observed_on must be an ISO date (YYYY-MM-DD).") from None
        result["observed_on"] = observed_on
    if reference is not None:
        result["reference"] = text(reference, "Receipt reference", 500)
    return result


def summary(events, mailings=()):
    state, latest_observation = "draft", None
    labels = {"submitted": "submission_recorded", "uncertain": "submission_uncertain", "acknowledged": "provider_acknowledged",
              "change_reported": "provider_reported_change", "test_submitted": "test_only", "closed": "closed_by_user"}
    for event in events:
        if event["kind"] in {"confirmation_completed", CORRECTION}:
            continue
        if event["kind"] == "mail_observed":
            if latest_observation is None or event["observed_on"] >= latest_observation["observed_on"]:
                latest_observation = event
        else:
            state = labels[event["kind"]]
    if state not in {"closed_by_user", "provider_acknowledged", "provider_reported_change"}:
        real = [m for m in mailings if m["mode"] == "live"]
        tests = [m for m in mailings if m["mode"] == "test"]
        if any(m["state"] == "accepted" for m in real):
            state = "submission_recorded"
        elif any(m["state"] in {"submitting", "uncertain"} for m in real) and state != "submission_recorded":
            state = "submission_uncertain"
        elif state == "draft":
            if any(m["state"] == "accepted" for m in tests):
                state = "test_only"
            elif any(m["state"] in {"submitting", "uncertain"} for m in tests):
                state = "test_submission_uncertain"
    return {"state": state, "latest_mail_observation": latest_observation,
            "mail_reduction_verified": False,
            "note": "Manual events are operator-supplied. Lob evidence is shown separately and can establish provider acceptance, never that mail stopped."}


class Ledger:
    def __init__(self, folder, *, read_only=False):
        self.read_only = read_only
        self.folder = Path(folder).expanduser().absolute()
        if self.folder.is_symlink():
            raise InputError("Use a dedicated directory, not a symlink, for private data.")
        self.path = self.folder / "mail-stop.sqlite3"
        if read_only and not self.path.is_file():
            raise InputError("No saved ledger here. Check the directory or run setup.")
        if self.folder.exists():
            if not self.folder.is_dir():
                raise InputError("The data path must be a dedicated directory.")
            if not self.path.exists() and any(self.folder.iterdir()):
                raise InputError("Choose an empty dedicated data directory; existing unrelated files will not be changed.")
        else:
            self.folder.mkdir(mode=0o700, parents=True)
        if self.path.is_symlink():
            raise InputError("The private database must not be a symlink.")
        if self.path.exists():
            info = self.path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise InputError("The private database must be a regular file with one link.")
        else:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        with self.db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            existing = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version not in {0, 1, 2, 3} or (version == 0 and existing):
                raise InputError("This is not a supported mail-stop ledger.")
            if version in {1, 2, 3} and existing != ({"requests", "observations", "events", "sqlite_sequence"} | ({"lob_jobs", "lob_audit"} if version >= 2 else set()) | ({"routes"} if version == 3 else set())):
                raise InputError("This is not a supported mail-stop ledger.")
            expected_columns = {
                "requests": [("id", "TEXT", 0, 1), ("payload", "TEXT", 1, 0), ("created_at", "TEXT", 1, 0)],
                "observations": [("hash", "TEXT", 0, 1), ("request_id", "TEXT", 1, 0), ("payload", "TEXT", 1, 0), ("created_at", "TEXT", 1, 0)],
                "events": [("sequence", "INTEGER", 0, 1), ("hash", "TEXT", 1, 0), ("request_id", "TEXT", 1, 0), ("payload", "TEXT", 1, 0), ("created_at", "TEXT", 1, 0)],
            }
            if version >= 2:
                expected_columns.update({
                    "lob_jobs": [("id", "TEXT", 0, 1), ("request_id", "TEXT", 1, 0), ("mode", "TEXT", 1, 0),
                                 ("document", "BLOB", 1, 0), ("manifest", "TEXT", 1, 0), ("digest", "TEXT", 1, 0),
                                 ("state", "TEXT", 1, 0), ("approval", "TEXT", 0, 0), ("claimed_at", "TEXT", 0, 0),
                                 ("key_hash", "TEXT", 0, 0), ("receipt", "TEXT", 0, 0), ("created_at", "TEXT", 1, 0)],
                    "lob_audit": [("sequence", "INTEGER", 0, 1), ("job_id", "TEXT", 1, 0),
                                  ("payload", "TEXT", 1, 0), ("created_at", "TEXT", 1, 0)],
                })
            if version == 3:
                expected_columns["routes"] = [("sequence", "INTEGER", 0, 1), ("hash", "TEXT", 1, 0),
                                               ("request_id", "TEXT", 1, 0), ("payload", "TEXT", 1, 0), ("created_at", "TEXT", 1, 0)]
            if version in {1, 2, 3}:
                for table, expected in expected_columns.items():
                    actual = [(r["name"], r["type"], r["notnull"], r["pk"]) for r in db.execute(f"PRAGMA table_info({table})")]
                    if actual != expected:
                        raise InputError("This is not a supported mail-stop ledger schema.")
            if read_only:
                if version != 3:
                    raise InputError("Older ledger. Back up locally before opening with a write-enabled command to migrate it.")
                return
            os.chmod(self.folder, 0o700)
            os.chmod(self.path, 0o600)
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS observations (
                    hash TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id),
                    payload TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    hash TEXT UNIQUE NOT NULL, request_id TEXT NOT NULL REFERENCES requests(id),
                    payload TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS lob_jobs (
                    id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id), mode TEXT NOT NULL,
                    document BLOB NOT NULL, manifest TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL,
                    approval TEXT, claimed_at TEXT, key_hash TEXT, receipt TEXT, created_at TEXT NOT NULL,
                    UNIQUE(request_id, mode));
                CREATE TABLE IF NOT EXISTS lob_audit (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES lob_jobs(id),
                    payload TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS routes (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT UNIQUE NOT NULL,
                    request_id TEXT NOT NULL REFERENCES requests(id), payload TEXT NOT NULL, created_at TEXT NOT NULL);
                PRAGMA user_version=3;
                COMMIT;
            """)

    @contextmanager
    def db(self):
        db = (sqlite3.connect(self.path.as_uri() + "?mode=ro", timeout=10, uri=True)
              if self.read_only else sqlite3.connect(self.path, timeout=10))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _add(db, request, observations):
        payload = canonical(request)
        row = db.execute("SELECT payload FROM requests WHERE id=?", (request["id"],)).fetchone()
        if row and row["payload"] != payload:
            prior = json.loads(row["payload"])
            # A sender's casing on a later label cannot rewrite the saved draft.
            equivalent = (request["kind"] in AD_CASES
                          and normalize(prior["sender"]) == normalize(request["sender"])
                          and dict(request, sender=prior["sender"]) == prior)
            if not equivalent:
                raise InputError("A request for this target already has a different draft. Review its history before changing the scope; it was not overwritten.")
        db.execute("INSERT OR IGNORE INTO requests(id,payload,created_at) VALUES(?,?,?)", (request["id"], payload, now()))
        for observation in observations:
            encoded = canonical(observation)
            digest = hashlib.sha256((request["id"] + encoded).encode()).hexdigest()
            db.execute("INSERT OR IGNORE INTO observations(hash,request_id,payload,created_at) VALUES(?,?,?,?)",
                       (digest, request["id"], encoded, now()))
        return request["id"]

    def add(self, request, observations):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if request["kind"] in AD_CASES:
                observations = list(observations)
                corrected = self._corrected_ids(db)
                if any(piece["id"] in corrected for piece in observations):
                    raise InputError("A corrected observation cannot be reused as an ad.")
            return self._add(db, request, observations)

    @staticmethod
    def _corrected_ids(db):
        # Observation IDs identify individual pieces across this household.
        # Changing the sender, target or date cannot restore a corrected ad.
        events = (json.loads(row[0]) for row in db.execute("SELECT payload FROM events"))
        return {event["piece_id"] for event in events if event["kind"] == CORRECTION}

    @staticmethod
    def _conflicts(db, plan_value):
        """Reject ambiguous changes to an already saved ad before committing a batch."""
        staged = {row["piece"]["id"]: (i, row) for i, row in enumerate(plan_value["pieces"], 1)}
        conflicts = set()
        if not staged:
            return []
        corrected = Ledger._corrected_ids(db)
        for record in db.execute("SELECT request_id, o.payload, r.payload AS request "
                                 "FROM observations o JOIN requests r ON o.request_id=r.id"):
            if json.loads(record["request"])["kind"] not in AD_CASES:
                continue
            original = json.loads(record["payload"])
            if original["id"] not in staged:
                continue
            number, current = staged[original["id"]]
            piece = current["piece"]
            if original["id"] in corrected:
                # A corrected, protected piece may remain in the staged batch.
                # It can never supply fresh advertising evidence on replay.
                if current["request"]:
                    conflicts.add(number)
                continue
            if ((current["request"] or {}).get("id") != record["request_id"]
                    or piece.get("received_on") != original.get("received_on")
                    or observation_type(piece) != observation_type(original)):
                conflicts.add(number)
        return sorted(conflicts)

    def conflicts(self, plan_value):
        with self.db() as db:
            return self._conflicts(db, plan_value)

    def add_plan(self, plan_value):
        ids = []
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            conflicts = self._conflicts(db, plan_value)
            if conflicts:
                numbers = ", ".join(f"#{i}" for i in conflicts)
                raise InputError(f"Saved observation conflict at {numbers}. Compare the original evidence locally. No batch saved.")
            for row in plan_value["pieces"]:
                if row["request"]:
                    ids.append(self._add(db, row["request"], [row["piece"]]))
        return sorted(set(ids))

    @staticmethod
    def _events(db, ident):
        return [dict(json.loads(row["payload"]), recorded_at=row["created_at"])
                for row in db.execute("SELECT payload,created_at FROM events WHERE request_id=? ORDER BY sequence", (ident,))]

    @staticmethod
    def _observations(db, ident, events):
        corrected = {event["piece_id"] for event in events if event["kind"] == CORRECTION}
        active, excluded = [], []
        for row in db.execute("SELECT payload FROM observations WHERE request_id=? ORDER BY created_at,hash", (ident,)):
            piece = json.loads(row[0])
            (excluded if piece["id"] in corrected else active).append(piece)
        return active, excluded

    def correct_observation(self, case_id, piece_id):
        """Permanently exclude one saved ad ID, retaining all snapshots and receipts."""
        if self.read_only:
            raise InputError("A read-only ledger cannot record a correction.")
        case_id = text(case_id, "Case ID", 400)
        piece_id = text(piece_id, "Observation ID", 400)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM requests WHERE id=?", (case_id,)).fetchone()
            if not row or json.loads(row[0])["kind"] not in AD_CASES:
                raise InputError("Choose a saved advertising case for this correction.")
            active, excluded = self._observations(db, case_id, self._events(db, case_id))
            if any(piece["id"] == piece_id for piece in excluded):
                return False
            if not any(piece["id"] == piece_id for piece in active):
                raise InputError("No saved observation with that ID belongs to this advertising case.")
            event = {"kind": CORRECTION, "source": "user_report", "piece_id": piece_id,
                     "evidence": "Excluded from advertising evidence by the user."}
            payload = canonical(event)
            digest = hashlib.sha256((case_id + payload).encode()).hexdigest()
            db.execute("INSERT INTO events(hash,request_id,payload,created_at) VALUES(?,?,?,?)",
                       (digest, case_id, payload, now()))
        return True

    @staticmethod
    def check_corrections(db, ident, events, *, today=None):
        """Recheck a correction that may have landed between preview and claim."""
        if any(event["kind"] == CORRECTION for event in events):
            request = json.loads(db.execute("SELECT payload FROM requests WHERE id=?", (ident,)).fetchone()[0])
            active, _ = Ledger._observations(db, ident, events)
            require_dispatch_evidence({"request": request, "observations": active}, today=today)

    def get(self, ident):
        with self.db() as db:
            db.execute("BEGIN")  # Events and their observations must share a snapshot.
            row = db.execute("SELECT payload,created_at FROM requests WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise InputError("No request with that ID exists in this ledger.")
            events = self._events(db, ident)
            observations, excluded = self._observations(db, ident, events)
            mailings = []
            for item in db.execute("SELECT id,mode,state,claimed_at,manifest FROM lob_jobs WHERE request_id=? ORDER BY created_at", (ident,)):
                mailing = dict(item)
                manifest = mailing.pop("manifest")
                if mailing["mode"] == "live" and mailing["state"] == "accepted":
                    mailing["route_snapshot"] = json.loads(manifest).get("route_snapshot")
                mailings.append(mailing)
            return {"request": json.loads(row["payload"]), "created_at": row["created_at"], "events": events,
                    "observations": observations, "excluded_observations": excluded,
                    "summary": summary(events, mailings), "lob_mailings": mailings,
                    "routes": [dict(json.loads(r["payload"]), recorded_at=r["created_at"]) for r in db.execute(
                        "SELECT payload,created_at FROM routes WHERE request_id=? ORDER BY sequence", (ident,))]}

    def list(self):
        with self.db() as db:
            ids = [row[0] for row in db.execute("SELECT id FROM requests ORDER BY created_at,id")]
        return [self.get(ident) for ident in ids]

    def claim_attempt(self, ident, evidence, reference=None, *, expected_route=None):
        """Commit an uncertain attempt *before* an external action. Only one caller wins."""
        event = validate_event("uncertain", "local_note", evidence, reference=reference)
        return self._record(ident, event, claim=True, expected_route=expected_route)

    def record(self, ident, event, *, receipt_route_id=None, review_on=None):
        # Revalidate for Python callers as well as the CLI.
        event = validate_event(event.get("kind"), event.get("source"), event.get("evidence"),
                               event.get("observed_on"), event.get("reference"))
        if receipt_route_id is not None or review_on is not None:
            from .routes import day, template, validate
            if event["kind"] != "submitted" or event["source"] != "user_report":
                raise InputError("Choose receipt timing only when reporting a completed request.")
            if review_on is not None:
                if day(review_on) < day(event.get("observed_on", now()[:10])):
                    raise InputError("Choose a review date on or after the submission.")
                event["review_on"] = review_on
            if receipt_route_id is not None:
                # A stated match is timing evidence only. It can never authorize contact.
                known = template(receipt_route_id)
                event["receipt_route"] = validate(known, self.get(ident)["request"])
        return self._record(ident, event)

    def _record(self, ident, event, *, claim=False, expected_route=None):
        # The replay key deliberately excludes internally captured route metadata.
        digest = hashlib.sha256((ident + canonical(event)).encode()).hexdigest()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM requests WHERE id=?", (ident,)).fetchone() is None:
                raise InputError("No request with that ID exists in this ledger.")
            if not claim and db.execute("SELECT 1 FROM events WHERE hash=?", (digest,)).fetchone():
                return False  # Replaying the same local evidence does not create another event.
            events = self._events(db, ident)
            prior = {item["kind"] for item in events}
            mailings = [dict(r) for r in db.execute("SELECT mode,state FROM lob_jobs WHERE request_id=?", (ident,))]
            real_accepted = any(m["mode"] == "live" and m["state"] == "accepted" for m in mailings)
            native_claimed = any(m["state"] in {"submitting", "uncertain", "accepted"} for m in mailings)
            state = summary(events, mailings)["state"]
            if claim and ("uncertain" in prior or "submitted" in prior or "closed" in prior or native_claimed):
                raise InputError("This case is closed or already has an attempt. Reconcile it instead of retrying.")
            if claim:
                self.check_corrections(db, ident, events)
            if expected_route is not None:
                route = db.execute("SELECT payload FROM routes WHERE request_id=? ORDER BY sequence DESC LIMIT 1", (ident,)).fetchone()
                expected = {k: v for k, v in expected_route.items() if k != "recorded_at"}
                if not route or json.loads(route[0]) != expected:
                    raise InputError("The contact route changed. Review the current route before any action.")
            if state == "closed_by_user" and event["kind"] != "mail_observed":
                raise InputError("This request was closed by the user; it will not be silently reopened.")
            if event["kind"] in {"acknowledged", "change_reported", "confirmation_completed"} and "submitted" not in prior and not real_accepted:
                raise InputError("Record evidence of a real submission first. Test-only or uncertain submission is insufficient.")
            if event["kind"] in {"test_submitted", "uncertain", "submitted"} and native_claimed:
                raise InputError("A native Lob attempt already has its own evidence. Use lob-status/lob-reconcile instead of relabeling it manually.")
            if event["kind"] in {"test_submitted", "uncertain", "submitted"} and "submitted" in prior:
                raise InputError("A submission is already recorded. Reconcile the existing receipt instead of recording a resend.")
            if event["kind"] == "test_submitted" and "uncertain" in prior:
                raise InputError("A potentially real submission is uncertain; reconcile it before further attempts.")
            if event["kind"] == "acknowledged" and "change_reported" in prior:
                raise InputError("A change report already exists; preserve that outcome instead of downgrading it.")
            if event["kind"] in {"uncertain", "submitted"}:
                # The route log is append-only. A later revision cannot silently
                # change the processing window of a prior attempt, even on reconciliation.
                revision = db.execute("SELECT COUNT(*) FROM routes WHERE request_id=?", (ident,)).fetchone()[0]
                event["route_revision"] = next((e["route_revision"] for e in events
                                                if e["kind"] == "uncertain" and "route_revision" in e), revision)
                if event["route_revision"] and event.get("receipt_route"):
                    raise InputError("The attempt already has a recorded route. Check the original receipt.")
            db.execute("INSERT INTO events(hash,request_id,payload,created_at) VALUES(?,?,?,?)", (digest, ident, canonical(event), now()))
        return True
