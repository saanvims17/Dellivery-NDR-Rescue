
import asyncio
import hashlib
import hmac

from app.agent import handle, parse_requested_date, valid_webhook_signature


class Fake:
    def __init__(self):
        self.writes = []

    async def write(self, *args):
        self.writes.append(args)

    async def call(self, *args):
        return {"serviceable": True}


class FailingWrite:
    async def write(self, *args):
        raise RuntimeError("TMS unavailable")

    async def call(self, *args):
        return {"serviceable": True}


def make_conversation(**overrides):
    """Create a standard conversation fixture."""
    conversation = {
        "awb": "A",
        "brand": "B",
        "city": "Pune",
        "lang": 0,
        "status": "open",
        "pending": None,
        "timeline": [],
    }

    conversation.update(overrides)
    return conversation


def run(*turns):
    """Run a sequence of customer messages against a fake TMS."""
    tms = Fake()
    conversation = make_conversation()

    async def go():
        outputs = []

        for message in turns:
            outputs.append(
                await handle(conversation, message, tms)
            )

        return outputs

    outputs = asyncio.run(go())

    return conversation, tms.writes, outputs


# ---------------------------------------------------------
# Basic conversation and confirmation tests
# ---------------------------------------------------------

def test_delivery_request_returns_prompt():
    conversation, writes, outputs = run("hello")

    assert outputs[0]
    assert "delivery" in outputs[0][0]["text"].lower()
    assert writes == []


def test_write_only_after_yes_and_only_once():
    conversation, writes, outputs = run(
        "day after tomorrow evening",
        "yes",
        "yes"
    )

    assert len(writes) == 1
    assert writes[0][1] == "reattempt"
    assert conversation["status"] == "resolved"
    assert conversation["pending"] is None


def test_no_cancels_pending_action():
    conversation, writes, outputs = run(
        "day after tomorrow evening",
        "no"
    )

    assert writes == []
    assert conversation["pending"] is None
    assert conversation["status"] == "open"


def test_online_payment_requires_confirmation():
    conversation, writes, outputs = run(
        "I want to pay online"
    )

    assert writes == []
    assert conversation["pending"][0] == "payment-mode"


def test_return_requires_confirmation():
    conversation, writes, outputs = run(
        "I want to return this order"
    )

    assert writes == []
    assert conversation["pending"][0] == "rto"


def test_confirmation_writes_return_action():
    conversation, writes, outputs = run(
        "return",
        "yes"
    )

    assert len(writes) == 1
    assert writes[0][1] == "rto"
    assert conversation["status"] == "resolved"


# ---------------------------------------------------------
# STOP and opt-out tests
# ---------------------------------------------------------

def test_stop_opts_out_even_during_takeover():
    conversation = make_conversation(status="human")
    tms = Fake()

    asyncio.run(
        handle(conversation, "STOP", tms)
    )

    assert conversation["status"] == "opted_out"
    assert conversation["pending"] is None
    assert len(tms.writes) == 1
    assert tms.writes[0][1] == "opt-out"


def test_stop_remains_effective_when_tms_fails():
    conversation = make_conversation(
        pending=("reattempt", {"slot": "evening"})
    )

    outputs = asyncio.run(
        handle(conversation, "STOP", FailingWrite())
    )

    assert conversation["status"] == "opted_out"
    assert conversation["pending"] is None
    assert outputs[0]["text"] == (
        "You are opted out. We will not message you again."
    )

    assert (
        "system",
        "tms_optout_sync_failed"
    ) in conversation["timeline"]


def test_opted_out_customer_cannot_continue():
    conversation = make_conversation(status="opted_out")
    tms = Fake()

    outputs = asyncio.run(
        handle(conversation, "day after tomorrow evening", tms)
    )

    assert outputs == []
    assert tms.writes == []
    assert conversation["status"] == "opted_out"


def test_stop_message_variations():
    for message in (
        "STOP",
        "stop messaging",
        "stop sending",
        "message mat bhej",
    ):
        conversation = make_conversation()
        tms = Fake()

        asyncio.run(
            handle(conversation, message, tms)
        )

        assert conversation["status"] == "opted_out"


# ---------------------------------------------------------
# Abuse and refund handling
# ---------------------------------------------------------

