import os
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent
_db = os.getenv("DB_PATH", "").strip()
DB_PATH = _db if _db else str(BASE_DIR / "sfera_v1.db")
_up = os.getenv("UPLOAD_DIR", "").strip()
UPLOAD_DIR = Path(_up) if _up else (BASE_DIR / "uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ADMIN_KEY = os.getenv("ADMIN_KEY", "").strip()
if not ADMIN_KEY:
    raise RuntimeError("ADMIN_KEY не задан")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()] or ["*"]
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "15"))
IMAGE_MAX_WIDTH = int(os.getenv("IMAGE_MAX_WIDTH", "1600"))
IMAGE_QUALITY = int(os.getenv("IMAGE_QUALITY", "82"))
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip()
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:admin@example.com").strip()
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASS = os.getenv("SMTP_PASS", "").strip()
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER).strip()
DEBUG = os.getenv("DEBUG", "0") == "1"
