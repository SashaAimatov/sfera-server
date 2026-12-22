import hashlib
import json
import os
import secrets
import smtplib
import sqlite3
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config import DB_PATH, SMTP_FROM, SMTP_HOST, SMTP_PASS, SMTP_PORT, SMTP_USER

PBKDF2_ITERATIONS = 600_000

MAIL_PROVIDER = os.getenv("MAIL_PROVIDER", "auto").strip().lower()  # auto | apps_script | brevo | resend | smtp
APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL", "").strip()
APPS_SCRIPT_TOKEN = os.getenv("APPS_SCRIPT_TOKEN", "").strip()
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
MAIL_FROM_NAME = os.getenv("MAIL_FROM_NAME", "SFERA").strip()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        p = stored.split("$")
        if len(p) == 3:
            salt, h = p[0], p[1]
            it = 100_000
        elif len(p) == 4 and p[0] == "pbkdf2_sha256":
            it = int(p[1])
            salt, h = p[2], p[3]
        else:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), it)
        return secrets.compare_digest(dk.hex(), h)
    except Exception:
        return False


def smtp_configured() -> bool:
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASS)


def _sender_email() -> str:
    return (SMTP_FROM or SMTP_USER or "").strip()


def _send_via_apps_script(to_email: str, subject: str, text: str) -> bool:
    if not APPS_SCRIPT_URL:
        return False

    payload = {
        "to": to_email,
        "subject": subject,
        "text": text,
    }
    if APPS_SCRIPT_TOKEN:
        payload["token"] = APPS_SCRIPT_TOKEN

    req = Request(
        APPS_SCRIPT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not (200 <= resp.status < 300):
                print(f"[MAIL] Apps Script HTTP {resp.status}: {raw}")
                return False
            try:
                data = json.loads(raw) if raw else {}
                if isinstance(data, dict) and data.get("ok") is False:
                    print(f"[MAIL] Apps Script error: {data}")
                    return False
            except Exception:
                pass
            return True
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[MAIL] Apps Script HTTP {e.code}: {body}")
        return False
    except (URLError, Exception) as e:
        print(f"[MAIL] Apps Script error: {e}")
        return False


def _send_via_brevo(to_email: str, subject: str, text: str) -> bool:
    if not BREVO_API_KEY:
        return False
    sender = _sender_email()
    if not sender:
        print("[MAIL] Brevo: не задан SMTP_FROM или SMTP_USER")
        return False

    payload = {
        "sender": {"name": MAIL_FROM_NAME or "SFERA", "email": sender},
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": text,
    }
    req = Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": BREVO_API_KEY,
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=15) as resp:
            return 200 <= resp.status < 300
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[MAIL] Brevo HTTP {e.code}: {body}")
        return False
    except (URLError, Exception) as e:
        print(f"[MAIL] Brevo error: {e}")
        return False


def _send_via_resend(to_email: str, subject: str, text: str) -> bool:
    if not RESEND_API_KEY:
        return False
    sender = _sender_email()
    if not sender:
        print("[MAIL] Resend: не задан SMTP_FROM или SMTP_USER")
        return False

    payload = {
        "from": f"{MAIL_FROM_NAME or 'SFERA'} <{sender}>",
        "to": [to_email],
        "subject": subject,
        "text": text,
    }
    req = Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=15) as resp:
            return 200 <= resp.status < 300
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[MAIL] Resend HTTP {e.code}: {body}")
        return False
    except (URLError, Exception) as e:
        print(f"[MAIL] Resend error: {e}")
        return False


def _send_via_smtp(to_email: str, subject: str, text: str) -> bool:
    if not smtp_configured():
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM or SMTP_USER
    msg["To"] = to_email
    msg.set_content(text)
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15) as s:
                s.login(SMTP_USER, SMTP_PASS)
                s.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as s:
                s.starttls()
                s.login(SMTP_USER, SMTP_PASS)
                s.send_message(msg)
        return True
    except Exception as e:
        print("[SMTP]", e)
        return False


