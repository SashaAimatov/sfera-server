import sqlite3
from fastapi import APIRouter, Header, HTTPException
from config import ADMIN_KEY
from database import get_db
from models import SnapshotPayload

router = APIRouter(prefix="/api/admin", tags=["admin"])
TABLES = ("users","posts","reactions","comments","follows","chats","chat_members","messages","notifications")

@router.get("/snapshot")
def export_snapshot(x_admin_key: str=Header(default="")):
    if x_admin_key!=ADMIN_KEY: raise HTTPException(403,"Неверный ключ администратора")
    conn=get_db(); tables={}
    for t in TABLES:
        tables[t]=[dict(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
    conn.close(); return {"version":"2.0","status":"ok","tables":tables}

@router.post("/restore")
def restore_snapshot(payload: SnapshotPayload, x_admin_key: str=Header(default="")):
    if x_admin_key!=ADMIN_KEY: raise HTTPException(403,"Неверный ключ администратора")
    conn=get_db(); cur=conn.cursor(); restored={}
    for t, rows in payload.tables.items():
        if t not in TABLES or not rows: restored[t]=0; continue
        cols_allowed={r["name"] for r in cur.execute(f"PRAGMA table_info({t})").fetchall()}
        count=0
        for row in rows:
            cols=[c for c in row.keys() if c in cols_allowed]
            if not cols: continue
            ph=",".join("?" for _ in cols)
            try:
                cur.execute(f"INSERT OR IGNORE INTO {t} ({','.join(cols)}) VALUES ({ph})", [row[c] for c in cols])
                count+=cur.rowcount
            except sqlite3.Error: pass
        restored[t]=count
    conn.commit(); conn.close(); return {"status":"ok","restored":restored}
