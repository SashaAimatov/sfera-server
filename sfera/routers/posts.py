from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from config import MAX_UPLOAD_MB
from database import create_notification, get_db, now_iso
from media import compress_image, save_image
from models import CommentReq, CreatePostReq, ReactionReq
from push import send_push_to_user
from security import get_current_user_optional, require_user

router = APIRouter(prefix="/api", tags=["posts"])

@router.post("/upload")
async def upload_media(file: UploadFile = File(...), width: int = 1600, user=Depends(require_user)):
    ctype=(file.content_type or "").lower()
    if not ctype.startswith("image/"): raise HTTPException(400,"Разрешены только фото")
    data=await file.read()
    if len(data)>MAX_UPLOAD_MB*1024*1024: raise HTTPException(400,f"Файл больше {MAX_UPLOAD_MB} МБ")
    data=compress_image(data,max_width=width)
    return {"url":save_image(data),"media_type":"image"}

@router.get("/posts")
def list_posts(limit: int=50, offset: int=0, viewer=Depends(get_current_user_optional)):
    vid=viewer["id"] if viewer else 0; limit=max(1,min(limit,100)); conn=get_db()
    rows=conn.execute("""
        SELECT p.*, u.username, u.display_name, u.avatar_color, u.avatar_url,
          (SELECT COUNT(*) FROM reactions r WHERE r.post_id=p.id AND r.value=1) AS likes_count,
          (SELECT COUNT(*) FROM reactions r WHERE r.post_id=p.id AND r.value=-1) AS dislikes_count,
          (SELECT COUNT(*) FROM comments c WHERE c.post_id=p.id) AS comments_count,
          (SELECT value FROM reactions r WHERE r.post_id=p.id AND r.user_id=?) AS user_reaction,
          EXISTS(SELECT 1 FROM follows f WHERE f.follower_id=? AND f.following_id=p.user_id) AS author_followed
        FROM posts p JOIN users u ON u.id=p.user_id ORDER BY p.id DESC LIMIT ? OFFSET ?
    """,(vid,vid,limit,offset)).fetchall()
    conn.close()
    return {"posts":[{"id":r["id"],"content":r["content"],"media_url":r["media_url"],"media_type":r["media_type"],
        "created_at":r["created_at"],"username":r["username"],"display_name":r["display_name"],
        "avatar_color":r["avatar_color"] or "#47765A","avatar_url":r["avatar_url"] or "",
        "likes_count":r["likes_count"] or 0,"dislikes_count":r["dislikes_count"] or 0,
        "comments_count":r["comments_count"] or 0,"user_reaction":r["user_reaction"] or 0,
        "author_followed":bool(r["author_followed"])} for r in rows]}

@router.post("/posts")
def create_post(req: CreatePostReq, user=Depends(require_user)):
    text=(req.content or "").strip()
    if not text and not req.media_url: raise HTTPException(400,"Пост не может быть пустым")
    conn=get_db(); cur=conn.cursor()
    cur.execute("INSERT INTO posts (user_id,content,media_url,media_type,created_at) VALUES (?,?,?,?,?)",
                (user["id"],text,req.media_url,req.media_type,now_iso()))
    pid=cur.lastrowid; conn.commit(); conn.close(); return {"status":"ok","id":pid}

@router.delete("/posts/{post_id}")
def delete_post(post_id: int, user=Depends(require_user)):
    conn=get_db(); row=conn.execute("SELECT user_id FROM posts WHERE id=?",(post_id,)).fetchone()
    if not row: conn.close(); raise HTTPException(404,"Пост не найден")
    if row["user_id"]!=user["id"]: conn.close(); raise HTTPException(403,"Нельзя удалить чужой пост")
    conn.execute("DELETE FROM posts WHERE id=?",(post_id,)); conn.commit(); conn.close(); return {"status":"ok"}

@router.post("/posts/{post_id}/react")
def react_post(post_id: int, req: ReactionReq, user=Depends(require_user)):
    if req.value not in (1,-1): raise HTTPException(400,"Оценка 1 или -1")
    conn=get_db(); pr=conn.execute("SELECT user_id FROM posts WHERE id=?",(post_id,)).fetchone()
    if not pr: conn.close(); raise HTTPException(404,"Пост не найден")
    ex=conn.execute("SELECT value FROM reactions WHERE user_id=? AND post_id=?",(user["id"],post_id)).fetchone()
    if ex and ex["value"]==req.value:
        conn.execute("DELETE FROM reactions WHERE user_id=? AND post_id=?",(user["id"],post_id)); ur=0
    elif ex:
        conn.execute("UPDATE reactions SET value=? WHERE user_id=? AND post_id=?",(req.value,user["id"],post_id)); ur=req.value
    else:
        conn.execute("INSERT INTO reactions (user_id,post_id,value) VALUES (?,?,?)",(user["id"],post_id,req.value)); ur=req.value
        if req.value==1:
            an=user.get("display_name") or user["username"]
            create_notification(conn,pr["user_id"],user["id"],"like",f"{an} (@{user['username']}) оценил(а) вашу публикацию",post_id)
    conn.commit()
    lc=conn.execute("SELECT COUNT(*) FROM reactions WHERE post_id=? AND value=1",(post_id,)).fetchone()[0]
    dc=conn.execute("SELECT COUNT(*) FROM reactions WHERE post_id=? AND value=-1",(post_id,)).fetchone()[0]
    conn.close(); return {"user_reaction":ur,"likes_count":lc,"dislikes_count":dc}

@router.get("/posts/{post_id}/comments")
def list_comments(post_id: int):
    conn=get_db()
    rows=conn.execute("""SELECT c.id,c.content,c.media_url,c.media_type,c.created_at,u.username,u.display_name,u.avatar_color,u.avatar_url
                         FROM comments c JOIN users u ON u.id=c.user_id WHERE c.post_id=? ORDER BY c.id ASC""",(post_id,)).fetchall()
    conn.close(); return {"comments":[dict(r) for r in rows]}

@router.post("/posts/{post_id}/comments")
def add_comment(post_id: int, req: CommentReq, background_tasks: BackgroundTasks, user=Depends(require_user)):
    text=(req.content or "").strip()
    if not text and not req.media_url: raise HTTPException(400,"Комментарий пуст")
    conn=get_db(); pr=conn.execute("SELECT user_id FROM posts WHERE id=?",(post_id,)).fetchone()
    if not pr: conn.close(); raise HTTPException(404,"Пост не найден")
    conn.execute("INSERT INTO comments (post_id,user_id,content,media_url,media_type,created_at) VALUES (?,?,?,?,?,?)",
                 (post_id,user["id"],text[:500],req.media_url,req.media_type,now_iso()))
    an=user.get("display_name") or user["username"]; pv=f": «{text[:45]}»" if text else " с медиафайлом"
    create_notification(conn,pr["user_id"],user["id"],"comment",f"{an} (@{user['username']}) оставил(а) комментарий{pv}",post_id)
    conn.commit(); conn.close()
    if pr["user_id"]!=user["id"]:
        background_tasks.add_task(send_push_to_user,pr["user_id"],f"Новый комментарий от {an}",text or "Прикреплено фото","./")
    return {"status":"ok"}
