from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from config import ALLOWED_ORIGINS, UPLOAD_DIR, VAPID_PUBLIC_KEY
from database import init_db
from routers import admin, auth, chats, posts, users
import staypresent

# Пинговать ваш публичный URL каждые 4 минуты (240 секунд)
staypresent.cron("https://sfera-server.onrender.com", interval=240)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

app = FastAPI(title="Sfera 2.0", version="2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")
app.include_router(auth.router)
app.include_router(posts.router)
app.include_router(users.router)
app.include_router(chats.router)
app.include_router(admin.router)

@app.get("/health")
def health(): return {"service":"Sfera","version":"2.0","status":"ok"}

@app.get("/api/config")
def public_config(): return {"vapid_public_key":VAPID_PUBLIC_KEY}
