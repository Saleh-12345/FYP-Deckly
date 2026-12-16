"""Users, sessions and each user's saved decks. SQLite only (built into Python)."""
import hashlib, hmac, json, os, secrets, sqlite3, time, uuid
from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "app.db"
UPLOAD_DIR = ROOT / "data" / "uploads"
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
        CREATE TABLE IF NOT EXISTS runs(
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, filename TEXT,
            file_path TEXT, approach TEXT, result TEXT, created REAL);
        CREATE INDEX IF NOT EXISTS runs_by_user ON runs(user_id, created);
        """)
        c.commit()


def _hash(pw, salt=None):
    salt = salt or os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + ":" + h.hex()


def _check(pw, stored):
    try:
        salt, _ = stored.split(":")
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(_hash(pw, bytes.fromhex(salt)), stored)


def _public(row):
    return {"id": row["id"], "email": row["email"], "name": row["name"] or row["email"].split("@")[0]}


def register(email, password, name=""):
    with closing(_db()) as c:
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise ValueError("An account with this email already exists. Sign in instead.")
        cur = c.execute("INSERT INTO users(email,pw_hash,name,created) VALUES(?,?,?,?)",
                        (email, _hash(password), name, time.time()))
        c.commit()
        return _public(c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone())


def login(email, password):
    with closing(_db()) as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not row or not _check(password, row["pw_hash"]):
        raise ValueError("Wrong email or password.")
    return _public(row)


def google_user(email, name=""):
    """Find or create the account for a verified Google email."""
    with closing(_db()) as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not row:
            cur = c.execute("INSERT INTO users(email,pw_hash,name,created) VALUES(?,?,?,?)",
                            (email, None, name, time.time()))
            c.commit()
            row = c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
        return _public(row)


def new_session(user_id):
    token = secrets.token_urlsafe(32)
    with closing(_db()) as c:
        c.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (token, user_id, time.time() + SESSION_SECONDS))
        c.commit()
    return token


def user_from_token(token):
    if not token:
        return None
    with closing(_db()) as c:
        row = c.execute("""SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
                           WHERE s.token=? AND s.expires > ?""", (token, time.time())).fetchone()
    return _public(row) if row else None


def end_session(token):
    with closing(_db()) as c:
        c.execute("DELETE FROM sessions WHERE token=?", (token,))
        c.commit()


# ---- each user's decks: every query is filtered by user_id ----

def save_run(user_id, filename, data, approach, result):
    run_id = uuid.uuid4().hex[:12]
    folder = UPLOAD_DIR / str(user_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (run_id + Path(filename).suffix.lower())
    path.write_bytes(data)
    with closing(_db()) as c:
        c.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                  (run_id, user_id, filename, str(path), approach, json.dumps(result), time.time()))
        c.commit()
    return run_id


def list_runs(user_id):
    with closing(_db()) as c:
        rows = c.execute("SELECT id,filename,approach,created FROM runs WHERE user_id=? ORDER BY created DESC",
                         (user_id,)).fetchall()
    return [{"id": r["id"], "filename": r["filename"], "approach": r["approach"],
             "transformed_at": datetime.fromtimestamp(r["created"], timezone.utc).isoformat()} for r in rows]


def get_run(user_id, run_id):
    with closing(_db()) as c:
        r = c.execute("SELECT * FROM runs WHERE id=? AND user_id=?", (run_id, user_id)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "filename": r["filename"], "file_path": r["file_path"],
            "approach": r["approach"], "created": r["created"], "result": json.loads(r["result"])}


def delete_run(user_id, run_id):
    run = get_run(user_id, run_id)
    if not run:
        return False
    Path(run["file_path"]).unlink(missing_ok=True)
    with closing(_db()) as c:
        c.execute("DELETE FROM runs WHERE id=? AND user_id=?", (run_id, user_id))
        c.commit()
    return True