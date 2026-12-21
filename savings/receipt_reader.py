"""
savings/receipt_reader.py

Reads the words printed on a receipt image, so the client no longer types the
Session ID / Transaction No.

How it works
  1. The image is shrunk (the free OCR.space plan accepts files up to 1MB)
     and sent to the OCR.space service.
  2. The text that comes back is searched for the bank reference, the amounts
     and the account number.
  3. views.read_receipt() passes the reference to analyze_receipt() (duplicate
     and fake-reference checks) and adds the flags from reader_flags() here.

Setup (Render > Environment)
  OCR_SPACE_API_KEY = your key from https://ocr.space/ocrapi (free plan works)

Without the key the reader is switched OFF: nothing is read and nothing extra
is flagged, so the site keeps working. If the key is set but the service is
down or cannot read the picture, the receipt is flagged for staff to check.

Privacy: the receipt image is sent to OCR.space to be read.
"""
import io
import os
import re
from decimal import Decimal, InvalidOperation

import requests
from PIL import Image

OCR_URL = "https://api.ocr.space/parse/image"
OCR_TIMEOUT_SECONDS = 25
OCR_MAX_BYTES = 1000 * 1024          # free plan limit is 1024KB


# =====================================================
# TALKING TO THE OCR SERVICE
# =====================================================

def _shrink(raw):
    """JPEG copy of the image that fits the OCR size limit, or None."""
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        return None

    for width, quality in ((1600, 80), (1400, 70), (1200, 60), (1000, 55)):

        copy = img.copy()

        if copy.width > width:
            copy.thumbnail((width, width * 4))

        out = io.BytesIO()
        copy.save(out, format="JPEG", quality=quality, optimize=True)

        if out.tell() <= OCR_MAX_BYTES:
            return out.getvalue()

    return None


def read_text(upload):
    """
    The text printed on the receipt image.

    Returns None when the reader is switched off (no OCR_SPACE_API_KEY),
    "" when it could not read the image, or the text.
    """
    key = os.getenv("OCR_SPACE_API_KEY", "").strip()

    if not key:
        return None

    try:
        upload.seek(0)
        raw = upload.read()
        upload.seek(0)

        small = _shrink(raw)

        if small is None:
            return ""

        response = requests.post(
            OCR_URL,
            data={
                "apikey": key,
                "language": "eng",
                "OCREngine": "2",
                "scale": "true",
                "isOverlayRequired": "false",
            },
            files={"file": ("receipt.jpg", small, "image/jpeg")},
            timeout=OCR_TIMEOUT_SECONDS,
        )

        data = response.json()

        if data.get("IsErroredOnProcessing"):
            return ""

        return "\n".join(
            part.get("ParsedText", "") for part in data.get("ParsedResults", [])
        ).strip()

    except Exception:
        return ""

    finally:
        try:
            upload.seek(0)
        except Exception:
            pass


# =====================================================
# READING THE TEXT (pure functions)
# =====================================================

_LONG_NUMBER = re.compile(r"\d(?:[\d \-]{17,}\d)")

_LABELLED = re.compile(
    r"(?:session\s*id|transaction\s*(?:no\.?|number|id|ref(?:erence)?)|"
    r"reference(?:\s*(?:no\.?|number))?|ref\s*no\.?)"
    r"\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{7,})",
    re.IGNORECASE,
)

_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{1,2}|\d{3,}")


def find_reference(text):
    """
    The bank reference on the receipt, without spaces or dashes, or "".
    Bank session IDs are 30 digits. Other receipts show a labelled reference.
    """
    if not text:
        return ""

    # long digit runs (session IDs), even when the reader split them with spaces
    best = ""

    for match in _LONG_NUMBER.finditer(text):

        digits = re.sub(r"\D", "", match.group())

        if 20 <= len(digits) <= 40 and (len(digits) == 30 or not best):
            best = digits

            if len(digits) == 30:
                break

    if best:
        return best

    # a labelled reference: "Transaction No: 2305..."
    for match in _LABELLED.finditer(text):

        token = match.group(1).strip("-/")

        # a bare 10-digit number is an account number, not a reference
        if token.isdigit() and len(token) <= 11:
            continue

        if any(ch.isdigit() for ch in token):
            return token.upper()

    return ""


def find_amounts(text):
    """Every amount-like number printed on the receipt, as Decimals."""
    found = set()

    for match in _NUMBER.finditer(text or ""):
        try:
            found.add(Decimal(match.group().replace(",", "")).quantize(Decimal("0.01")))
        except (InvalidOperation, ValueError):
            continue

    return found


def reader_flags(text, amount, reference, account):
    """
    Reasons staff should look at a receipt closely. Never refuses an upload.
    text is None when the reader is switched off.
    """
    if text is None:
        return []

    if not text.strip():
        return ["The receipt could not be read automatically. Staff will check it by hand."]

    flags = []

    if not reference:
        flags.append(
            "No bank reference (session ID or transaction number) was found on the receipt."
        )

    if amount is not None and amount not in find_amounts(text):
        flags.append(f"The amount on the receipt does not match ₦{amount:,.2f}.")

    if account and account not in re.sub(r"\D", "", text):
        flags.append("The Rescue Jah account number was not found on the receipt.")

    return flags
