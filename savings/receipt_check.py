"""
savings/receipt_check.py
Self-contained receipt screening. Uses only Pillow + your own database.
No APIs, no external services.

IMPORTANT: this cannot PROVE a receipt is real. Only your bank credit alert
can. It catches duplicates, reused bank references and obviously edited or
unusable images, so admins review the right ones first.
"""
import hashlib
import io
import os

from PIL import Image

from .models import Transaction

ALLOWED_EXT = (".jpg", ".jpeg", ".png", ".webp")
MAX_BYTES = 5 * 1024 * 1024
MIN_WIDTH, MIN_HEIGHT = 300, 400

EDITOR_WORDS = (
    "photoshop", "canva", "picsart", "snapseed", "lightroom", "gimp",
    "pixlr", "photopea", "faceapp", "meitu", "inshot", "picmonkey",
)


class ReceiptError(Exception):
    """Upload is unusable (wrong type, too big, not an image)."""


def _dhash(img, size=8):
    """64-bit perceptual hash: survives re-saving / recompression."""
    g = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for r in range(size):
        for c in range(size):
            i = r * (size + 1) + c
            bits = (bits << 1) | (1 if px[i] > px[i + 1] else 0)
    return f"{bits:016x}"


def _distance(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def analyze_receipt(upload, bank_reference="", exclude_id=None):
    """
    Returns {"sha", "phash", "hard": [...], "soft": [...]}
      hard = refuse the upload (duplicate / reused reference)
      soft = accept, but flag as 'not verified real' for the client and admin
    Raises ReceiptError for unusable files.
    """
    ext = os.path.splitext(upload.name)[1].lower()
    if ext not in ALLOWED_EXT:
        raise ReceiptError("Only image receipts (JPG, PNG, WEBP) are allowed.")
    if upload.size > MAX_BYTES:
        raise ReceiptError("Receipt cannot exceed 5MB.")

    upload.seek(0)
    raw = upload.read()
    upload.seek(0)

    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        raise ReceiptError("That file is not a valid image.")

    sha = hashlib.sha256(raw).hexdigest()
    phash = _dhash(img)
    hard, soft = [], []

    # Only compare with receipts that were not rejected
    others = Transaction.objects.exclude(status="rejected")
    if exclude_id:
        others = others.exclude(pk=exclude_id)

    # 1. Exact same file already used
    if others.filter(receipt_hash=sha).exists():
        hard.append("This receipt was already submitted.")

    # 2. Same bank reference / session ID already used
    ref = (bank_reference or "").strip()
    if ref and others.filter(bank_reference__iexact=ref).exists():
        hard.append("This bank reference was already used.")

    # 3. Near-identical image (re-saved, recompressed, tiny crop)
    for old in (others.exclude(receipt_phash="")
                      .values_list("receipt_phash", flat=True).distinct()):
        if old and _distance(phash, old) <= 2:
            soft.append("Looks almost identical to a receipt already submitted.")
            break

    # 4. Edited with photo software (EXIF Software tag / PNG metadata)
    software = ""
    try:
        software = str(img.getexif().get(0x0131, "") or "")
    except Exception:
        pass
    software = (software or str(img.info.get("Software", ""))).lower()
    if any(w in software for w in EDITOR_WORDS):
        soft.append(f"Image was edited in photo software ({software.title()}).")

    # 5. Too small / cropped to be a real receipt
    w, h = img.size
    if w < MIN_WIDTH or h < MIN_HEIGHT:
        soft.append("Image is too small or cropped to read.")

    return {"sha": sha, "phash": phash, "hard": hard, "soft": soft}