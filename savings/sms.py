
"""
RescueJah SMS Service
Robase OTP API integration.

SMS-only authentication.
No Twilio, Termii, or provider switching.
"""

import logging
import os
import requests

log = logging.getLogger(__name__)

ROBASE_BASE_URL = "https://api.robase.dev/v1"
OTP_SEND_URL = f"{ROBASE_BASE_URL}/otp/send"
OTP_VERIFY_URL = f"{ROBASE_BASE_URL}/otp/verify"

TIMEOUT = 15
OTP_LENGTH = 6
OTP_TTL_SECONDS = 900


def to_international(phone):
    """Convert Nigerian numbers to E.164 format."""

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


def get_headers():
    """Build authenticated Robase headers."""

    api_key = os.getenv("ROBASE_API_KEY", "").strip()

    if not api_key:
        log.error("ROBASE_API_KEY is not configured.")
        return None

    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def send_otp(phone):
    """
    Request a six-digit SMS OTP from Robase.

    Returns:
        {
            "success": True,
            "otp_id": "..."
        }

    or:
        {
            "success": False,
            "error": "..."
        }
    """

    recipient = to_international(phone)
    headers = get_headers()

    if not headers:
        return {"success": False, "error": "SMS service is not configured."}

    if not recipient:
        return {"success": False, "error": "Invalid phone number."}

    payload = {
        "phone_number": recipient,
        "code_length": OTP_LENGTH,
        "ttl_seconds": OTP_TTL_SECONDS,
    }

    try:
        response = requests.post(
            OTP_SEND_URL,
            headers=headers,
            json=payload,
            timeout=TIMEOUT,
        )

        try:
            result = response.json()
        except ValueError:
            result = {}

        if not response.ok:
            log.error(
                "Robase OTP send failed. HTTP %s: %s",
                response.status_code,
                str(result)[:500],
            )
            return {
                "success": False,
                "error": "Unable to send verification code."
            }

        otp_id = result.get("otp_id") or result.get("id")

        if not otp_id:
            log.error("Robase OTP response did not contain an OTP ID.")
            return {
                "success": False,
                "error": "Invalid response from SMS provider."
            }

        log.info("Robase OTP request accepted.")

        return {
            "success": True,
            "otp_id": otp_id,
        }

    except requests.RequestException as exc:
        log.error("Robase connection failed: %s", type(exc).__name__)

        return {
            "success": False,
            "error": "SMS service temporarily unavailable."
        }


def verify_otp(otp_id, code):
    """
    Verify the OTP using Robase.

    Returns True only when Robase confirms verification.
    """

    headers = get_headers()

    if not headers or not otp_id or not code:
        return False

    payload = {
        "otp_id": str(otp_id),
        "code": str(code).strip(),
    }

    try:
        response = requests.post(
            OTP_VERIFY_URL,
            headers=headers,
            json=payload,
            timeout=TIMEOUT,
        )

        try:
            result = response.json()
        except ValueError:
            result = {}

        if not response.ok:
            log.warning(
                "Robase OTP verification failed. HTTP %s.",
                response.status_code,
            )
            return False

        verified = (
            result.get("verified") is True
            or result.get("status") in ("approved", "verified")
        )

        return verified

    except requests.RequestException as exc:
        log.error("Robase verification connection failed: %s",
                  type(exc).__name__)
        return False
