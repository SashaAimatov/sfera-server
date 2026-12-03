import random
import secrets
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException

from database import get_db, hash_password, now_iso, send_verification_email, verify_password
from models import ChangePasswordReq, LoginReq, PushSubscribeReq, RegisterReq, SendCodeReq, UpdateProfileReq
from security import require_user, user_public_dict

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/register/send-code")
def send_register_code(req: SendCodeReq):
    uname = req.username.strip().lstrip("@").lower()
    email = req.email.strip().lower()
    if len(uname) < 3 or len(uname) > 24:
        raise HTTPException(status_code=400, detail="Юзернейм должен быть от 3 до 24 символов")
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="Укажите корректный email")

    conn = get_db()
    if conn.execute("SELECT 1 FROM users WHERE username = ? OR email = ?", (uname, email)).fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail="Юзернейм или email уже заняты")

    code = f"{random.randint(100000, 999999)}"
    conn.execute(
        "INSERT OR REPLACE INTO email_codes (email, code, created_at) VALUES (?, ?, ?)",
        (email, code, now_iso()),
    )
    conn.commit()
    conn.close()

    if send_verification_email(email, code):
        return {"status": "ok", "sent_to_email": True, "message": "Код отправлен на вашу почту"}
    return {
        "status": "ok",
        "sent_to_email": False,
        "dev_code": code,
        "message": f"SMTP не настроен на сервере. Ваш код: {code}",
    }


@router.post("/register")
def register(req: RegisterReq):
    uname = req.username.strip().lstrip("@").lower()
    email = req.email.strip().lower()
    code = req.code.strip()
    dname = (req.display_name or uname).strip()

    if len(uname) < 3 or len(uname) > 24:
        raise HTTPException(status_code=400, detail="Юзернейм должен быть от 3 до 24 символов")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Пароль должен быть не короче 6 символов")

    conn = get_db()
    code_row = conn.execute("SELECT code, created_at FROM email_codes WHERE email = ?", (email,)).fetchone()
    if not code_row or code_row["code"] != code:
        conn.close()
        raise HTTPException(status_code=400, detail="Неверный код подтверждения почты")

    try:
        created = datetime.fromisoformat(code_row["created_at"])
        if (datetime.now(timezone.utc) - created).total_seconds() > 900:
            conn.close()
            raise HTTPException(status_code=400, detail="Срок действия кода истёк, запросите новый")
    except ValueError:
        pass

    if conn.execute("SELECT 1 FROM users WHERE username = ? OR email = ?", (uname, email)).fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail="Юзернейм или email уже заняты")

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (username, email, password_hash, display_name, created_at) VALUES (?, ?, ?, ?, ?)",
        (uname, email, hash_password(req.password), dname, now_iso()),
    )
    uid = cur.lastrowid
    cur.execute("DELETE FROM email_codes WHERE email = ?", (email,))
    token = secrets.token_urlsafe(32)
    cur.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, uid, now_iso()))
    conn.commit()
    u = dict(cur.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
    pub = user_public_dict(conn, u, uid)
    conn.close()
    return {"token": token, "user": pub}


@router.post("/login")
def login(req: LoginReq):
    ident = req.login.strip().lstrip("@").lower()
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE username = ? OR email = ?", (ident, ident)).fetchone()
    if not row or not verify_password(req.password, row["password_hash"]):
        conn.close()
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")

    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, row["id"], now_iso()))
    conn.commit()
    pub = user_public_dict(conn, dict(row), row["id"])
    conn.close()
    return {"token": token, "user": pub}


@router.post("/logout")
def logout(authorization: Optional[str] = Header(default=None)):
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1].strip()
        conn = get_db()
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        conn.close()
    return {"status": "ok"}


@router.get("/me")
def get_me(user=Depends(require_user)):
    conn = get_db()
    pub = user_public_dict(conn, user, user["id"])
    conn.close()
    return {"user": pub}


@router.patch("/me")
def update_me(req: UpdateProfileReq, user=Depends(require_user)):
    conn = get_db()
    conn.execute(
        '''
        UPDATE users
        SET display_name = ?,
            bio = ?,
            avatar_color = COALESCE(?, avatar_color),
            avatar_url = COALESCE(?, avatar_url),
            banner_style = COALESCE(?, banner_style),
            banner_url = COALESCE(?, banner_url),
            accent_color = COALESCE(?, accent_color)
        WHERE id = ?
        ''',
        (
            req.display_name.strip()[:50],
            (req.bio or "").strip()[:200],
            req.avatar_color,
            req.avatar_url,
            req.banner_style,
            req.banner_url,
            req.accent_color,
            user["id"],
        ),
    )
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())
    pub = user_public_dict(conn, updated, user["id"])
    conn.close()
    return {"user": pub}


@router.post("/me/password")
def change_password(req: ChangePasswordReq, user=Depends(require_user)):
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="Новый пароль должен быть не короче 6 символов")
    if not verify_password(req.old_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Неверный текущий пароль")

    conn = get_db()
    conn.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (hash_password(req.new_password), user["id"]),
    )
    conn.commit()
    conn.close()
    return {"status": "ok"}


@router.post("/push/subscribe")
def subscribe_push(req: PushSubscribeReq, user=Depends(require_user)):
    conn = get_db()
    conn.execute(
        '''
        INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(endpoint) DO UPDATE SET
            user_id = excluded.user_id,
            p256dh = excluded.p256dh,
            auth = excluded.auth
        ''',
        (user["id"], req.endpoint, req.p256dh, req.auth, now_iso()),
    )
    conn.commit()
    conn.close()
    return {"subscribed": True}
