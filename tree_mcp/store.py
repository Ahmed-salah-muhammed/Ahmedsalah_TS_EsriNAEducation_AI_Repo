"""The proposal queue and the action log, kept in one small SQLite file."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY, created_at TEXT, tree_id TEXT, field TEXT, current_value TEXT,
    proposed_value TEXT, reason TEXT, status TEXT DEFAULT 'pending',
    final_value TEXT, reviewer TEXT, evidence TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY, at TEXT, actor TEXT, action TEXT, outcome TEXT, details TEXT,
    previous_hash TEXT, hash TEXT);
CREATE TRIGGER IF NOT EXISTS log_no_update BEFORE UPDATE ON log
    BEGIN SELECT RAISE(ABORT, 'The log can only be added to.'); END;
CREATE TRIGGER IF NOT EXISTS log_no_delete BEFORE DELETE ON log
    BEGIN SELECT RAISE(ABORT, 'The log can only be added to.'); END;
"""
MAX_PENDING = 50


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def plain(word):
    """One word of a log line as printable text, so nothing in it can move the cursor when the log is printed."""
    return "".join(letter if letter.isprintable() else "?" for letter in str(word))[:120]


def _hash(row):
    return hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).hexdigest()


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")  # one writer at a time, across both programs
            yield db
            if db.in_transaction:
                db.execute("COMMIT")
        finally:
            db.close()  # an open transaction is undone here

    # --- action log -------------------------------------------------------
    def log(self, actor, action, outcome, **details):
        """Add one line. Each line carries the hash of the line before, so a changed line shows up."""
        actor, action, outcome = plain(actor), plain(action), plain(outcome)
        with self.connect() as db:
            last = db.execute("SELECT hash FROM log ORDER BY id DESC LIMIT 1").fetchone()
            row = [now(), actor, action, outcome, json.dumps(details, ensure_ascii=False, default=str),
                   last["hash"] if last else ""]
            db.execute("INSERT INTO log (at, actor, action, outcome, details, previous_hash, hash)"
                       " VALUES (?,?,?,?,?,?,?)", [*row, _hash(row)])

    def log_rows(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM log ORDER BY id")]

    def broken_log_line(self):
        """Return the id of the first line that does not add up, or None when the log is intact."""
        previous = ""
        for r in self.log_rows():
            row = [r["at"], r["actor"], r["action"], r["outcome"], r["details"], r["previous_hash"]]
            if r["previous_hash"] != previous or _hash(row) != r["hash"]:
                return r["id"]
            previous = r["hash"]
        return None

    # --- proposals --------------------------------------------------------
    def add_proposal(self, tree_id, field, current, proposed, reason):
        """File one proposal. Returns its number, and whether it is new.

        One field of one tree waits once. The same change again gives the number of the proposal that is
        waiting, and nothing is added. Another value for that field is refused until a person has decided.
        """
        with self.connect() as db:
            pending = db.execute("SELECT id, tree_id, field, proposed_value FROM proposals"
                                 " WHERE status='pending'").fetchall()
            for waiting in pending:
                if (waiting["tree_id"], waiting["field"]) != (tree_id, field):
                    continue
                value = json.loads(waiting["proposed_value"])
                if value == proposed:
                    return waiting["id"], False
                raise ValueError(f"{tree_id} already has proposal {waiting['id']} waiting for {field}, with the "
                                 f"value {value}. The reviewer must decide that one first.")
            if len(pending) >= MAX_PENDING:
                raise ValueError(f"{MAX_PENDING} proposals are waiting. A person must review some first.")
            cursor = db.execute(
                "INSERT INTO proposals (created_at, tree_id, field, current_value, proposed_value, reason)"
                " VALUES (?,?,?,?,?,?)",
                [now(), tree_id, field, json.dumps(current), json.dumps(proposed), reason])
            return cursor.lastrowid, True

    def close_proposal(self, number, status, final, reviewer, evidence):
        """Record a person's decision on a pending proposal. False means it was no longer pending."""
        with self.connect() as db:
            changed = db.execute(
                "UPDATE proposals SET status=?, final_value=?, reviewer=?, evidence=?, decided_at=?"
                " WHERE id=? AND status='pending'",
                [status, json.dumps(final) if final is not None else None, reviewer, evidence, now(), number])
            return changed.rowcount == 1

    def proposals(self, status=None):
        with self.connect() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM proposals ORDER BY id")]
        for r in rows:
            for column in ("current_value", "proposed_value", "final_value"):
                r[column] = json.loads(r[column]) if r[column] is not None else None
        return [r for r in rows if status in (None, r["status"])]
