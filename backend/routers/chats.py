from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from database import create_notification, get_db, now_iso
from models import DirectChatReq, GroupChatReq, MessageReq
from push import send_push_to_user
from security import require_user

router = APIRouter(prefix="/api/chats", tags=["chats"])


@router.get("")
def list_chats(user=Depends(require_user)):
    uid = user["id"]
    conn = get_db()
    rows = conn.execute(
        '''
        SELECT c.id, c.title, c.is_group, c.creator_id, c.created_at,
               (SELECT m.content FROM messages m WHERE m.chat_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message,
               (SELECT m.created_at FROM messages m WHERE m.chat_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_time
        FROM chats c
        JOIN chat_members cm ON cm.chat_id = c.id
        WHERE cm.user_id = ?
        ORDER BY c.id DESC
        ''',
        (uid,),
    ).fetchall()

    chats = []
    for r in rows:
        members = [
            dict(m)
            for m in conn.execute(
                '''
                SELECT u.id, u.username, u.display_name, u.avatar_color, u.avatar_url, cm.role
                FROM chat_members cm
                JOIN users u ON u.id = cm.user_id
                WHERE cm.chat_id = ?
                ''',
                (r["id"],),
            ).fetchall()
        ]
        other = next((m for m in members if m["id"] != uid), None)
        title = r["title"] if r["is_group"] else ((other["display_name"] or other["username"]) if other else "Личный чат")
        chats.append(
            {
                "id": r["id"],
                "title": title,
                "is_group": bool(r["is_group"]),
                "peer_username": other["username"] if other and not r["is_group"] else "",
                "avatar_color": (other["avatar_color"] if other and not r["is_group"] else "#10B981") or "#10B981",
                "avatar_url": (other["avatar_url"] if other and not r["is_group"] else "") or "",
                "members_count": len(members),
                "last_message": r["last_message"] or "Чат создан",
                "last_time": r["last_time"] or r["created_at"],
            }
        )
    conn.close()
    return {"chats": chats}


@router.post("/direct")
def open_direct_chat(req: DirectChatReq, user=Depends(require_user)):
    uname = req.username.strip().lstrip("@").lower()
    conn = get_db()
    peer = conn.execute("SELECT id, username, display_name, avatar_color, avatar_url FROM users WHERE username = ?", (uname,)).fetchone()
    if not peer:
        conn.close()
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if peer["id"] == user["id"]:
        conn.close()
        raise HTTPException(status_code=400, detail="Нельзя создать чат с самим собой")

    existing = conn.execute(
        '''
        SELECT c.id FROM chats c
        JOIN chat_members m1 ON m1.chat_id = c.id AND m1.user_id = ?
        JOIN chat_members m2 ON m2.chat_id = c.id AND m2.user_id = ?
        WHERE c.is_group = 0
        LIMIT 1
        ''',
        (user["id"], peer["id"]),
    ).fetchone()
    if existing:
        cid = existing["id"]
    else:
        cur = conn.cursor()
        cur.execute("INSERT INTO chats (title, is_group, creator_id, created_at) VALUES (NULL, 0, ?, ?)", (user["id"], now_iso()))
        cid = cur.lastrowid
        cur.executemany(
            "INSERT INTO chat_members (chat_id, user_id, role) VALUES (?, ?, 'member')",
            [(cid, user["id"]), (cid, peer["id"])],
        )
        conn.commit()
    conn.close()
    return {
        "chat_id": cid,
        "title": peer["display_name"] or peer["username"],
        "is_group": False,
        "peer_username": peer["username"],
        "avatar_color": peer["avatar_color"] or "#10B981",
        "avatar_url": peer["avatar_url"] or "",
    }


@router.post("/group")
def create_group_chat(req: GroupChatReq, user=Depends(require_user)):
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Введите название группы")

    conn = get_db()
    member_ids = {user["id"]}
    for raw_u in req.usernames:
        clean_u = str(raw_u).strip().lstrip("@").lower()
        row = conn.execute("SELECT id FROM users WHERE username = ?", (clean_u,)).fetchone()
        if row:
            member_ids.add(row["id"])

    cur = conn.cursor()
    cur.execute("INSERT INTO chats (title, is_group, creator_id, created_at) VALUES (?, 1, ?, ?)", (title[:80], user["id"], now_iso()))
    cid = cur.lastrowid
    for mid in member_ids:
        role = "admin" if mid == user["id"] else "member"
        cur.execute("INSERT OR IGNORE INTO chat_members (chat_id, user_id, role) VALUES (?, ?, ?)", (cid, mid, role))
    conn.commit()
    conn.close()
    return {"chat_id": cid, "title": title[:80], "is_group": True, "members_count": len(member_ids)}


@router.get("/{chat_id}/messages")
def get_chat_messages(chat_id: int, user=Depends(require_user)):
    conn = get_db()
    member = conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (chat_id, user["id"])).fetchone()
    if not member:
        conn.close()
        raise HTTPException(status_code=403, detail="Нет доступа к этому чату")

    rows = conn.execute(
        '''
        SELECT m.id, m.content, m.created_at, u.username AS sender_username, u.display_name AS sender_name
        FROM messages m
        JOIN users u ON u.id = m.sender_id
        WHERE m.chat_id = ?
        ORDER BY m.id ASC
        ''',
        (chat_id,),
    ).fetchall()
    conn.close()
    return {"messages": [dict(r) for r in rows]}


@router.post("/{chat_id}/messages")
def send_chat_message(chat_id: int, req: MessageReq, background_tasks: BackgroundTasks, user=Depends(require_user)):
    text = req.content.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Сообщение пустое")

    conn = get_db()
    chat_row = conn.execute("SELECT id, title, is_group FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if not chat_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Чат не найден")
    member = conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (chat_id, user["id"])).fetchone()
    if not member:
        conn.close()
        raise HTTPException(status_code=403, detail="Нет доступа к этому чату")

    conn.execute(
        "INSERT INTO messages (chat_id, sender_id, content, created_at) VALUES (?, ?, ?, ?)",
        (chat_id, user["id"], text[:1000], now_iso()),
    )
    actor_name = user.get("display_name") or user["username"]
    recipients = conn.execute(
        "SELECT user_id FROM chat_members WHERE chat_id = ? AND user_id != ?",
        (chat_id, user["id"]),
    ).fetchall()

    for rec in recipients:
        create_notification(
            conn,
            rec["user_id"],
            user["id"],
            "message",
            f"Новое сообщение от {actor_name} (@{user['username']}): «{text[:45]}»",
            chat_id,
        )
    conn.commit()
    conn.close()

    notif_title = f"{chat_row['title'] or 'Группа'}: {actor_name}" if chat_row["is_group"] else f"Сообщение от {actor_name}"
    for rec in recipients:
        background_tasks.add_task(send_push_to_user, rec["user_id"], notif_title, text[:120], "./")
    return {"status": "ok"}
