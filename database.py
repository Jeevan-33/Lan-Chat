"""
LINKUP storage: a small SQLite database for users, messages, file details and
reactions. The files themselves are kept in the uploads/ folder; the database
only remembers their names and sizes.

All queries use "?" placeholders, so text typed by users can never change the
SQL itself (no SQL injection).
"""

import sqlite3
import time
from contextlib import contextmanager

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username   TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    avatar     TEXT    NOT NULL DEFAULT 'violet',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    original_filename TEXT    NOT NULL,
    stored_filename   TEXT    NOT NULL UNIQUE,
    file_size         INTEGER NOT NULL,
    file_type         TEXT    NOT NULL,
    uploaded_by       TEXT    NOT NULL,
    uploaded_at       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    username     TEXT    NOT NULL,
    message      TEXT    NOT NULL,
    timestamp    INTEGER NOT NULL,
    message_type TEXT    NOT NULL DEFAULT 'text',   -- 'text' or 'file'
    reply_to     INTEGER REFERENCES messages(id),
    file_id      INTEGER REFERENCES files(id)       -- set when message_type = 'file'
);

CREATE TABLE IF NOT EXISTS reactions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id),
    username   TEXT    NOT NULL,
    emoji      TEXT    NOT NULL,
    UNIQUE (message_id, username, emoji)
);
"""

# Every message query returns the same columns, joined with the attached file
# (if any) and the message being replied to (if any).
MESSAGE_QUERY = """
SELECT m.id, m.username, m.message, m.timestamp, m.message_type, m.reply_to,
       u.avatar AS avatar,
       f.id AS file_id, f.original_filename, f.stored_filename, f.file_size,
       f.file_type, f.uploaded_by, f.uploaded_at,
       r.username AS reply_username, r.message AS reply_message,
       rf.original_filename AS reply_filename
FROM messages m
LEFT JOIN users u     ON u.username = m.username
LEFT JOIN files f     ON f.id = m.file_id
LEFT JOIN messages r  ON r.id = m.reply_to
LEFT JOIN files rf    ON rf.id = r.file_id
"""


def now_ms():
    """Current time in milliseconds since 1970 (the browser converts it to local time)."""
    return int(time.time() * 1000)


@contextmanager
def connect():
    """Open a connection, commit if everything worked, and always close it."""
    connection = sqlite3.connect(config.DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:        # commits on success, rolls back on error
            yield connection
    finally:
        connection.close()


def init_db():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA)
        # Databases made by an earlier version have no "avatar" column yet.
        if not any(row["name"] == "avatar" for row in db.execute("PRAGMA table_info(users)")):
            db.execute("ALTER TABLE users ADD COLUMN avatar TEXT NOT NULL DEFAULT 'violet'")


def reset_chat():
    """Start with an empty chat: remove messages, reactions and file records."""
    with connect() as db:
        db.execute("DELETE FROM reactions")
        db.execute("DELETE FROM messages")
        db.execute("DELETE FROM files")


def like_pattern(text):
    """Turn a search word into a LIKE pattern, treating % and _ as normal letters."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# --- Users ------------------------------------------------------------------
def save_user(username, avatar):
    """Remember a name the first time it is used; later joins update the avatar."""
    with connect() as db:
        db.execute(
            "INSERT INTO users (username, avatar, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(username) DO UPDATE SET avatar = excluded.avatar",
            (username, avatar, now_ms()),
        )


# --- Files ------------------------------------------------------------------
def file_to_dict(row):
    """Public description of a file. The server-side filename is never sent to browsers."""
    file_id = row["file_id"]
    name = row["original_filename"]
    available = (config.UPLOAD_DIR / row["stored_filename"]).is_file()
    return {
        "id": file_id,
        "name": name,
        "size": row["file_size"],
        "category": row["file_type"],
        "extension": name.rsplit(".", 1)[-1].lower(),
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": row["uploaded_at"],
        "available": available,
        "download_url": f"/files/{file_id}/download",
        "preview_url": f"/files/{file_id}/preview" if row["file_type"] == "image" else None,
    }


def add_file_message(original_name, stored_name, size, category, username, reply_to=None):
    """Save the file details and the chat message that announces it, in one transaction."""
    timestamp = now_ms()
    with connect() as db:
        file_id = db.execute(
            "INSERT INTO files (original_filename, stored_filename, file_size, file_type, "
            "uploaded_by, uploaded_at) VALUES (?, ?, ?, ?, ?, ?)",
            (original_name, stored_name, size, category, username, timestamp),
        ).lastrowid
        message_id = db.execute(
            "INSERT INTO messages (username, message, timestamp, message_type, reply_to, file_id) "
            "VALUES (?, '', ?, 'file', ?, ?)",
            (username, timestamp, reply_to, file_id),
        ).lastrowid
    return get_message(message_id)


