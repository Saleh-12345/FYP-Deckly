"""Users, sessions and each user's saved decks. SQLite only (built into Python)."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "app.db"
SESSION_SECONDS = 14 * 24 * 3600


def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init():
    with closing(_db()) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL,
            pw_hash TEXT, name TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS sessions(
            token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL);
        """)
        c.commit()


def _hash(password, salt=None):
    salt = salt or os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + ":" + h.hex()


def _check(password, stored):
    try:
        salt, _ = stored.split(":")
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(_hash(password, bytes.fromhex(salt)), stored)


def _public(row):
    return {"id": row["id"], "email": row["email"], "name": row["name"] or row["email"].split("@")[0]}


def register(email, password, name=""):
    with closing(_db()) as c:
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise ValueError("An account with this email already exists. Sign in instead.")
        cur = c.execute(
            "INSERT INTO users(email,pw_hash,name,created) VALUES(?,?,?,?)",
            (email, _hash(password), name, time.time()),
        )
        c.commit()
        return _public(c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone())


def login(email, password):
    with closing(_db()) as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not row or not _check(password, row["pw_hash"]):
        raise ValueError("Wrong email or password.")
    return _public(row)


def google_user(email, name=""):
    with closing(_db()) as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not row:
            cur = c.execute(
                "INSERT INTO users(email,pw_hash,name,created) VALUES(?,?,?,?)",
                (email, None, name, time.time()),
            )
            c.commit()
            row = c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
        return _public(row)


def new_session(user_id):
    token = secrets.token_urlsafe(32)
    with closing(_db()) as c:
        c.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
        c.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (token, user_id, time.time() + SESSION_SECONDS),
        )
        c.commit()
    return token


def user_from_token(token):
    if not token:
        return None
    with closing(_db()) as c:
        row = c.execute(
            """SELECT users.id, users.email, users.name
               FROM sessions JOIN users ON users.id = sessions.user_id
               WHERE sessions.token=? AND sessions.expires>?""",
            (token, time.time()),
        ).fetchone()
    return _public(row) if row else None


def end_session(token):
    if not token:
        return
    with closing(_db()) as c:
        c.execute("DELETE FROM sessions WHERE token=?", (token,))
        c.commit()
