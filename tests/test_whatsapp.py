import base64
import hashlib
import hmac

from app.whatsapp import (
    normalize_phone,
    phone_digest,
    encrypt_phone,
    decrypt_phone,
    valid_twilio_signature,
    twiml,
)


def test_normalize_indian_phone_numbers():
    assert normalize_phone("9876543210") == "+919876543210"
    assert normalize_phone("+91 98765 43210") == "+919876543210"
    assert normalize_phone("whatsapp:+919876543210") == "+919876543210"


def test_invalid_phone_is_rejected():
    assert normalize_phone("hello") is None
    assert normalize_phone("123") is None


def test_phone_digest_is_canonical():
    assert phone_digest("9876543210", "test-secret") == phone_digest("+919876543210", "test-secret")
    assert phone_digest("9876543210", "secret-a") != phone_digest("9876543210", "secret-b")


def test_twilio_signature_validation():
    token = "test-auth-token"
    url = "https://example.com/webhooks/twilio/whatsapp"
    params = {
        "Body": ["Hello"],
        "From": ["whatsapp:+919876543210"],
        "MessageSid": ["SM123"],
    }

    message = url + "BodyHello" + "Fromwhatsapp:+919876543210" + "MessageSidSM123"
    digest = hmac.new(
        token.encode(),
        message.encode(),
        hashlib.sha1,
    ).digest()
    signature = base64.b64encode(digest).decode()

    assert valid_twilio_signature(token, url, params, signature)
    assert not valid_twilio_signature(token, url, params, "invalid")


def test_twiml_escapes_customer_text():
    result = twiml(["Hello <world> & welcome"])
    assert "&lt;world&gt; &amp; welcome" in result
    assert "<Message>" in result



def test_phone_encryption_round_trip_and_secret_isolation():
    token = encrypt_phone("9876543210", "encryption-secret")
    assert token
    assert decrypt_phone(token, "encryption-secret") == "+919876543210"
    assert decrypt_phone(token, "different-secret") is None
    assert "+919876543210" not in token