def test_abuse_is_not_opt_out():
    conversation, writes, outputs = run(
        "stop wasting my time you idiots"
    )

    assert conversation["status"] == "closed"
    assert writes == []


def test_abusive_message_closes_conversation():
    conversation, writes, outputs = run("you are useless")

    assert conversation["status"] == "closed"
    assert writes == []


def test_refund_request_does_not_write_to_tms():
    conversation, writes, outputs = run(
        "I want a refund"
    )

    assert writes == []
    assert conversation["status"] == "open"
    assert "refund" in outputs[0][0]["text"].lower()


# ---------------------------------------------------------
# Pincode and address tests
# ---------------------------------------------------------

def test_serviceable_pincode_requires_confirmation():
    conversation = make_conversation(
        address={
            "line1": "MG Road",
            "landmark": "Near Metro"
        }
    )

    tms = Fake()

    asyncio.run(
        handle(conversation, "560001", tms)
    )

    assert conversation["pending"] is not None
    assert conversation["pending"][0] == "address"
    assert tms.writes == []


def test_pincode_confirmation_writes_address():
    conversation = make_conversation(
        address={
            "line1": "MG Road",
            "landmark": "Near Metro"
        }
    )

    tms = Fake()

    async def go():
        await handle(conversation, "560001", tms)
        await handle(conversation, "yes", tms)

    asyncio.run(go())

    assert len(tms.writes) == 1
    assert tms.writes[0][1] == "address"
    assert tms.writes[0][2]["pincode"] == "560001"
    assert conversation["status"] == "resolved"


def test_unserviceable_pincode_does_not_write():
    class UnserviceableTMS(Fake):
        async def call(self, *args):
            return {"serviceable": False}

    conversation = make_conversation(
        address={"line1": "MG Road", "landmark": ""}
    )

    tms = UnserviceableTMS()

    outputs = asyncio.run(
        handle(conversation, "560001", tms)
    )

    assert conversation["pending"] is None
    assert tms.writes == []
    assert "pincode" in outputs[0]["text"].lower()


def test_invalid_pincode_does_not_write():
    conversation = make_conversation(
        address={"line1": "MG Road", "landmark": ""}
    )

    tms = Fake()

    outputs = asyncio.run(
        handle(conversation, "12345", tms)
    )

    assert conversation["pending"] is None
    assert tms.writes == []
    assert "pincode" in outputs[0]["text"].lower()


# ---------------------------------------------------------
# Delivery scheduling tests
# ---------------------------------------------------------

def test_day_after_tomorrow_evening_creates_reattempt():
    conversation, writes, outputs = run("day after tomorrow evening")

    assert conversation["pending"] is not None

    action, body = conversation["pending"]

    assert action == "reattempt"
    assert body["slot"] == "evening"
    assert body["note"] == "customer request"
    assert writes == []


def test_day_after_tomorrow_morning_creates_morning_slot():
    conversation, writes, outputs = run("day after tomorrow morning")

    action, body = conversation["pending"]

    assert action == "reattempt"
    assert body["slot"] == "morning"
    assert writes == []


def test_today_afternoon_creates_afternoon_slot():
    conversation, writes, outputs = run("today afternoon")

    action, body = conversation["pending"]

    assert action == "reattempt"
    assert body["slot"] == "afternoon"


def test_day_after_tomorrow_is_recognized():
    conversation, writes, outputs = run(
        "day after tomorrow evening"
    )

    action, body = conversation["pending"]

    assert action == "reattempt"
    assert body["slot"] == "evening"


# ---------------------------------------------------------
# Webhook signature tests
# ---------------------------------------------------------

def test_valid_webhook_signature():
    secret = "test-secret"
    body = b'{"awb":"123"}'

    signature = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256
    ).hexdigest()

    assert valid_webhook_signature(
        secret,
        body,
        signature
    )


def test_invalid_webhook_signature():
    secret = "test-secret"
    body = b'{"awb":"123"}'

    assert not valid_webhook_signature(
        secret,
        body + b" ",
        "sha256=" + "0" * 64
    )


def test_missing_webhook_secret_is_rejected():
    body = b'{"awb":"123"}'

    assert not valid_webhook_signature(
        "",
        body,
        "sha256=" + "0" * 64
    )


