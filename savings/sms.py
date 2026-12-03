"""
savings/sms.py
Sends a text message through an SMS provider you configure with environment
variables on Render. Supports Termii (Nigeria) and Twilio.

  SMS_PROVIDER = termii   or   twilio

Termii:  TERMII_API_KEY, TERMII_SENDER_ID, optional TERMII_CHANNEL (default
         "generic"), optional TERMII_BASE_URL (default https://api.ng.termii.com)
Twilio:  TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and either TWILIO_FROM
         (a Twilio number, e.g. +1415...) or TWILIO_MESSAGING_SERVICE_SID

send_sms() returns True only when the provider accepted the message.
It never raises, so a provider outage cannot crash the reset page.
"""
import logging
import os

import requests

log = logging.getLogger(__name__)
TIMEOUT = 10


def to_international(phone):
    """
    Digits only, Nigerian style numbers made international:
    08012345678 -> 2348012345678. Numbers already starting with 234, or any
    other country code, are left as digits.
    """
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if digits.startswith("0") and len(digits) == 11:
        digits = "234" + digits[1:]
    return digits


def _send_termii(to, text):
    api_key = os.getenv("TERMII_API_KEY", "").strip()
    sender = os.getenv("TERMII_SENDER_ID", "").strip()
    if not api_key or not sender:
        log.warning("Termii is not configured")
        return False
    base = os.getenv("TERMII_BASE_URL", "https://api.ng.termii.com").rstrip("/")
    r = requests.post(
        f"{base}/api/sms/send",
        json={
            "to": to,
            "from": sender,
            "sms": text,
            "type": "plain",
            "channel": os.getenv("TERMII_CHANNEL", "generic").strip() or "generic",
            "api_key": api_key,
        },
        timeout=TIMEOUT,
    )
    if r.status_code == 200:
        return True
    log.error("Termii error %s: %s", r.status_code, r.text[:200])
    return False


def _send_twilio(to, text):
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    sender = os.getenv("TWILIO_FROM", "").strip()
    service = os.getenv("TWILIO_MESSAGING_SERVICE_SID", "").strip()
    if not sid or not token or not (sender or service):
        log.warning("Twilio is not configured")
        return False
    data = {"To": "+" + to, "Body": text}
    if service:
        data["MessagingServiceSid"] = service
    else:
        data["From"] = sender
    r = requests.post(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=data,
        auth=(sid, token),
        timeout=TIMEOUT,
    )
    if r.status_code in (200, 201):
        return True
    log.error("Twilio error %s: %s", r.status_code, r.text[:200])
    return False


def send_sms(phone, text):
    provider = os.getenv("SMS_PROVIDER", "").strip().lower()
    to = to_international(phone)
    if not provider or not to:
        return False
    try:
        if provider == "termii":
            return _send_termii(to, text)
        if provider == "twilio":
            return _send_twilio(to, text)
        log.warning("Unknown SMS_PROVIDER: %s", provider)
    except Exception as exc:
        log.error("SMS send failed: %s", exc)
    return False