def get_file_record(file_id):
    """Internal use only: includes stored_filename."""
    with connect() as db:
        return db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()


def list_files(search="", category="", limit=config.FILE_LIST_LIMIT):
    query = (
        "SELECT f.id AS file_id, f.original_filename, f.stored_filename, f.file_size, "
        "f.file_type, f.uploaded_by, f.uploaded_at, m.id AS message_id "
        "FROM files f LEFT JOIN messages m ON m.file_id = f.id"
    )
    conditions, values = [], []
    if search:
        conditions.append("f.original_filename LIKE ? ESCAPE '\\'")
        values.append(like_pattern(search))
    if category:
        conditions.append("f.file_type = ?")
        values.append(category)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY f.id DESC LIMIT ?"
    values.append(limit)
    with connect() as db:
        rows = db.execute(query, values).fetchall()
    return [dict(file_to_dict(row), message_id=row["message_id"]) for row in rows]


# --- Messages ---------------------------------------------------------------
def reactions_for(db, message_ids):
    """{message_id: {emoji: [usernames]}} for the given messages."""
    if not message_ids:
        return {}
    placeholders = ",".join("?" * len(message_ids))
    rows = db.execute(
        f"SELECT message_id, emoji, username FROM reactions "
        f"WHERE message_id IN ({placeholders}) ORDER BY id",
        message_ids,
    )
    result = {}
    for row in rows:
        result.setdefault(row["message_id"], {}).setdefault(row["emoji"], []).append(row["username"])
    return result


def rows_to_messages(db, rows):
    reactions = reactions_for(db, [row["id"] for row in rows])
    messages = []
    for row in rows:
        reply = None
        if row["reply_to"] and row["reply_username"]:
            preview = row["reply_filename"] or row["reply_message"]
            reply = {"id": row["reply_to"], "username": row["reply_username"],
                     "preview": preview[:120]}
        messages.append({
            "id": row["id"],
            "username": row["username"],
            "avatar": row["avatar"] or config.DEFAULT_AVATAR,
            "message": row["message"],
            "timestamp": row["timestamp"],
            "type": row["message_type"],
            "reply_to": reply,
            "file": file_to_dict(row) if row["file_id"] else None,
            "reactions": reactions.get(row["id"], {}),
        })
    return messages


def add_message(username, text, reply_to=None):
    with connect() as db:
        message_id = db.execute(
            "INSERT INTO messages (username, message, timestamp, message_type, reply_to) "
            "VALUES (?, ?, ?, 'text', ?)",
            (username, text, now_ms(), reply_to),
        ).lastrowid
    return get_message(message_id)


def get_message(message_id):
    with connect() as db:
        rows = db.execute(MESSAGE_QUERY + " WHERE m.id = ?", (message_id,)).fetchall()
        found = rows_to_messages(db, rows)
    return found[0] if found else None


def get_messages(before_id=None, limit=config.HISTORY_LIMIT):
    """The newest `limit` messages (optionally older than before_id), oldest first."""
    query, values = MESSAGE_QUERY, []
    if before_id:
        query += " WHERE m.id < ?"
        values.append(before_id)
    query += " ORDER BY m.id DESC LIMIT ?"
    values.append(limit)
    with connect() as db:
        rows = db.execute(query, values).fetchall()
        return rows_to_messages(db, rows[::-1])


def search_messages(word, limit=config.SEARCH_LIMIT):
    """Newest matches first. Matches message text or attached file names."""
    pattern = like_pattern(word)
    query = (MESSAGE_QUERY + " WHERE m.message LIKE ? ESCAPE '\\' "
             "OR f.original_filename LIKE ? ESCAPE '\\' ORDER BY m.id DESC LIMIT ?")
    with connect() as db:
        rows = db.execute(query, (pattern, pattern, limit)).fetchall()
        return rows_to_messages(db, rows)


# --- Reactions --------------------------------------------------------------
def toggle_reaction(message_id, username, emoji):
    """Add the reaction, or remove it if this user already gave it. Returns the new totals."""
    with connect() as db:
        removed = db.execute(
            "DELETE FROM reactions WHERE message_id = ? AND username = ? AND emoji = ?",
            (message_id, username, emoji),
        ).rowcount
        if not removed:
            db.execute(
                "INSERT INTO reactions (message_id, username, emoji) VALUES (?, ?, ?)",
                (message_id, username, emoji),
            )
        return reactions_for(db, [message_id]).get(message_id, {})
