import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.request import Request, urlopen

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from config import ALLOWED_ORIGINS, UPLOAD_DIR, VAPID_PUBLIC_KEY
from database import init_db
from routers import admin, auth, chats, posts, users

PING_URL = os.getenv("KEEPALIVE_URL", "https://sfera-server.onrender.com/health")
PING_INTERVAL = int(os.getenv("KEEPALIVE_INTERVAL", "240"))
ENABLE_PING = os.getenv("ENABLE_KEEPALIVE", "false").lower() == "true"


def _ping_once(url: str) -> None:
    req = Request(url, headers={"User-Agent": "Sfera-KeepAlive/2.0"})
    with urlopen(req, timeout=10) as resp:
        resp.read()


async def _keepalive_loop() -> None:
    while True:
        await asyncio.sleep(PING_INTERVAL)
        try:
            await asyncio.to_thread(_ping_once, PING_URL)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    upload_path = Path(UPLOAD_DIR)
    upload_path.mkdir(parents=True, exist_ok=True)
    init_db()

    ping_task = None
    if ENABLE_PING and PING_URL:
        ping_task = asyncio.create_task(_keepalive_loop())

    try:
        yield
    finally:
        if ping_task is not None:
            ping_task.cancel()
            try:
                await ping_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Sfera 2.0", version="2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

app.include_router(auth.router)
app.include_router(posts.router)
app.include_router(users.router)
app.include_router(chats.router)
app.include_router(admin.router)


@app.get("/health")
def health():
    return {"service": "Sfera", "version": "2.0", "status": "ok"}


@app.get("/api/config")
def public_config():
    return {"vapid_public_key": VAPID_PUBLIC_KEY}
