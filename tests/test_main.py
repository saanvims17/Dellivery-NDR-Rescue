import asyncio

from app import main


def test_reminder_uses_one_outbound_delivery_path(monkeypatch):
    conversation = {
        "id": "c1",
        "status": "open",
        "reminded": False,
        "chat": [],
        "timeline": [],
    }
    saved = []
    pushes = []

    monkeypatch.setattr(main, "load", lambda _cid: conversation)
    monkeypatch.setattr(main, "save", lambda value: saved.append(value.copy()))

    async def fake_say(_conversation, key):
        assert key == "remind"
        return [{"text": "One reminder"}]

    async def fake_push(_conversation, messages):
        assert saved and saved[0]["reminded"] is True
        pushes.append(messages)
        return "web_only"

    monkeypatch.setattr(main, "say", fake_say)
    monkeypatch.setattr(main, "push", fake_push)

    asyncio.run(main.remind("c1"))

    assert len(pushes) == 1
    assert pushes == [["One reminder"]]
    assert conversation["reminded"] is True
    assert any(item.get("category") == "reminder_sent" for item in conversation["timeline"])
    assert saved


def test_eval_start_contract_is_preserved(monkeypatch):
    from app.main import Start

    monkeypatch.setattr(main, "EVAL_ENABLED", True)

    async def fake_create(awb, key):
        assert awb == "AWB-1"
        assert key == "sandbox-key"
        return (
            {"id": "conversation-1", "status": "open", "chat": []},
            [{"text": "Welcome"}],
        )

    monkeypatch.setattr(main, "create", fake_create)
    result = asyncio.run(main.start(Start(awb="AWB-1", tms_api_key="sandbox-key")))
    assert result == {
        "conversation_id": "conversation-1",
        "messages": [{"text": "Welcome"}],
    }


def test_eval_message_contract_waits_for_receive(monkeypatch):
    from app.main import Msg

    monkeypatch.setattr(main, "EVAL_ENABLED", True)
    called = []

    async def fake_receive(cid, text):
        called.append((cid, text))
        return [{"text": "Confirmed"}]

    monkeypatch.setattr(main, "receive", fake_receive)
    result = asyncio.run(main.eval_message("conversation-1", Msg(text="YES")))
    assert called == [("conversation-1", "YES")]
    assert result == {"messages": [{"text": "Confirmed"}]}


def test_awb_lookup_falls_back_to_documented_shipment_resource():
    calls = []

    class FakeTMS:
        async def call(self, method, path, body=None, idem=None):
            calls.append((method, path))
            return {}

        async def get_shipments(self, awb):
            calls.append(("GET_SHIPMENT", awb))
            return {
                "awb": awb,
                "ndr": {"reason_code": "ADDRESS_ISSUE"},
            }

    event = asyncio.run(main.fetch_ndr_event(FakeTMS(), "AWB-2"))
    assert event["reason_code"] == "ADDRESS_ISSUE"
    assert calls == [
        ("GET", "/v1/ndr?awb=AWB-2"),
        ("GET_SHIPMENT", "AWB-2"),
    ]



def test_require_tms_key_reads_environment_at_request_time(monkeypatch):
    monkeypatch.setattr(main, "KEY", "")
    monkeypatch.setenv("TMS_KEY", "  refreshed-sandbox-key  ")

    assert main.require_tms_key() == "refreshed-sandbox-key"
    assert main.KEY == "refreshed-sandbox-key"


