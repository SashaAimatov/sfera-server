from fastapi import APIRouter, Depends, HTTPException
from database import create_notification, get_db, now_iso
from security import get_current_user_optional, require_user, user_public_dict

router = APIRouter(prefix="/api", tags=["users"])

@router.get("/users/search")
def search_users(q: str="", viewer=Depends(get_current_user_optional)):
    term=f"%{q.strip().lstrip('@').lower()}%"; conn=get_db()
    rows=conn.execute("SELECT * FROM users WHERE LOWER(username) LIKE ? OR LOWER(display_name) LIKE ? ORDER BY id DESC LIMIT 50",(term,term)).fetchall()
    vid=viewer["id"] if viewer else None
    res=[user_public_dict(conn,dict(r),vid) for r in rows]; conn.close(); return {"users":res}

@router.get("/users/{username}")
def get_user_profile(username: str, viewer=Depends(get_current_user_optional)):
    uname=username.strip().lstrip("@").lower(); conn=get_db()
    row=conn.execute("SELECT * FROM users WHERE username=?",(uname,)).fetchone()
    if not row: conn.close(); raise HTTPException(404,"Пользователь не найден")
    pub=user_public_dict(conn,dict(row),viewer["id"] if viewer else None); conn.close(); return {"user":pub}

@router.post("/users/{username}/follow")
def toggle_follow(username: str, user=Depends(require_user)):
    uname=username.strip().lstrip("@").lower(); conn=get_db()
    t=conn.execute("SELECT id FROM users WHERE username=?",(uname,)).fetchone()
    if not t: conn.close(); raise HTTPException(404,"Пользователь не найден")
    if t["id"]==user["id"]: conn.close(); raise HTTPException(400,"Нельзя подписаться на себя")
    ex=conn.execute("SELECT 1 FROM follows WHERE follower_id=? AND following_id=?",(user["id"],t["id"])).fetchone()
    if ex:
        conn.execute("DELETE FROM follows WHERE follower_id=? AND following_id=?",(user["id"],t["id"])); following=False
    else:
        conn.execute("INSERT INTO follows (follower_id,following_id,created_at) VALUES (?,?,?)",(user["id"],t["id"],now_iso())); following=True
        an=user.get("display_name") or user["username"]
        create_notification(conn,t["id"],user["id"],"follow",f"{an} (@{user['username']}) подписался(лась) на вас",0)
    conn.commit()
    fc=conn.execute("SELECT COUNT(*) FROM follows WHERE following_id=?",(t["id"],)).fetchone()[0]
    conn.close(); return {"following":following,"followers_count":fc}

@router.get("/notifications")
def list_notifications(user=Depends(require_user)):
    conn=get_db()
    rows=conn.execute("""SELECT n.id,n.type,n.text,n.ref_id,n.is_read,n.created_at,u.username AS actor_username
                         FROM notifications n JOIN users u ON u.id=n.actor_id WHERE n.user_id=? ORDER BY n.id DESC LIMIT 50""",(user["id"],)).fetchall()
    unread=conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0",(user["id"],)).fetchone()[0]
    conn.close(); return {"notifications":[dict(r) for r in rows],"unread_count":unread}

@router.post("/notifications/read")
def mark_read(user=Depends(require_user)):
    conn=get_db(); conn.execute("UPDATE notifications SET is_read=1 WHERE user_id=?",(user["id"],)); conn.commit(); conn.close(); return {"status":"ok"}
