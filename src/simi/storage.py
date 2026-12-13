"""SQLite is authoritative; Streamlit session state is disposable."""

import fcntl
import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from simi.schemas import Character


def now():
    return datetime.now(timezone.utc).isoformat()


def identifier():
    return uuid.uuid4().hex


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_version VALUES (1);
CREATE TABLE IF NOT EXISTS character_versions (
    version TEXT PRIMARY KEY, source_text TEXT NOT NULL, normalized_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, character_version TEXT NOT NULL REFERENCES character_versions(version),
    participant_id TEXT NOT NULL, participant_name TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0, state_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
    number INTEGER NOT NULL CHECK(number IN (1, 2)), status TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT, boundary INTEGER,
    start_state_json TEXT NOT NULL, checkpoint_json TEXT,
    record_status TEXT NOT NULL DEFAULT 'none', record_json TEXT,
    UNIQUE(conversation_id, number)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_meeting ON meetings(conversation_id)
    WHERE status = 'active';
CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY, meeting_id TEXT NOT NULL REFERENCES meetings(id),
    status TEXT NOT NULL, revision INTEGER NOT NULL, error_code TEXT,
    created_at TEXT NOT NULL, completed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_unresolved_turn ON turns(meeting_id)
    WHERE status IN ('processing', 'failed');
CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
    meeting_id TEXT NOT NULL REFERENCES meetings(id), turn_id TEXT NOT NULL REFERENCES turns(id),
    role TEXT NOT NULL CHECK(role IN ('user','assistant')), content TEXT NOT NULL,
    created_at TEXT NOT NULL, UNIQUE(turn_id, role)
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
    meeting_id TEXT NOT NULL REFERENCES meetings(id), turn_id TEXT NOT NULL REFERENCES turns(id),
    revision INTEGER NOT NULL, kind TEXT NOT NULL, data_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS diagnostics (
    meeting_id TEXT NOT NULL REFERENCES meetings(id), turn_id TEXT REFERENCES turns(id),
    stage TEXT NOT NULL, check_name TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS passage_cache (
    message_id TEXT NOT NULL REFERENCES messages(id),
    page_hash TEXT NOT NULL, selected_json TEXT NOT NULL,
    PRIMARY KEY(message_id,page_hash)
);
CREATE TABLE IF NOT EXISTS disclosures (
    conversation_id TEXT NOT NULL REFERENCES conversations(id), fact_id TEXT NOT NULL,
    message_id TEXT NOT NULL REFERENCES messages(id), meeting_id TEXT NOT NULL REFERENCES meetings(id),
    PRIMARY KEY(conversation_id, fact_id, message_id)
);
"""


class BusyConversation(RuntimeError):
    pass


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            version = db.execute("SELECT max(version) FROM schema_version").fetchone()[0]
            if version != 1:
                raise RuntimeError("Unsupported database schema version.")
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def locked(self, conversation_id: str):
        digest = hashlib.sha256(conversation_id.encode()).hexdigest()[:24]
        lock_dir = self.path.parent / ".locks"
        lock_dir.mkdir(exist_ok=True)
        with (lock_dir / f"{self.path.name}.{digest}.lock").open("a") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise BusyConversation("This conversation is already processing an action.") from error
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def character(self, version):
        with self.connect() as db:
            row = db.execute(
                "SELECT normalized_json FROM character_versions WHERE version=?", (version,)
            ).fetchone()
        return Character.model_validate_json(row[0]) if row else None

    def save_character(self, character, source_text):
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO character_versions VALUES (?,?,?,?)",
                (character.version, source_text, character.model_dump_json(), now()),
            )

    def conversation(self, conversation_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["state"] = json.loads(result.pop("state_json"))
        return result

    def create_conversation(self, conversation_id, character, participant_id, participant_name):
        state = {
            "stance": character.source.stance.position,
            "stance_changed": False,
            "proposal": None,
            "memories": [],
            "assessments": [],
            "disclosed_fact_ids": [],
        }
        with self.connect() as db:
            db.execute(
                "INSERT INTO conversations VALUES (?,?,?,?,0,?,?)",
                (conversation_id, character.version, participant_id, participant_name, encode(state), now()),
            )

    def meetings(self, conversation_id):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM meetings WHERE conversation_id=? ORDER BY number", (conversation_id,)
                )
            ]

    def meeting(self, meeting_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if not row:
            raise ValueError("Unknown meeting.")
        return dict(row)

    def start_meeting(self, conversation_id, expected_previous_id):
        meetings = self.meetings(conversation_id)
        if meetings and meetings[-1]["status"] == "active":
            return meetings[-1]
        if len(meetings) >= 2:
            raise ValueError("Both meetings are complete. Use a new conversation ID for another run.")
        latest_id = meetings[-1]["id"] if meetings else None
        if expected_previous_id != latest_id:
            raise ValueError("Meeting state changed; refresh before starting the next meeting.")
        conversation = self.conversation(conversation_id)
        meeting_id = identifier()
        with self.connect() as db:
            db.execute(
                """INSERT INTO meetings
                (id,conversation_id,number,status,started_at,start_state_json)
                VALUES (?,?,?,'active',?,?)""",
                (meeting_id, conversation_id, len(meetings) + 1, now(), encode(conversation["state"])),
            )
        return self.meeting(meeting_id)

    def pending_turn(self, meeting_id):
        with self.connect() as db:
            row = db.execute(
                """SELECT t.*,m.content,m.id AS user_message_id FROM turns t
                JOIN messages m ON m.turn_id=t.id AND m.role='user'
                WHERE t.meeting_id=? AND t.status IN ('processing','failed')""",
                (meeting_id,),
            ).fetchone()
        return dict(row) if row else None

    def turn(self, turn_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
        return dict(row) if row else None

    def begin_turn(self, conversation_id, meeting_id, turn_id, content):
        meeting = self.meeting(meeting_id)
        if meeting["conversation_id"] != conversation_id:
            raise ValueError("Meeting does not belong to this conversation.")
        previous = self.turn(turn_id)
        if previous:
            with self.connect() as db:
                original = db.execute(
                    "SELECT content FROM messages WHERE turn_id=? AND role='user'", (turn_id,)
                ).fetchone()[0]
            if previous["meeting_id"] != meeting_id or original != content:
                raise ValueError("A request ID cannot be reused for different input.")
            if previous["status"] == "completed":
                return previous
        if meeting["status"] != "active":
            raise ValueError("Start an active meeting before chatting.")
        pending = self.pending_turn(meeting_id)
        if pending and pending["id"] != turn_id:
            raise ValueError("Retry the unanswered message before sending another.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not previous:
                revision = db.execute(
                    "SELECT revision FROM conversations WHERE id=?", (conversation_id,)
                ).fetchone()[0]
                db.execute(
                    "INSERT INTO turns (id,meeting_id,status,revision,created_at) VALUES (?,?,?,?,?)",
                    (turn_id, meeting_id, "processing", revision, now()),
                )
                db.execute(
                    """INSERT INTO messages (id,meeting_id,turn_id,role,content,created_at)
                           VALUES (?,?,?,'user',?,?)""",
                    (identifier(), meeting_id, turn_id, content, now()),
                )
            else:
                db.execute("UPDATE turns SET status='processing',error_code=NULL WHERE id=?", (turn_id,))
        return self.turn(turn_id)

    def messages(self, conversation_id, meeting_id=None, boundary=None):
        query = """SELECT m.*,t.status AS turn_status FROM messages m
            JOIN meetings s ON s.id=m.meeting_id JOIN turns t ON t.id=m.turn_id
            WHERE s.conversation_id=?"""
        args = [conversation_id]
        if meeting_id:
            query += " AND m.meeting_id=?"
            args.append(meeting_id)
        if boundary is not None:
            query += " AND m.seq<=?"
            args.append(boundary)
        with self.connect() as db:
            return [dict(row) for row in db.execute(query + " ORDER BY m.seq", args)]

    def disclosures(self, conversation_id, meeting_id):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT fact_id,message_id FROM disclosures WHERE conversation_id=? AND meeting_id=?",
                    (conversation_id, meeting_id),
                )
            ]

    def disclosure_quotes(self, conversation_id, fact_ids):
        """First and latest accepted wording for requested facts, with no review notes."""
        if not fact_ids:
            return {}
        quotes = {}
        with self.connect() as db:
            rows = db.execute(
                """SELECT d.fact_id, m.content, e.data_json FROM disclosures d
                   JOIN messages m ON m.id=d.message_id AND m.role='assistant'
                   JOIN events e ON e.turn_id=m.turn_id AND e.kind='observed_reply'
                   WHERE d.conversation_id=? AND e.conversation_id=d.conversation_id
                   ORDER BY m.seq""",
                (conversation_id,),
            )
            for fact_id, reply, data in rows:
                if fact_id not in fact_ids:
                    continue
                for item in json.loads(data).get("disclosures", []):
                    quote = item["reply_quote"]
                    if item["fact_id"] == fact_id and quote and quote in reply:
                        first = quotes.setdefault(fact_id, [quote])[0]
                        quotes[fact_id] = [first] if quote == first else [first, quote]
        return quotes

    def decision_changes(self, conversation_id, meeting_id):
        """Read accepted changes in order without exposing the reviewer's private notes."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT data_json FROM events WHERE conversation_id=? AND meeting_id=? "
                "AND kind='observed_reply' ORDER BY revision",
                (conversation_id, meeting_id),
            )
            return [
                {"action": review["stance_action"], "position": review["stance"]}
                for row in rows
                if (review := json.loads(row["data_json"]))["stance_action"] in {"move", "reconsider"}
            ]

    def protected_messages(self, meeting_id):
        with self.connect() as db:
            rows = db.execute(
                "SELECT evidence_json FROM events WHERE meeting_id=? AND kind='protected_redirect'",
                (meeting_id,),
            )
            return {ref for row in rows for ref in json.loads(row[0])}

    def diagnose(self, meeting_id, turn_id, stage, error, category=None):
        # Record the source of a failed check, never a provider body, draft, or
        # generated feedback. Only literal exception strings in engine code are safe.
        frame = error.__traceback__
        while frame and frame.tb_next:
            frame = frame.tb_next
        detail = type(error).__name__
        check = stage
        if frame and frame.tb_frame.f_globals.get("__name__", "").startswith("simi."):
            code = frame.tb_frame.f_code
            check = f"{code.co_name}:{frame.tb_lineno}"
            if type(error) is ValueError and str(error) in code.co_consts:
                detail = str(error)
        if category:
            detail += f" ({category})"
        try:
            with self.connect() as db:
                db.execute(
                    "INSERT INTO diagnostics VALUES (?,?,?,?,?,?)",
                    (meeting_id, turn_id, stage, check, detail, now()),
                )
        except sqlite3.Error:
            # Failure to write diagnostics must not replace the original failure.
            pass

    def reply(self, turn_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT content FROM messages WHERE turn_id=? AND role='assistant'", (turn_id,)
            ).fetchone()
        return row[0] if row else None

    def fail_turn(self, turn_id, error_code):
        with self.connect() as db:
            db.execute(
                "UPDATE turns SET status='failed',error_code=? WHERE id=? AND status='processing'",
                (error_code, turn_id),
            )

    def selected_passages(self, message_id, digest):
        with self.connect() as db:
            row = db.execute(
                "SELECT selected_json FROM passage_cache WHERE message_id=? AND page_hash=?",
                (message_id, digest),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def save_passages(self, message_id, digest, selected):
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO passage_cache VALUES(?,?,?)", (message_id, digest, encode(selected))
            )

    def request_focus(self, turn_id):
        with self.connect() as db:
            db.execute(
                "UPDATE turns SET status='abandoned', error_code='FocusNeeded' WHERE id=? AND status='processing'",
                (turn_id,),
            )

    def commit_turn(self, conversation_id, turn_id, reply, state, events, disclosures, reply_id=None):
        reply_id = reply_id or identifier()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            turn = db.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
            revision = db.execute(
                "SELECT revision FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()[0]
            if turn["status"] != "processing" or turn["revision"] != revision:
                raise ValueError("Stale turn cannot overwrite newer state.")
            meeting_id = turn["meeting_id"]
            db.execute(
                """INSERT INTO messages (id,meeting_id,turn_id,role,content,created_at)
                       VALUES (?,?,?,'assistant',?,?)""",
                (reply_id, meeting_id, turn_id, reply, now()),
            )
            db.execute(
                "UPDATE conversations SET revision=revision+1,state_json=? WHERE id=?",
                (encode(state), conversation_id),
            )
            for event in events:
                evidence = [reply_id if x == "$reply" else x for x in event["evidence_ids"]]
                db.execute(
                    "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        identifier(),
                        conversation_id,
                        meeting_id,
                        turn_id,
                        revision + 1,
                        event["kind"],
                        encode(event["data"]),
                        encode(evidence),
                        now(),
                    ),
                )
            for fact_id in disclosures:
                db.execute(
                    "INSERT INTO disclosures VALUES (?,?,?,?)",
                    (conversation_id, fact_id, reply_id, meeting_id),
                )
            db.execute(
                "UPDATE turns SET status='completed',completed_at=?,error_code=NULL WHERE id=?",
                (now(), turn_id),
            )
        return reply

    def end_meeting(self, conversation_id, meeting_id, allow_unanswered=False):
        meeting = self.meeting(meeting_id)
        if meeting["conversation_id"] != conversation_id:
            raise ValueError("Meeting does not belong to this conversation.")
        if meeting["status"] == "ended":
            return meeting
        pending = self.pending_turn(meeting_id)
        if pending and not allow_unanswered:
            raise ValueError("Retry the unanswered message or explicitly end with it unanswered.")
        state = self.conversation(conversation_id)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if pending:
                db.execute("UPDATE turns SET status='abandoned' WHERE id=?", (pending["id"],))
            boundary = db.execute(
                "SELECT coalesce(max(seq),0) FROM messages WHERE meeting_id=?", (meeting_id,)
            ).fetchone()[0]
            checkpoint = {
                "revision": state["revision"],
                "state": state["state"],
                "unanswered_turn_id": pending["id"] if pending else None,
                "character_version": state["character_version"],
            }
            db.execute(
                """UPDATE meetings SET status='ended',ended_at=?,boundary=?,checkpoint_json=?,
                       record_status='pending' WHERE id=?""",
                (now(), boundary, encode(checkpoint), meeting_id),
            )
        return self.meeting(meeting_id)

    def save_record(self, meeting_id, record):
        with self.connect() as db:
            db.execute(
                "UPDATE meetings SET record_status='ready',record_json=? WHERE id=? AND status='ended'",
                (record.model_dump_json(), meeting_id),
            )

    def fail_record(self, meeting_id):
        with self.connect() as db:
            db.execute(
                "UPDATE meetings SET record_status='failed' WHERE id=? AND record_status!='ready'",
                (meeting_id,),
            )
