
"""
RescueJah SMS Service
Robase API integration.

Sends SMS messages through Robase only.
No Twilio, Termii, or provider switching.
"""

import logging
import os

import requests

log = logging.getLogger(__name__)

ROBASE_API_URL = "https://api.robase.dev/v1/sms/send"
TIMEOUT = 15


def to_international(phone):
    """
    Convert phone numbers to international format.

    Nigerian examples:
    08012345678  -> +2348012345678
    2348012345678 -> +2348012345678
    +2348012345678 -> +2348012345678

    Other international numbers are preserved.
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


def send_sms(phone, text):
    """
    Send an SMS using Robase.

    Returns True when Robase accepts the message.
    Returns False when delivery cannot be requested.
    """

    api_key = os.getenv("ROBASE_API_KEY", "").strip()

    if not api_key:
        log.error("ROBASE_API_KEY is not configured.")
        return False

    recipient = to_international(phone)

    if not recipient or not text:
        log.error("Invalid SMS recipient or empty message.")
        return False

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    payload = {
        "phone_number": recipient,
        "message": str(text),
    }

    try:
        response = requests.post(
            ROBASE_API_URL,
            headers=headers,
            json=payload,
            timeout=TIMEOUT,
        )

        if 200 <= response.status_code < 300:
            try:
                result = response.json()
            except ValueError:
                log.error("Robase returned an invalid JSON response.")
                return False

            if result.get("id"):
                log.info(
                    "Robase accepted SMS. Message ID: %s",
                    result["id"],
                )
                return True

            log.error("Robase response did not contain a message ID.")
            return False

        log.error(
    "Robase SMS request failed. HTTP status: %s. Response: %s",
    response.status_code,
    response.text[:500],
)
        return False

    except requests.RequestException as exc:
        log.error(
            "Robase connection failed: %s",
            type(exc).__name__,
        )
        return False

    except Exception:
        log.exception("Unexpected error while sending SMS.")
        return False
