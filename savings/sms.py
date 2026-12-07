
"""
RescueJah SMS and OTP Service
Robase API integration.

Uses Robase for OTP generation, SMS delivery and verification.
"""

import logging
import os

import requests

log = logging.getLogger(__name__)

ROBASE_BASE_URL = "https://api.robase.dev/v1"
TIMEOUT = 20


def to_international(phone):
    """
    Convert Nigerian phone numbers to E.164 format.

    08012345678   -> +2348012345678
    2348012345678 -> +2348012345678
    +2348012345678 -> +2348012345678
    """

    digits = "".join(
        ch for ch in str(phone or "") if ch.isdigit()
    )

    if not digits:
        return ""

    if digits.startswith("0") and len(digits) == 11:
        digits = "234" + digits[1:]

    if not 10 <= len(digits) <= 15:
        return ""

    return "+" + digits


def _headers():
    api_key = os.getenv("ROBASE_API_KEY", "").strip()

    if not api_key:
        log.error("ROBASE_API_KEY is not configured.")
        return None

    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def send_otp(phone, ttl_seconds=900):
    """
    Request Robase to generate and send a six-digit OTP.

    Returns:
        {"otp_id": "..."} on success.
        None on failure.
    """

    headers = _headers()

    if not headers:
        return None

    recipient = to_international(phone)

    if not recipient:
        log.error("Invalid OTP recipient phone number.")
        return None

    payload = {
        "phone_number": recipient,
        "code_length": 6,
        "ttl_seconds": ttl_seconds,
    }

    try:
        response = requests.post(
            f"{ROBASE_BASE_URL}/otp/send",
            headers=headers,
            json=payload,
            timeout=TIMEOUT,
        )

        if response.status_code not in (200, 201):
            log.error(
                "Robase OTP send failed. HTTP %s: %s",
                response.status_code,
                response.text[:500],
            )
            return None

        result = response.json()

        otp_id = result.get("otp_id") or result.get("id")

        if not otp_id:
            log.error("Robase OTP response did not contain an OTP ID.")
            return None

        log.info("Robase OTP request accepted.")

        return {
            "otp_id": str(otp_id),
        }

    except requests.RequestException as exc:
        log.error(
            "Robase OTP connection failed: %s",
            type(exc).__name__,
        )
        return None

    except (ValueError, TypeError):
        log.error("Invalid Robase OTP response.")
        return None


def verify_otp(otp_id, code):
    """
    Verify the code entered by the client through Robase.

    Returns True only when Robase confirms verification.
    """

    headers = _headers()

    if not headers:
        return False

    otp_id = str(otp_id or "").strip()
    code = str(code or "").strip()

    if not otp_id or len(code) != 6 or not code.isdigit():
        return False

    payload = {
        "otp_id": otp_id,
        "code": code,
    }

    try:
        response = requests.post(
            f"{ROBASE_BASE_URL}/otp/verify",
            headers=headers,
            json=payload,
            timeout=TIMEOUT,
        )

        if response.status_code != 200:
            log.warning(
                "Robase OTP verification rejected. HTTP %s.",
                response.status_code,
            )
            return False

        result = response.json()

        verified = (
            result.get("verified") is True
            or result.get("status") in ("verified", "approved")
        )

        return verified

    except requests.RequestException as exc:
        log.error(
            "Robase OTP verification connection failed: %s",
            type(exc).__name__,
        )
        return False

    except (ValueError, TypeError):
        log.error("Invalid Robase verification response.")
        return False
