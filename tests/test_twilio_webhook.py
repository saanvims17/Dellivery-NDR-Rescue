import asyncio
import hashlib
import hmac
import json
import sqlite3
from urllib.parse import urlencode

import httpx
import pytest

import app.main as main
from app.whatsapp import phone_digest


def make_signature(token, url, params):
    message = url
    for key in sorted(params):
        for value in sorted(params[key]):
            message += key + value

    digest = hmac.new(
        token.encode(),
        message.encode(),
        hashlib.sha1,
    ).digest()

    import base64
    return base64.b64encode(digest).decode()


def test_twilio_webhook_valid_request_and_duplicate(monkeypatch):
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("""
        CREATE TABLE conv (
            id TEXT PRIMARY KEY,
            awb TEXT NOT NULL,
            data TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE optout (
            phone TEXT PRIMARY KEY
        )
    """)
    db.execute("""
        CREATE TABLE twilio_messages (
            sid TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            received_at REAL NOT NULL
        )
    """)

    monkeypatch.setattr(main, "db", db)
    monkeypatch.setattr(main, "TWILIO_AUTH_TOKEN", "test-token")
    monkeypatch.setattr(
        main, "TWILIO_PUBLIC_BASE_URL", "https://example.com"
    )
    monkeypatch.setattr(main, "PHONE_HASH_SECRET", "test-phone-secret")

    cid = "twilio-webhook-test"
    sender = "whatsapp:+919876543210"

    conversation = {
        "id": cid,
        "awb": "TEST123",
        "phone": phone_digest(sender, "test-phone-secret"),
        "status": "handoff",
        "chat": [],
        "timeline": [],
    }

    main.save(conversation)
    main.CONVERSATION_KEYS[cid] = "test-tms-key"

    params = {
        "From": [sender],
        "To": ["whatsapp:+14155238886"],
        "Body": ["Hello"],
        "MessageSid": ["SM-test-unique-001"],
    }

    url = "https://example.com/webhooks/twilio/whatsapp"
    signature = make_signature("test-token", url, params)
    body = urlencode({k: v[0] for k, v in params.items()})

    async def exercise():
        transport = httpx.ASGITransport(app=main.app)
    
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
    
            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Twilio-Signature": signature,
            }
    
            first = await client.post(
                "/webhooks/twilio/whatsapp",
                content=body,
                headers=headers,
            )
    
            assert first.status_code == 200
            assert "<Response>" in first.text
            assert "support team" in first.text.lower()
    
            # Twilio retry: same SID must not process the message again.
            duplicate = await client.post(
                "/webhooks/twilio/whatsapp",
                content=body,
                headers=headers,
            )
    
            assert duplicate.status_code == 200
            assert duplicate.text == first.text
    
            invalid = await client.post(
                "/webhooks/twilio/whatsapp",
                content=body,
                headers={
                    **headers,
                    "X-Twilio-Signature": "invalid",
                },
            )
    
            assert invalid.status_code == 401

    asyncio.run(exercise())
    count = db.execute(
        "SELECT COUNT(*) FROM twilio_messages"
    ).fetchone()[0]

    saved = main._decode_conversation(
        db.execute(
            "SELECT data FROM conv WHERE id = ?", (cid,)
        ).fetchone()[0]
    )

    assert count == 1
    assert len(saved["chat"]) == 2
    assert saved["chat"][0]["who"] == "customer"
    assert saved["chat"][1]["who"] == "agent"

    db.close()
    main.CONVERSATION_KEYS.pop(cid, None)