def test_require_tms_key_rejects_blank_runtime_environment(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(main, "KEY", "stale-cached-key")
    monkeypatch.setenv("TMS_KEY", "   ")

    try:
        main.require_tms_key()
    except HTTPException as exc:
        assert exc.status_code == 503
        assert exc.detail == "TMS integration is not configured"
    else:
        raise AssertionError("blank TMS_KEY must be rejected")


def test_conversation_key_falls_back_to_runtime_tms_key(monkeypatch):
    monkeypatch.setattr(main, "KEY", "")
    monkeypatch.setattr(main, "CONVERSATION_KEYS", {})
    monkeypatch.setenv("TMS_KEY", "runtime-sandbox-key")

    assert main.get_conversation_key("missing-conversation") == "runtime-sandbox-key"


def test_customer_chat_requires_capability_token(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(main, "PHONE_HASH_SECRET", "test-secret")
    token = main.chat_token("conversation-1")
    main.require_chat_access("conversation-1", token)
    for supplied in ("", "wrong-token"):
        try:
            main.require_chat_access("conversation-1", supplied)
        except HTTPException as exc:
            assert exc.status_code == 404
        else:
            raise AssertionError("invalid customer chat capability was accepted")


def test_ops_authentication_rate_limits_failed_attempts(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request
    monkeypatch.setattr(main, "OPS", "correct-password")
    monkeypatch.setattr(main, "_OPS_FAILURES", {})
    scope = {"type": "http", "client": ("127.0.0.1", 1234), "headers": []}
    request = Request(scope)
    for _ in range(10):
        try:
            main.ops("wrong-password", request)
        except HTTPException as exc:
            assert exc.status_code == 401
    try:
        main.ops("wrong-password", request)
    except HTTPException as exc:
        assert exc.status_code == 429
    else:
        raise AssertionError("operations authentication was not throttled")


def test_conversation_data_is_encrypted_at_rest(monkeypatch):
    monkeypatch.setattr(main, "PHONE_HASH_SECRET", "stable-test-secret")
    payload = {
        "id": "conversation-enc",
        "awb": "AWB-ENC",
        "address": {"line1": "24 MG Road", "pincode": "560038"},
        "chat": [{"who": "customer", "text": "my address is 24 MG Road"}],
    }
    stored = main._encode_conversation(payload)
    assert stored.startswith("enc:")
    assert "24 MG Road" not in stored
    assert main._decode_conversation(stored) == payload



def test_remind_due_skips_conversations_waiting_for_confirmation(monkeypatch):
    conversation = {
        "id": "pending-address",
        "status": "open",
        "pending": ("address", {"city": "bengaluru"}),
        "chat": [{"who": "agent", "at": 1}],
    }
    monkeypatch.setattr(main, "everything", lambda: [conversation])
    assert main.remind_due(10**12) == []


def test_remind_rechecks_pending_confirmation_before_sending(monkeypatch):
    conversation = {
        "id": "pending-address",
        "status": "open",
        "pending": ("address", {"city": "bengaluru"}),
        "reminded": False,
        "chat": [{"who": "agent", "text": "Confirm address"}],
        "timeline": [],
    }
    pushes = []
    monkeypatch.setattr(main, "load", lambda _cid: conversation)

    async def unexpected_say(*_args):
        raise AssertionError("reminder must not be generated while confirmation is pending")

    async def fake_push(*_args):
        pushes.append(True)

    monkeypatch.setattr(main, "say", unexpected_say)
    monkeypatch.setattr(main, "push", fake_push)
    asyncio.run(main.remind("pending-address"))

    assert pushes == []
    assert conversation["reminded"] is False


def test_push_refuses_to_send_after_phone_hash_is_opted_out(monkeypatch):
    from app.whatsapp import phone_digest

    monkeypatch.setattr(main, "PHONE_HASH_SECRET", "stop-test-secret")
    sender = "+919876500001"
    phone_hash = phone_digest(sender, main.PHONE_HASH_SECRET)
    main.db.execute("INSERT OR IGNORE INTO optout (phone) VALUES (?)", (phone_hash,))
    sent = []

    async def fake_send(*args):
        sent.append(args)
        return "SM-test"

    monkeypatch.setattr(main, "send_whatsapp_message", fake_send)
    conversation = {
        "id": "stop-guard-test",
        "phone": phone_hash,
        "phone_ciphertext": "encrypted-recipient",
        "status": "open",
    }

    result = asyncio.run(main.push(conversation, ["A delayed message"]))

    assert result == "skipped_opted_out"
    assert sent == []


def test_twilio_stop_is_persisted_even_without_matching_conversation(monkeypatch):
    from urllib.parse import urlencode
    from starlette.requests import Request
    import uuid

    monkeypatch.setattr(main, "TWILIO_AUTH_TOKEN", "test-auth-token")
    monkeypatch.setattr(main, "TWILIO_PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setattr(main, "PHONE_HASH_SECRET", "stop-webhook-secret")
    monkeypatch.setattr(main, "valid_twilio_signature", lambda *_args: True)

    sender = "whatsapp:+919876500002"
    message_sid = "SM" + uuid.uuid4().hex
    body = urlencode({
        "From": sender,
        "Body": "STOP",
        "MessageSid": message_sid,
    }).encode()

    async def make_request():
        async def receive_body():
            return {"type": "http.request", "body": body, "more_body": False}

        request = Request(
            {
                "type": "http",
                "method": "POST",
                "scheme": "https",
                "path": "/webhooks/twilio/whatsapp",
                "query_string": b"",
                "headers": [(b"x-twilio-signature", b"test-signature")],
                "server": ("example.test", 443),
                "client": ("127.0.0.1", 1234),
            },
            receive_body,
        )
        return await main.twilio_whatsapp(request)

    response = asyncio.run(make_request())
    assert response.status_code == 200
    assert "opted out" in response.body.decode().lower()

    from app.whatsapp import phone_digest
    sender_hash = phone_digest(sender, main.PHONE_HASH_SECRET)
    assert main.db.execute(
        "SELECT 1 FROM optout WHERE phone = ?",
        (sender_hash,),
    ).fetchone()

    # Twilio retries with the same SID must replay the acknowledgement.
    replay = asyncio.run(make_request())
    assert replay.body == response.body


def test_health_endpoint_is_lightweight_liveness_check():
    assert main.health() == {"status": "ok"}


def test_readiness_reports_dependencies_without_exposing_secrets(monkeypatch):
    monkeypatch.setattr(main, "TWILIO_AUTH_TOKEN", "secret-token")
    monkeypatch.setattr(main, "TWILIO_PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setattr(main, "PHONE_HASH_SECRET", "hash-secret")
    monkeypatch.setattr(main, "TWILIO_ACCOUNT_SID", "AC-secret")
    monkeypatch.setattr(main, "KEY", "tms-secret")
    monkeypatch.setattr(main, "SEND_REAL", False)
    monkeypatch.setattr(main, "POLL_ENABLED", False)

    result = main.readiness()

    assert result == {
        "status": "ready",
        "database": "ok",
        "tms_configured": True,
        "twilio_configured": True,
        "real_customer_messaging": False,
        "polling_enabled": False,
    }
    assert "secret-token" not in str(result)
    assert "hash-secret" not in str(result)
    assert "tms-secret" not in str(result)


def test_readiness_reports_database_failure(monkeypatch):
    class BrokenDB:
        def execute(self, *_args):
            raise main.sqlite3.OperationalError("database unavailable")

    monkeypatch.setattr(main, "db", BrokenDB())
    result = main.readiness()
    assert result["status"] == "degraded"
    assert result["database"] == "error"