def test_malformed_webhook_signature_is_rejected():
    assert not valid_webhook_signature(
        "test-secret",
        b'{"awb":"123"}',
        "invalid-signature"
    )


def test_non_hex_webhook_signature_is_rejected():
    assert not valid_webhook_signature(
        "test-secret",
        b'{"awb":"123"}',
        "sha256=" + "z" * 64
    )


def test_webhook_signature_rejects_non_bytes_body():
    assert not valid_webhook_signature(
        "test-secret",
        '{"awb":"123"}',
        "sha256=" + "0" * 64
    )

# ---------------------------------------------------------
# Date parser regression tests
# Reference date: Saturday, 26 December 2026
# ---------------------------------------------------------

from datetime import date


def test_monday_is_recognized():
    requested, recognized = parse_requested_date(
        "Monday evening", today=date(2026, 12, 26)
    )
    assert recognized is True
    assert requested == date(2026, 12, 28)


def test_sunday_is_rejected():
    requested, recognized = parse_requested_date(
        "Sunday morning", today=date(2026, 12, 26)
    )
    assert recognized is True
    assert requested is None


def test_tomorrow_sunday_is_rejected():
    requested, recognized = parse_requested_date(
        "tomorrow evening", today=date(2026, 12, 26)
    )
    assert recognized is True
    assert requested is None


def test_four_days_ahead_is_rejected():
    requested, recognized = parse_requested_date(
        "Wednesday evening", today=date(2026, 12, 26)
    )
    assert recognized is True
    assert requested is None


def test_day_after_tomorrow_is_allowed():
    requested, recognized = parse_requested_date(
        "day after tomorrow evening", today=date(2026, 12, 26)
    )
    assert recognized is True
    assert requested == date(2026, 12, 28)


def test_three_days_ahead_is_allowed():
    requested, recognized = parse_requested_date(
        "Tuesday evening", today=date(2026, 12, 26)
    )
    assert recognized is True
    assert requested == date(2026, 12, 29)


def test_ai_fallback_understands_ambiguous_reattempt(monkeypatch):
    async def fake_classifier(text):
        return {
            "intent": "reattempt",
            "date_expression": "day after tomorrow",
            "slot": "evening",
            "confidence": 0.96,
        }

    monkeypatch.setattr("app.agent.classify_intent", fake_classifier)
    monkeypatch.setattr(
        "app.agent.parse_requested_date",
        lambda text: parse_requested_date(text, today=date(2026, 12, 26)),
    )

    conversation = make_conversation()
    tms = Fake()

    asyncio.run(
        handle(conversation, "I can be home day after tomorrow after work", tms)
    )

    action, body = conversation["pending"]
    assert action == "reattempt"
    assert body["date"] == "2026-12-28"
    assert body["slot"] == "evening"
    assert tms.writes == []


def test_ai_payment_intent_still_requires_confirmation(monkeypatch):
    async def fake_classifier(text):
        return {
            "intent": "payment",
            "date_expression": "",
            "slot": "unknown",
            "confidence": 0.95,
        }

    monkeypatch.setattr("app.agent.classify_intent", fake_classifier)

    conversation = make_conversation()
    tms = Fake()

    asyncio.run(handle(conversation, "I prefer paying digitally", tms))

    assert conversation["pending"][0] == "payment-mode"
    assert tms.writes == []


def test_ai_failure_falls_back_without_tms_write(monkeypatch):
    async def fake_classifier(text):
        raise RuntimeError("API unavailable")

    monkeypatch.setattr("app.agent.classify_intent", fake_classifier)

    conversation = make_conversation()
    tms = Fake()

    outputs = asyncio.run(handle(conversation, "some unclear request", tms))

    assert outputs
    assert conversation["pending"] is None
    assert tms.writes == []


def test_sunday_reattempt_is_rejected():
    from datetime import date
    from app.agent import parse_requested_date

    # Saturday, 26 December 2026
    assert parse_requested_date("tomorrow", today=date(2026, 12, 26)) == (
        None, True
    )
    assert parse_requested_date(
        "tomorrow evening", today=date(2026, 12, 26)
    ) == (None, True)


def test_monday_reattempt_is_accepted():
    from datetime import date
    from app.agent import parse_requested_date

    assert parse_requested_date(
        "day after tomorrow", today=date(2026, 12, 26)
    ) == (date(2026, 12, 28), True)
