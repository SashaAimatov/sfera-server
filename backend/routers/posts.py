from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile

from config import MAX_UPLOAD_MB
from database import create_notification, get_db, now_iso
from gdrive import save_media_file
from models import CommentReq, CreatePostReq, ReactionReq
from push import send_push_to_user
from security import get_current_user_optional, require_user

router = APIRouter(prefix="/api", tags=["posts"])


@router.post("/upload")
async def upload_media(
    file: UploadFile = File(...),
    width: int = 1600,
    user=Depends(require_user),
):
    ctype = (file.content_type or "").lower()
    if not (ctype.startswith("image/") or ctype.startswith("video/")):
        raise HTTPException(status_code=400, detail="Разрешены только фото и видео")

    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"Файл больше {MAX_UPLOAD_MB} МБ")

    url = save_media_file(data, file.filename or "media.jpg", ctype, width=width)
    return {
        "url": url,
        "media_type": "video" if ctype.startswith("video/") else "image",
    }


@router.get("/posts")
def list_posts(viewer=Depends(get_current_user_optional)):
    viewer_id = viewer["id"] if viewer else None
    conn = get_db()
    rows = conn.execute(
        "SELECT p.*, u.username, u.display_name, u.avatar_color, u.avatar_url FROM posts p JOIN users u ON u.id = p.user_id ORDER BY p.id DESC"
    ).fetchall()

    posts = []
    for r in rows:
        pid = r["id"]
        likes_count = conn.execute("SELECT COUNT(*) FROM reactions WHERE post_id = ? AND value = 1", (pid,)).fetchone()[0]
        dislikes_count = conn.execute("SELECT COUNT(*) FROM reactions WHERE post_id = ? AND value = -1", (pid,)).fetchone()[0]
        comments_count = conn.execute("SELECT COUNT(*) FROM comments WHERE post_id = ?", (pid,)).fetchone()[0]
        user_reaction = 0
        author_followed = False
        if viewer_id:
            my_r = conn.execute("SELECT value FROM reactions WHERE user_id = ? AND post_id = ?", (viewer_id, pid)).fetchone()
            if my_r:
                user_reaction = my_r["value"]
            author_followed = (
                conn.execute("SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?", (viewer_id, r["user_id"])).fetchone()
                is not None
            )

        posts.append(
            {
                "id": pid,
                "content": r["content"],
                "media_url": r["media_url"],
                "media_type": r["media_type"],
                "created_at": r["created_at"],
                "username": r["username"],
                "display_name": r["display_name"],
                "avatar_color": r["avatar_color"] or "#10B981",
                "avatar_url": r["avatar_url"] or "",
                "likes_count": likes_count,
                "dislikes_count": dislikes_count,
                "user_reaction": user_reaction,
                "comments_count": comments_count,
                "author_followed": author_followed,
            }
        )
    conn.close()
    return {"posts": posts}


@router.post("/posts")
def create_post(req: CreatePostReq, user=Depends(require_user)):
    text = (req.content or "").strip()
    if not text and not req.media_url:
        raise HTTPException(status_code=400, detail="Пост не может быть пустым")

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO posts (user_id, content, media_url, media_type, created_at) VALUES (?, ?, ?, ?, ?)",
        (user["id"], text, req.media_url, req.media_type, now_iso()),
    )
    pid = cur.lastrowid
    conn.commit()
    conn.close()
    return {"status": "ok", "id": pid}


@router.delete("/posts/{post_id}")
def delete_post(post_id: int, user=Depends(require_user)):
    conn = get_db()
    row = conn.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Пост не найден")
    if row["user_id"] != user["id"]:
        conn.close()
        raise HTTPException(status_code=403, detail="Нельзя удалить чужой пост")
    conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    conn.commit()
    conn.close()
    return {"status": "ok"}


@router.post("/posts/{post_id}/react")
def react_post(post_id: int, req: ReactionReq, user=Depends(require_user)):
    if req.value not in (1, -1):
        raise HTTPException(status_code=400, detail="Оценка должна быть 1 или -1")

    conn = get_db()
    post_row = conn.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
    if not post_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Пост не найден")

    existing = conn.execute(
        "SELECT value FROM reactions WHERE user_id = ? AND post_id = ?",
        (user["id"], post_id),
    ).fetchone()

    if existing and existing["value"] == req.value:
        conn.execute("DELETE FROM reactions WHERE user_id = ? AND post_id = ?", (user["id"], post_id))
        user_reaction = 0
    elif existing:
        conn.execute("UPDATE reactions SET value = ? WHERE user_id = ? AND post_id = ?", (req.value, user["id"], post_id))
        user_reaction = req.value
    else:
        conn.execute("INSERT INTO reactions (user_id, post_id, value) VALUES (?, ?, ?)", (user["id"], post_id, req.value))
        user_reaction = req.value
        if req.value == 1:
            actor_name = user.get("display_name") or user["username"]
            create_notification(
                conn,
                post_row["user_id"],
                user["id"],
                "like",
                f"{actor_name} (@{user['username']}) оценил(а) вашу публикацию",
                post_id,
            )

    conn.commit()
    likes_count = conn.execute("SELECT COUNT(*) FROM reactions WHERE post_id = ? AND value = 1", (post_id,)).fetchone()[0]
    dislikes_count = conn.execute("SELECT COUNT(*) FROM reactions WHERE post_id = ? AND value = -1", (post_id,)).fetchone()[0]
    conn.close()
    return {"user_reaction": user_reaction, "likes_count": likes_count, "dislikes_count": dislikes_count}


@router.get("/posts/{post_id}/comments")
def list_comments(post_id: int):
    conn = get_db()
    rows = conn.execute(
        '''
        SELECT c.id, c.content, c.media_url, c.media_type, c.created_at, u.username, u.display_name, u.avatar_color, u.avatar_url
        FROM comments c
        JOIN users u ON u.id = c.user_id
        WHERE c.post_id = ?
        ORDER BY c.id ASC
        ''',
        (post_id,),
    ).fetchall()
    conn.close()
    return {"comments": [dict(r) for r in rows]}


@router.post("/posts/{post_id}/comments")
def add_comment(post_id: int, req: CommentReq, background_tasks: BackgroundTasks, user=Depends(require_user)):
    text = (req.content or "").strip()
    if not text and not req.media_url:
        raise HTTPException(status_code=400, detail="Комментарий пуст")
    conn = get_db()
    post_row = conn.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
    if not post_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Пост не найден")

    conn.execute(
        "INSERT INTO comments (post_id, user_id, content, media_url, media_type, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (post_id, user["id"], text[:500], req.media_url, req.media_type, now_iso()),
    )
    actor_name = user.get("display_name") or user["username"]
    preview = f": «{text[:45]}»" if text else " с медиафайлом"
    create_notification(
        conn,
        post_row["user_id"],
        user["id"],
        "comment",
        f"{actor_name} (@{user['username']}) оставил(а) комментарий{preview}",
        post_id,
    )
    conn.commit()
    conn.close()

    if post_row["user_id"] != user["id"]:
        background_tasks.add_task(
            send_push_to_user,
            post_row["user_id"],
            f"Новый комментарий от {actor_name}",
            text or "Прикреплено фото/видео",
            "./",
        )
    return {"status": "ok"}
