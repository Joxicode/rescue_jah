"""
savings/receipt_check.py

Self-contained receipt screening. Uses only Pillow + your own database.
No OCR, no APIs, no extra libraries.

WHAT IT CAN AND CANNOT DO
  The server cannot read the words printed on a receipt image without OCR.
  So it can NOT check that the bank reference the client typed is the one
  printed on the picture. What it CAN do is check the image and the bank
  reference the client typed:

  Refuse the upload (hard)
    - not a JPG / PNG / WEBP image, too big, or not a real image
    - exact same receipt file already submitted
    - bank reference already used (spaces, dashes and capitals are ignored,
      so "1000 04-26" and "100004 26" count as the same reference)

  Accept but FLAG for staff (soft)
    - near-identical image to one already submitted
    - image edited in photo software (metadata)
    - image too small / cropped
    - image does not look like a receipt (too few lines of text, e.g. a
      screenshot of a video, a chat, a photo or a cropped corner)
    - image file created too long ago (when the metadata says so)
    - bank reference shorter than 12 characters, or obviously made up
      (1111111111, 123456789...)  [change with RECEIPT_MIN_REFERENCE_LENGTH]
    - bank reference almost identical to ANY reference already used
    - 30-digit bank session ID whose built-in date/time is impossible,
      in the future, or too old

  A standard bank session ID (NIBSS) has 30 digits:
      6 digits bank code + 12 digits date/time (yyMMddHHmmss) + 12 digits number
  so a made-up 30-digit number usually fails the date/time test.

  The date/time inside a session ID is Nigerian time (UTC+1). Change the
  offset with RECEIPT_UTC_OFFSET_HOURS in settings if you ever need to.

IMPORTANT: this cannot PROVE a receipt is real. Only your bank credit alert
can. Staff must still match the reference, amount and sender against the
bank alert.
"""
import hashlib
import io
import os
import re
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.db.models import Value
from django.db.models.functions import Replace, Upper
from PIL import Image

from .models import Transaction

ALLOWED_EXT = (".jpg", ".jpeg", ".png", ".webp")
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
MAX_BYTES = 5 * 1024 * 1024
MIN_WIDTH, MIN_HEIGHT = 300, 400

# how many earlier references are compared for near-duplicates
NEAR_DUPLICATE_SCAN = 2000

EDITOR_WORDS = (
    "photoshop", "canva", "picsart", "snapseed", "lightroom", "gimp",
    "pixlr", "photopea", "faceapp", "meitu", "inshot", "picmonkey",
)


class ReceiptError(Exception):
    """Upload is unusable (wrong type, too big, not an image)."""


# =====================================================
# HELPERS
# =====================================================

def _max_age_days():
    """How old a receipt may be. Change with RECEIPT_MAX_AGE_DAYS in settings."""
    return int(getattr(settings, "RECEIPT_MAX_AGE_DAYS", 7))


def _now():
    """
    Current Nigerian time (UTC+1) as a plain datetime.

    Bank session IDs and phone photo dates use Nigerian time. This does not
    depend on the TIME_ZONE in settings, so a server set to UTC does not make
    a real payment look like it is "in the future".
    """
    offset = int(getattr(settings, "RECEIPT_UTC_OFFSET_HOURS", 1))

    return (
        datetime.now(dt_timezone.utc).replace(tzinfo=None)
        + timedelta(hours=offset)
    )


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


def clean_reference(ref):
    """Remove spaces and dashes, upper-case: '1000 04-26..' -> '10000426..'"""
    return re.sub(r"[\s\-_]", "", ref or "").upper()


def text_line_count(img):
    """
    Counts separate lines of text-like detail in the image, top to bottom.

    A bank receipt (amount, recipient, bank, date, reference ...) has many
    short lines of text. A screenshot of a video, a chat, a photo or a
    cropped corner has far fewer. This reads no words, it only measures
    the layout, so it is a rough guide and never a proof.
    """
    gray = img.convert("L")
    gray.thumbnail((300, 800))

    width, height = gray.size
    data = gray.tobytes()

    text_rows = []

    for y in range(height):
        row = data[y * width:(y + 1) * width]
        jumps = sum(1 for x in range(width - 1) if abs(row[x] - row[x + 1]) > 40)
        text_rows.append(6 <= jumps <= width * 0.45)

    lines = 0
    run = 0

    for is_text in text_rows + [False]:
        if is_text:
            run += 1
        else:
            if run >= 2:
                lines += 1
            run = 0

    return lines


def receipt_layout_flags(img):
    """Flags an image that does not have the layout of a receipt."""
    minimum = int(getattr(settings, "RECEIPT_MIN_TEXT_LINES", 9))

    if text_line_count(img) < minimum:
        return [
            "The image does not look like a bank receipt "
            "(too few lines of text). Upload the full receipt screenshot."
        ]

    return []


# =====================================================
# BANK REFERENCE CHECKS (pure functions)
# =====================================================

