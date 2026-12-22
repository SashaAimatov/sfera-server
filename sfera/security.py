from typing import Any, Dict, Optional
from fastapi import Depends, Header, HTTPException
from database import get_db

def get_current_user_optional(authorization: Optional[str] = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "): return None
    token = authorization.split(" ",1)[1].strip()
    conn = get_db()
    row = conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (token,)).fetchone()
    conn.close()
    return dict(row) if row else None

def require_user(user=Depends(get_current_user_optional)):
    if not user: raise HTTPException(status_code=401, detail="Требуется авторизация")
    return user

def user_public_dict(conn, u: Dict[str, Any], viewer_id: Optional[int] = None) -> Dict[str, Any]:
    uid = u["id"]
    pc = conn.execute("SELECT COUNT(*) FROM posts WHERE user_id=?",(uid,)).fetchone()[0]
    fc = conn.execute("SELECT COUNT(*) FROM follows WHERE following_id=?",(uid,)).fetchone()[0]
    fg = conn.execute("SELECT COUNT(*) FROM follows WHERE follower_id=?",(uid,)).fetchone()[0]
    isf = False
    if viewer_id and viewer_id != uid:
        isf = conn.execute("SELECT 1 FROM follows WHERE follower_id=? AND following_id=?",(viewer_id,uid)).fetchone() is not None
    return {"id":uid,"username":u["username"],"display_name":u["display_name"],
            "first_name":u.get("first_name") or "","last_name":u.get("last_name") or "",
            "birth_date":u.get("birth_date") or "","email":u.get("email") or "",
            "bio":u.get("bio") or "","avatar_color":u.get("avatar_color") or "#47765A",
            "avatar_url":u.get("avatar_url") or "",
            "banner_style":u.get("banner_style") or "linear-gradient(135deg, #47765A 0%, #91B69A 55%, #E1EADF 100%)",
            "banner_url":u.get("banner_url") or "","accent_color":u.get("accent_color") or "#47765A",
            "posts_count":pc,"followers_count":fc,"following_count":fg,"is_following":isf}
