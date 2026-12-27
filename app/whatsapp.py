"""Twilio WhatsApp helpers; stored recipient numbers are Fernet-encrypted."""

import base64
import hashlib
import hmac
import os
import re
from urllib.parse import parse_qs
import httpx
from cryptography.fernet import Fernet, InvalidToken

def _phone_cipher(secret: str):
    if not secret:
        return None
    key = base64.urlsafe_b64encode(hashlib.sha256(("dellivery-phone-v1:" + secret).encode()).digest())
    return Fernet(key)

def encrypt_phone(value: str, secret: str) -> str | None:
    normalized = normalize_phone(value)
    cipher = _phone_cipher(secret)
    return cipher.encrypt(normalized.encode()).decode() if normalized and cipher else None

def decrypt_phone(token: str | None, secret: str) -> str | None:
    cipher = _phone_cipher(secret)
    if not token or not cipher:
        return None
    try:
        return normalize_phone(cipher.decrypt(token.encode()).decode())
    except (InvalidToken, ValueError, TypeError):
        return None

def normalize_phone(value: str) -> str | None:
    value = (value or "").strip()

    if value.lower().startswith("whatsapp:"):
        value = value[len("whatsapp:"):]

    digits = re.sub(r"\D", "", value)

    # Dellivery's primary market is India.
    if len(digits) == 10:
        digits = "91" + digits
    elif len(digits) == 12 and digits.startswith("91"):
        pass

    normalized = "+" + digits

    if not re.fullmatch(r"\+[1-9]\d{7,14}", normalized):
        return None

    return normalized


def phone_digest(value: str, secret: str) -> str | None:
    normalized = normalize_phone(value)
    if not normalized or not secret:
        return None
    return hmac.new(
        secret.encode(), normalized.encode(), hashlib.sha256
    ).hexdigest()


def parse_form(raw_body: bytes) -> dict:
    parsed = parse_qs(
        raw_body.decode("utf-8"),
        keep_blank_values=True,
    )
    return {key: values for key, values in parsed.items()}


def valid_twilio_signature(
    auth_token: str,
    url: str,
    params: dict,
    signature: str,
) -> bool:
    if not auth_token or not signature:
        return False

    message = url

    for key in sorted(params):
        values = params[key]
        if not isinstance(values, (list, tuple)):
            values = [values]

        for value in sorted(str(v) for v in values):
            message += key + value

    digest = hmac.new(
        auth_token.encode(),
        message.encode(),
        hashlib.sha1,
    ).digest()

    expected = base64.b64encode(digest).decode()

    return hmac.compare_digest(expected, signature)


def twiml(messages: list[str]) -> str:
    from xml.sax.saxutils import escape

    content = "".join(
        f"<Message><Body>{escape(str(message))}</Body></Message>"
        for message in messages
        if message
    )

    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{content}</Response>'
async def send_whatsapp_message(
    account_sid: str,
    auth_token: str,
    sender: str,
    recipient: str,
    body: str,
) -> str:
    """Send one WhatsApp message through the Twilio REST API."""

    if not all((account_sid, auth_token, sender, recipient, body)):
        raise ValueError("Missing Twilio message configuration")

    to_number = normalize_phone(recipient)
    from_number = normalize_phone(sender)

    if not to_number or not from_number:
        raise ValueError("Invalid WhatsApp phone number")

    url = (
        os.getenv("TWILIO_API_BASE", "https://api.twilio.com") + "/2010-04-01/Accounts/"
        f"{account_sid}/Messages.json"
    )

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            url,
            auth=(account_sid, auth_token),
            data={
                "From": f"whatsapp:{from_number}",
                "To": f"whatsapp:{to_number}",
                "Body": body,
            },
        )

        response.raise_for_status()
        payload = response.json()

    sid = payload.get("sid")
    if not sid:
        raise RuntimeError("Twilio did not return a message SID")

    return sid