def send_verification_email(to_email: str, code: str) -> bool:
    subject = f"SFERA — код: {code}"
    text = f"Ваш код подтверждения SFERA 2.0: {code}\nДействует 15 минут."

    if MAIL_PROVIDER == "apps_script":
        return _send_via_apps_script(to_email, subject, text)
    if MAIL_PROVIDER == "brevo":
        return _send_via_brevo(to_email, subject, text)
    if MAIL_PROVIDER == "resend":
        return _send_via_resend(to_email, subject, text)
    if MAIL_PROVIDER == "smtp":
        return _send_via_smtp(to_email, subject, text)

    if APPS_SCRIPT_URL:
        return _send_via_apps_script(to_email, subject, text)
    if BREVO_API_KEY:
        return _send_via_brevo(to_email, subject, text)
    if RESEND_API_KEY:
        return _send_via_resend(to_email, subject, text)
    if smtp_configured():
        return _send_via_smtp(to_email, subject, text)
    return False


def create_notification(conn, recipient_id, actor_id, notif_type, text, ref_id=0):
    if recipient_id == actor_id:
        return
    conn.execute(
        "INSERT INTO notifications (user_id, actor_id, type, text, ref_id, is_read, created_at) VALUES (?,?,?,?,?,0,?)",
        (recipient_id, actor_id, notif_type, text, ref_id, now_iso()),
    )


def _col(cur, table, col):
    return any(r["name"] == col for r in cur.execute(f"PRAGMA table_info({table})").fetchall())


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.executescript(
        """
    CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, display_name TEXT NOT NULL, first_name TEXT DEFAULT '', last_name TEXT DEFAULT '', birth_date TEXT DEFAULT '', bio TEXT DEFAULT '', avatar_color TEXT DEFAULT '#47765A', avatar_url TEXT DEFAULT '', banner_style TEXT DEFAULT 'linear-gradient(135deg, #47765A 0%, #91B69A 55%, #E1EADF 100%)', banner_url TEXT DEFAULT '', accent_color TEXT DEFAULT '#47765A', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS email_codes (email TEXT PRIMARY KEY, code TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, content TEXT DEFAULT '', media_url TEXT, media_type TEXT, created_at TEXT NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS reactions (user_id INTEGER NOT NULL, post_id INTEGER NOT NULL, value INTEGER NOT NULL CHECK(value IN (1,-1)), PRIMARY KEY (user_id, post_id), FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE, FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL, user_id INTEGER NOT NULL, content TEXT DEFAULT '', media_url TEXT, media_type TEXT, created_at TEXT NOT NULL, FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS follows (follower_id INTEGER NOT NULL, following_id INTEGER NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (follower_id, following_id), FOREIGN KEY (follower_id) REFERENCES users(id) ON DELETE CASCADE, FOREIGN KEY (following_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, is_group INTEGER NOT NULL DEFAULT 0, creator_id INTEGER NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY (creator_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS chat_members (chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role TEXT NOT NULL DEFAULT 'member', PRIMARY KEY (chat_id, user_id), FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, sender_id INTEGER NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE, FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, actor_id INTEGER NOT NULL, type TEXT NOT NULL, text TEXT NOT NULL, ref_id INTEGER DEFAULT 0, is_read INTEGER DEFAULT 0, created_at TEXT NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE, FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS push_subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, endpoint TEXT UNIQUE NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
    """
    )
    for c in ("first_name", "last_name", "birth_date"):
        if not _col(cur, "users", c):
            cur.execute(f"ALTER TABLE users ADD COLUMN {c} TEXT DEFAULT ''")
    cur.executescript(
        """
    CREATE INDEX IF NOT EXISTS idx_posts_user ON posts(user_id);
    CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id);
    CREATE INDEX IF NOT EXISTS idx_reactions_post ON reactions(post_id);
    CREATE INDEX IF NOT EXISTS idx_follows_following ON follows(following_id);
    CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, id);
    CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);
    CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
    CREATE INDEX IF NOT EXISTS idx_chat_members_user ON chat_members(user_id);
    """
    )
    cur.execute(
        "INSERT INTO schema_meta (key,value) VALUES('version','2.0') ON CONFLICT(key) DO UPDATE SET value='2.0'"
    )
    conn.commit()
    conn.close()
