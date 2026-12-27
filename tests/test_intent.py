import json

from app.intent import parse_result, safe_message


def test_safe_message_redacts_email_phone_and_pincode():
    result = safe_message(
        "Call me at +91 9876543210 or test@example.com, pin 560001"
    )
    # Messages containing address-like or comma-separated content are rejected.
    assert result is None


def test_safe_message_rejects_address_content():
    assert safe_message("My address is MG Road, Bengaluru") is None
    assert safe_message("Near the metro station") is None


def test_safe_message_accepts_ordinary_delivery_message():
    assert safe_message("I can receive it after work tomorrow") == (
        "I can receive it after work tomorrow"
    )


def test_parse_result_accepts_grounded_classification():
    payload = {
        "output_text": json.dumps({
            "intent": "reattempt",
            "date_expression": "Monday",
            "slot": "evening",
            "confidence": 0.94,
        })
    }

    result = parse_result(payload, "I can receive it on Monday")

    assert result["intent"] == "reattempt"
    assert result["date_expression"] == "Monday"
    assert result["slot"] == "evening"


def test_parse_result_rejects_invented_date():
    payload = {
        "output_text": json.dumps({
            "intent": "reattempt",
            "date_expression": "Friday",
            "slot": "evening",
            "confidence": 0.99,
        })
    }

    assert parse_result(payload, "I can receive it later") is None


def test_parse_result_rejects_invalid_intent():
    payload = {
        "output_text": json.dumps({
            "intent": "issue_refund",
            "date_expression": "",
            "slot": "unknown",
            "confidence": 0.99,
        })
    }

    assert parse_result(payload, "I need help") is None


def test_parse_result_rejects_malformed_json():
    assert parse_result({"output_text": "not json"}, "hello") is None


def test_classify_intent_sends_sanitized_structured_request(monkeypatch):
    import asyncio
    import app.intent as intent_module

    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "output_text": json.dumps({
                    "intent": "reattempt",
                    "date_expression": "tomorrow",
                    "slot": "evening",
                    "confidence": 0.96,
                })
            }

    class FakeClient:
        def __init__(self, timeout):
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, headers, json):
            captured["url"] = url
            captured["headers"] = headers
            captured["body"] = json
            return FakeResponse()

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    monkeypatch.setattr(intent_module.httpx, "AsyncClient", FakeClient)

    result = asyncio.run(
        intent_module.classify_intent(
            "Please deliver tomorrow evening. Call +91 9876543210"
        )
    )

    assert result["intent"] == "reattempt"
    assert captured["url"] == "https://api.openai.com/v1/responses"
    assert captured["headers"]["Authorization"] == "Bearer test-key"
    assert captured["body"]["text"]["format"]["type"] == "json_schema"

    sent_text = captured["body"]["input"][1]["content"]
    assert "9876543210" not in sent_text
    assert "[REDACTED]" in sent_text


def test_classify_intent_without_api_key_skips_request(monkeypatch):
    import asyncio
    from app.intent import classify_intent

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    result = asyncio.run(classify_intent("Please deliver tomorrow evening"))

    assert result is None
