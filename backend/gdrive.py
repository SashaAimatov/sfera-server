import io
import json
import secrets
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

from config import GOOGLE_CREDENTIALS_JSON, GDRIVE_FOLDER_ID, UPLOAD_DIR

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def gdrive_enabled() -> bool:
    return bool(GOOGLE_CREDENTIALS_JSON and GDRIVE_FOLDER_ID)


def _get_service():
    creds_dict = json.loads(GOOGLE_CREDENTIALS_JSON)
    creds = service_account.Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def save_media_file(file_bytes: bytes, original_filename: str, mime_type: str, width: int = 1600) -> str:
    ext = Path(original_filename or "file.bin").suffix.lower()
    if not ext:
        ext = ".mp4" if (mime_type or "").startswith("video/") else ".jpg"
    unique_name = f"sfera_{secrets.token_hex(12)}{ext}"

    if gdrive_enabled() and not (mime_type or "").startswith("video/"):
        service = _get_service()
        metadata = {"name": unique_name, "parents": [GDRIVE_FOLDER_ID]}
        media = MediaIoBaseUpload(io.BytesIO(file_bytes), mimetype=mime_type or "image/jpeg", resumable=True)
        created = service.files().create(body=metadata, media_body=media, fields="id").execute()
        file_id = created["id"]
        service.permissions().create(fileId=file_id, body={"type": "anyone", "role": "reader"}).execute()
        return f"https://drive.google.com/thumbnail?id={file_id}&sz=w{width}"

    (UPLOAD_DIR / unique_name).write_bytes(file_bytes)
    return f"/uploads/{unique_name}"
