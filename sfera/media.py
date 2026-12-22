import io, secrets
from pathlib import Path
from config import IMAGE_MAX_WIDTH, IMAGE_QUALITY, UPLOAD_DIR
try:
    from PIL import Image; PIL_OK=True
except Exception: PIL_OK=False

def compress_image(data: bytes, max_width: int = IMAGE_MAX_WIDTH, quality: int = IMAGE_QUALITY) -> bytes:
    if not PIL_OK: return data
    try:
        img = Image.open(io.BytesIO(data))
        if img.mode not in ("RGB","L"): img = img.convert("RGB")
        if img.width > max_width:
            r = max_width / img.width
            img = img.resize((max_width, int(img.height*r)), Image.LANCZOS)
        out = io.BytesIO(); img.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue()
    except Exception: return data

def save_image(data: bytes) -> str:
    name = f"sfera_{secrets.token_hex(12)}.jpg"
    (UPLOAD_DIR / name).write_bytes(data)
    return f"/uploads/{name}"
