import hashlib
import json
import secrets
import smtplib
import sqlite3
from datetime import datetime, timezone
from email.message import EmailMessage

from config import BACKUP_FILE, DB_PATH, SMTP_FROM, SMTP_HOST, SMTP_PASS, SMTP_PORT, SMTP_USER


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hex_hash = stored.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
        return secrets.compare_digest(dk.hex(), hex_hash)
    except Exception:
        return False


def send_verification_email(to_email: str, code: str) -> bool:
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"SFERA — код подтверждения: {code}"
    msg["From"] = SMTP_FROM or SMTP_USER
    msg["To"] = to_email
    msg.set_content(f"Ваш код подтверждения регистрации в SFERA v1.0: {code}\nКод действует 15 минут.")
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=10) as server:
                server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
                server.starttls()
                server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)
        return True
    except Exception as exc:
        print(f"[Sfera SMTP] Ошибка отправки письма: {exc}")
        return False


def create_notification(conn, recipient_id: int, actor_id: int, notif_type: str, text: str, ref_id: int = 0):
    if recipient_id == actor_id:
        return
    conn.execute(
        "INSERT INTO notifications (user_id, actor_id, type, text, ref_id, is_read, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
        (recipient_id, actor_id, notif_type, text, ref_id, now_iso()),
    )


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.executescript(
        '''
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            bio TEXT DEFAULT '',
            avatar_color TEXT DEFAULT '#10B981',
            avatar_url TEXT DEFAULT '',
            banner_style TEXT DEFAULT 'linear-gradient(135deg, #10B981 0%, #38BDF8 55%, #8294FF 100%)',
            banner_url TEXT DEFAULT '',
            accent_color TEXT DEFAULT '#10B981',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS email_codes (
            email TEXT PRIMARY KEY,
            code TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            content TEXT DEFAULT '',
            media_url TEXT,
            media_type TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS reactions (
            user_id INTEGER NOT NULL,
            post_id INTEGER NOT NULL,
            value INTEGER NOT NULL CHECK (value IN (1, -1)),
            PRIMARY KEY (user_id, post_id),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            content TEXT DEFAULT '',
            media_url TEXT,
            media_type TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS follows (
            follower_id INTEGER NOT NULL,
            following_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (follower_id, following_id),
            FOREIGN KEY (follower_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (following_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS chats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            is_group INTEGER NOT NULL DEFAULT 0,
            creator_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (creator_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS chat_members (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'member',
            PRIMARY KEY (chat_id, user_id),
            FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE,
            FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            actor_id INTEGER NOT NULL,
            type TEXT NOT NULL,
            text TEXT NOT NULL,
            ref_id INTEGER DEFAULT 0,
            is_read INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            endpoint TEXT UNIQUE NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        '''
    )

    cur.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('version', '1.0') ON CONFLICT(key) DO UPDATE SET value = '1.0'"
    )

    post_count = cur.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    if post_count == 0 and BACKUP_FILE.exists():
        try:
            raw = json.loads(BACKUP_FILE.read_text(encoding="utf-8"))
            posts_data = raw.get("posts", raw) if isinstance(raw, dict) else raw
            if isinstance(posts_data, list):
                default_pw = hash_password("sfera12345")
                for item in reversed(posts_data):
                    uname = str(item.get("username", "")).strip().lower()
                    if not uname:
                        continue
                    dname = str(item.get("display_name") or uname).strip()
                    row = cur.execute("SELECT id FROM users WHERE username = ?", (uname,)).fetchone()
                    if not row:
                        cur.execute(
                            "INSERT INTO users (username, email, password_hash, display_name, created_at) VALUES (?, ?, ?, ?, ?)",
                            (uname, f"{uname}@sfera.local", default_pw, dname, now_iso()),
                        )
                        uid = cur.lastrowid
                    else:
                        uid = row["id"]

                    cur.execute(
                        "INSERT INTO posts (user_id, content, media_url, media_type, created_at) VALUES (?, ?, ?, ?, ?)",
                        (
                            uid,
                            str(item.get("content", "")),
                            item.get("media_url"),
                            item.get("media_type"),
                            str(item.get("created_at") or now_iso()),
                        ),
                    )
        except Exception as exc:
            print(f"[Sfera] Ошибка импорта posts_backup.json: {exc}")

    conn.commit()
    conn.close()