def looks_made_up(ref):
    """True for references like 11111111, 12345678, 98765432, 12341234."""
    r = clean_reference(ref)

    if len(r) < 8:
        return False

    # one or two different characters only
    if len(set(r)) <= 2:
        return True

    # straight run of digits going up or down (wraps 9 -> 0)
    if r.isdigit():
        steps = {(int(b) - int(a)) % 10 for a, b in zip(r, r[1:])}
        if steps == {1} or steps == {9}:
            return True

    # a short block repeated over and over
    for size in (1, 2, 3, 4):
        if len(r) >= size * 3 and r == (r[:size] * (len(r) // size + 1))[:len(r)]:
            return True

    return False


def session_id_flags(ref, now=None):
    """
    Checks the date/time hidden inside a 30-digit bank session ID.
    Other reference formats are not judged here.
    """
    r = clean_reference(ref)

    if not (r.isdigit() and len(r) == 30):
        return []

    now = now or _now()

    try:
        paid_at = datetime.strptime(r[6:18], "%y%m%d%H%M%S")
    except ValueError:
        return [
            "The bank reference is not a valid bank session ID "
            "(the date inside it is impossible)."
        ]

    if paid_at > now + timedelta(minutes=15):
        return ["The bank reference shows a payment time in the future."]

    if paid_at < now - timedelta(days=_max_age_days()):
        return [
            f"The bank reference shows the payment was made on "
            f"{paid_at:%b %d, %Y}, which is too long ago."
        ]

    return []


def reference_flags(ref, now=None):
    """All reference problems that need no database."""
    ref = (ref or "").strip()

    if not ref:
        return []

    flags = []
    cleaned = clean_reference(ref)

    minimum = int(getattr(settings, "RECEIPT_MIN_REFERENCE_LENGTH", 12))

    if len(cleaned) < minimum:
        flags.append(
            "The bank reference is shorter than a normal bank reference "
            "(most are 20 characters or more). Copy the full reference."
        )
    elif looks_made_up(cleaned):
        flags.append("The bank reference looks made up.")
    else:
        flags.extend(session_id_flags(cleaned, now))

    return flags


def near_duplicate_reference(cleaned, existing):
    """
    True when `cleaned` is the same length as an earlier reference and
    differs from it in only one or two characters (someone changing a digit
    to dodge the duplicate check). `existing` holds cleaned references.
    An identical reference is not "near", it is caught as already used.
    """
    for old in existing:

        if not old or old == cleaned or len(old) != len(cleaned):
            continue

        differences = sum(1 for a, b in zip(old, cleaned) if a != b)

        if differences <= 2:
            return True

    return False


def image_age_flags(img, now=None):
    """Flags an image whose own metadata says it was created long ago."""
    now = now or _now()

    try:
        exif = img.getexif()
        raw = exif.get(0x0132)                      # DateTime

        try:
            raw = exif.get_ifd(0x8769).get(0x9003) or raw   # DateTimeOriginal
        except Exception:
            pass

        if not raw:
            return []

        taken = datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S")

    except Exception:
        return []

    if taken < now - timedelta(days=_max_age_days()):
        return [
            f"The image file was created on {taken:%b %d, %Y}, "
            f"which is too long ago."
        ]

    return []


# =====================================================
# MAIN ENTRY POINT
# =====================================================

def analyze_receipt(upload, bank_reference="", exclude_id=None):
    """
    Returns {"sha", "phash", "hard": [...], "soft": [...]}
      hard = refuse the upload (duplicate / reused reference)
      soft = accept, but flag as 'not verified real' for the client and staff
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

    # the file content must really be a JPG / PNG / WEBP, whatever its name says
    if img.format not in ALLOWED_FORMATS:
        raise ReceiptError("Only image receipts (JPG, PNG, WEBP) are allowed.")

    sha = hashlib.sha256(raw).hexdigest()
    phash = _dhash(img)
    hard, soft = [], []

    # Only compare with savings receipts that were not rejected
    others = Transaction.objects.filter(txn_type="saving").exclude(status="rejected")

    if exclude_id:
        others = others.exclude(pk=exclude_id)

    ref = (bank_reference or "").strip()
    cleaned = clean_reference(ref)

    # earlier references with spaces / dashes removed and capitals, so
    # "1000 04-26" and "100004 26" cannot be used to dodge the check
    used_refs = (
        others
        .exclude(bank_reference__isnull=True)
        .exclude(bank_reference="")
        .annotate(
            ref_clean=Upper(
                Replace(
                    Replace(
                        Replace("bank_reference", Value(" ")),
                        Value("-"),
                    ),
                    Value("_"),
                )
            )
        )
    )

    # 1. Exact same file already used
    if others.filter(receipt_hash=sha).exists():
        hard.append("This receipt was already submitted.")

    # 2. Same bank reference / session ID already used
    if cleaned and used_refs.filter(ref_clean=cleaned).exists():
        hard.append("This bank reference was already used.")

    # 3. Near-identical image (re-saved, recompressed, tiny crop)
    for old in (
        others.exclude(receipt_phash="")
        .values_list("receipt_phash", flat=True)
        .distinct()
    ):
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

    if any(word in software for word in EDITOR_WORDS):
        soft.append(f"Image was edited in photo software ({software.title()}).")

    # 5. Too small / cropped to be a real receipt
    width, height = img.size

    if width < MIN_WIDTH or height < MIN_HEIGHT:
        soft.append("Image is too small or cropped to read.")

    # 5b. Does the layout look like a receipt at all?
    soft.extend(receipt_layout_flags(img))

    # 6. Image file created too long ago
    soft.extend(image_age_flags(img))

    # 7. Bank reference sanity and built-in date/time
    soft.extend(reference_flags(ref))

    # 8. Reference almost identical to ANY earlier reference
    #    (someone changing a digit or two to dodge the duplicate check)
    if len(cleaned) >= 12 and not hard:

        earlier = list(
            used_refs
            .order_by("-id")
            .values_list("ref_clean", flat=True)[:NEAR_DUPLICATE_SCAN]
        )

        if near_duplicate_reference(cleaned, earlier):
            soft.append(
                "The bank reference is almost identical to one already used."
            )

    return {"sha": sha, "phash": phash, "hard": hard, "soft": soft}
