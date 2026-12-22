import random, secrets
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException
from config import DEBUG
from database import (get_db, hash_password, now_iso, send_verification_email, smtp_configured, verify_password)
from models import (ChangePasswordReq, LoginReq, PushSubscribeReq, RegisterReq, SendCodeReq, UpdateProfileReq)
from security import require_user, user_public_dict

router = APIRouter(prefix="/api", tags=["auth"])
CODE_TTL = 900

@router.post("/register/send-code")
def send_code(req: SendCodeReq):
    uname = req.username.strip().lstrip("@").lower()
    email = req.email.strip().lower()
    if len(uname)<3 or len(uname)>24: raise HTTPException(400,"Юзернейм 3–24 символа")
    if "@" not in email or "." not in email: raise HTTPException(400,"Корректный email")
    if not smtp_configured(): raise HTTPException(503,"SMTP не настроен")
    conn=get_db()
    if conn.execute("SELECT 1 FROM users WHERE username=? OR email=?",(uname,email)).fetchone():
        conn.close(); raise HTTPException(400,"Юзернейм или email заняты")
    row=conn.execute("SELECT created_at FROM email_codes WHERE email=?",(email,)).fetchone()
    if row:
        try:
            c=datetime.fromisoformat(row["created_at"].replace("Z","+00:00"))
            if (datetime.now(timezone.utc)-c).total_seconds()<60:
                conn.close(); raise HTTPException(429,"Подождите минуту")
        except ValueError: pass
    code=f"{random.randint(100000,999999)}"
    conn.execute("INSERT OR REPLACE INTO email_codes (email,code,created_at) VALUES (?,?,?)",(email,code,now_iso()))
    conn.commit(); conn.close()
    if not send_verification_email(email,code): raise HTTPException(502,"Не удалось отправить письмо")
    r={"status":"ok","sent_to_email":True,"message":"Код отправлен на почту"}
    if DEBUG: r["dev_code"]=code
    return r

@router.post("/register")
def register(req: RegisterReq):
    uname=req.username.strip().lstrip("@").lower(); email=req.email.strip().lower()
    dname=(req.display_name or uname).strip()
    if len(uname)<3 or len(uname)>24: raise HTTPException(400,"Юзернейм 3–24 символа")
    if len(req.password)<6: raise HTTPException(400,"Пароль от 6 символов")
    conn=get_db()
    cr=conn.execute("SELECT code,created_at FROM email_codes WHERE email=?",(email,)).fetchone()
    if not cr or cr["code"]!=req.code.strip():
        conn.close(); raise HTTPException(400,"Неверный код")
    try:
        c=datetime.fromisoformat(cr["created_at"].replace("Z","+00:00"))
        if (datetime.now(timezone.utc)-c).total_seconds()>CODE_TTL:
            conn.close(); raise HTTPException(400,"Код истёк")
    except ValueError: pass
    if conn.execute("SELECT 1 FROM users WHERE username=? OR email=?",(uname,email)).fetchone():
        conn.close(); raise HTTPException(400,"Юзернейм или email заняты")
    cur=conn.cursor()
    try:
        cur.execute("INSERT INTO users (username,email,password_hash,display_name,first_name,created_at) VALUES (?,?,?,?,?,?)",
                    (uname,email,hash_password(req.password),dname,dname,now_iso()))
    except Exception:
        conn.close(); raise HTTPException(400,"Юзернейм или email заняты")
    uid=cur.lastrowid
    cur.execute("DELETE FROM email_codes WHERE email=?",(email,))
    token=secrets.token_urlsafe(32)
    cur.execute("INSERT INTO sessions (token,user_id,created_at) VALUES (?,?,?)",(token,uid,now_iso()))
    conn.commit()
    u=dict(cur.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone())
    pub=user_public_dict(conn,u,uid); conn.close()
    return {"token":token,"user":pub}

@router.post("/login")
def login(req: LoginReq):
    ident=req.login.strip().lstrip("@").lower(); conn=get_db()
    row=conn.execute("SELECT * FROM users WHERE username=? OR email=?",(ident,ident)).fetchone()
    if not row or not verify_password(req.password,row["password_hash"]):
        conn.close(); raise HTTPException(401,"Неверный логин или пароль")
    token=secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token,user_id,created_at) VALUES (?,?,?)",(token,row["id"],now_iso()))
    conn.commit(); pub=user_public_dict(conn,dict(row),row["id"]); conn.close()
    return {"token":token,"user":pub}

@router.post("/logout")
def logout(authorization: Optional[str]=Header(default=None)):
    if authorization and authorization.startswith("Bearer "):
        token=authorization.split(" ",1)[1].strip(); conn=get_db()
        conn.execute("DELETE FROM sessions WHERE token=?",(token,)); conn.commit(); conn.close()
    return {"status":"ok"}

@router.get("/me")
def get_me(user=Depends(require_user)):
    conn=get_db(); pub=user_public_dict(conn,user,user["id"]); conn.close(); return {"user":pub}

@router.patch("/me")
def update_me(req: UpdateProfileReq, user=Depends(require_user)):
    conn=get_db()
    dn=(req.display_name or "").strip()[:50]
    fn=(req.first_name or "").strip()[:30]; ln=(req.last_name or "").strip()[:30]
    if not dn and (fn or ln): dn=f"{fn} {ln}".strip()
    if not dn: dn=user["display_name"] or user["username"]
    conn.execute("""UPDATE users SET display_name=?, first_name=COALESCE(?,first_name), last_name=COALESCE(?,last_name),
                    birth_date=COALESCE(?,birth_date), bio=?, avatar_color=COALESCE(?,avatar_color), avatar_url=COALESCE(?,avatar_url),
                    banner_style=COALESCE(?,banner_style), banner_url=COALESCE(?,banner_url), accent_color=COALESCE(?,accent_color)
                    WHERE id=?""",
                 (dn, fn or None, ln or None, req.birth_date if req.birth_date is not None else None,
                  (req.bio or "").strip()[:200], req.avatar_color, req.avatar_url, req.banner_style, req.banner_url, req.accent_color, user["id"]))
    conn.commit()
    up=dict(conn.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone())
    pub=user_public_dict(conn,up,user["id"]); conn.close(); return {"user":pub}

@router.post("/me/password")
def change_password(req: ChangePasswordReq, user=Depends(require_user)):
    if len(req.new_password)<6: raise HTTPException(400,"Новый пароль от 6 символов")
    if not verify_password(req.old_password,user["password_hash"]): raise HTTPException(400,"Неверный текущий пароль")
    conn=get_db(); conn.execute("UPDATE users SET password_hash=? WHERE id=?",(hash_password(req.new_password),user["id"]))
    conn.commit(); conn.close(); return {"status":"ok"}

@router.post("/push/subscribe")
def subscribe_push(req: PushSubscribeReq, user=Depends(require_user)):
    conn=get_db()
    conn.execute("""INSERT INTO push_subscriptions (user_id,endpoint,p256dh,auth,created_at) VALUES (?,?,?,?,?)
                    ON CONFLICT(endpoint) DO UPDATE SET user_id=excluded.user_id,p256dh=excluded.p256dh,auth=excluded.auth""",
                 (user["id"],req.endpoint,req.p256dh,req.auth,now_iso()))
    conn.commit(); conn.close(); return {"subscribed":True}
