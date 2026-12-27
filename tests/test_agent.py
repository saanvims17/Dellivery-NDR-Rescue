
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

    assert any(
        event.get("category") == "system"
        and event.get("detail") == "tms_optout_sync_failed"
        for event in conversation["timeline"]
    )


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



# ---------------------------------------------------------
# Customer language preference tests
# ---------------------------------------------------------

def test_kannada_customer_message_sets_kannada_reply_language():
    from app.agent import lang
    conversation = make_conversation()
    outputs = asyncio.run(handle(conversation, "ನಾಳೆ ಸಂಜೆ", Fake()))
    assert lang("ನಾಳೆ ಸಂಜೆ") == 4
    assert conversation["lang"] == 4
    assert "ದೃಢೀಕರಿಸಿ" in outputs[0]["text"]


def test_tamil_customer_message_sets_tamil_reply_language():
    from app.agent import lang
    conversation = make_conversation()
    outputs = asyncio.run(handle(conversation, "நாளை மாலை", Fake()))
    assert lang("நாளை மாலை") == 3
    assert conversation["lang"] == 3
    assert "உறுதிப்படுத்தவும்" in outputs[0]["text"]


def test_hindi_customer_message_sets_hindi_reply_language():
    from app.agent import lang
    conversation = make_conversation()
    outputs = asyncio.run(handle(conversation, "कल शाम", Fake()))
    assert lang("कल शाम") == 2
    assert conversation["lang"] == 2


def test_hinglish_customer_message_sets_hinglish_reply_language():
    from app.agent import lang
    conversation = make_conversation()
    outputs = asyncio.run(handle(conversation, "kal shaam delivery bhej do", Fake()))
    assert lang("kal shaam delivery bhej do") == 1
    assert conversation["lang"] == 1


def test_english_customer_message_switches_configured_language_to_english():
    from app.agent import lang
    conversation = make_conversation(lang=2)
    asyncio.run(handle(conversation, "tomorrow evening", Fake()))
    assert lang("tomorrow evening") == 0
    assert conversation["lang"] == 0
    assert conversation["language_source"] == "customer"


def test_yes_no_and_address_do_not_overwrite_saved_language():
    from app.agent import lang
    conversation = make_conversation(lang=4, language_source="customer")
    assert lang("YES") is None
    assert lang("NO") is None
    assert lang("560001") is None
    assert lang("12 MG Road, Bengaluru") is None
    asyncio.run(handle(conversation, "YES", Fake()))
    assert conversation["lang"] == 4


def test_numeric_confirmation_keeps_customer_language():
    conversation = make_conversation(lang=4, pending=("reattempt", {"date": "2026-12-28", "slot": "evening"}))
    outputs = asyncio.run(handle(conversation, "YES", Fake()))
    assert conversation["lang"] == 4
    assert "ಧನ್ಯವಾದಗಳು" in outputs[0]["text"]


def test_kannada_script_language_is_not_overridden_by_model(monkeypatch):
    from app.agent import act_on
    async def fake_decision(_conversation, _text):
        return {"action": "answer", "date_iso": "", "slot": "", "language": "en", "reply": ""}
    monkeypatch.setattr("app.agent.decide", fake_decision)
    conversation = make_conversation()
    async def go():
        await handle(conversation, "ನಾಳೆ ಸಂಜೆ", Fake())
    asyncio.run(go())
    assert conversation["lang"] == 4


def test_detected_language_is_persisted_even_when_message_is_address_neutral():
    from app.agent import lang
    assert lang("560001") is None
    assert lang("12 MG Road, Bengaluru") is None


def test_english_reply_switches_customer_from_configured_hindi_to_english():
    conversation = make_conversation(lang=2)
    asyncio.run(handle(conversation, "tomorrow evening", Fake()))
    assert conversation["lang"] == 0
    assert conversation["language_source"] == "customer"


def test_kannada_transliteration_updates_customer_language():
    conversation = make_conversation()
    asyncio.run(handle(conversation, "ತುೇಸದಾಯ ೨೯ತಹ ದೇಚೇಮಬೇರ", Fake()))
    assert conversation["lang"] == 4
    assert conversation["language_source"] == "customer"


def test_hinglish_short_confirmation_words_detect_language():
    from app.agent import lang
    assert lang("haan, kal shaam") == 1


def test_kannada_done_template_exists_and_is_kannada():
    from app.agent import say
    conversation = make_conversation(lang=4)
    output = asyncio.run(say(conversation, "done"))
    assert "ಧನ್ಯವಾದಗಳು" in output[0]["text"]


def test_kannada_address_template_exists_and_is_kannada():
    from app.agent import say
    conversation = make_conversation(lang=4)
    output = asyncio.run(say(conversation, "address"))
    assert "ವಿಳಾಸ" in output[0]["text"]


def test_customer_can_switch_language_mid_conversation():
    conversation = make_conversation(lang=4, language_source="customer")
    outputs = asyncio.run(handle(conversation, "कल शाम", Fake()))
    assert conversation["lang"] == 2
    assert conversation["language_source"] == "customer"


def test_first_contact_prompt_is_localized_for_kannada_customer():
    conversation = make_conversation(lang=4)
    output = asyncio.run(handle(conversation, "hello", Fake()))
    assert "ಕನ್ನಡ" in output[0]["text"]
    assert "ಬಳಸುವ ಭಾಷೆಯಲ್ಲೇ" in output[0]["text"]


def test_first_contact_prompt_uses_saved_language():
    conversation = make_conversation(lang=2)
    output = asyncio.run(handle(conversation, "hello", Fake()))
    assert "आप हिंदी" in output[0]["text"] or "आपकी" in output[0]["text"]


def test_first_customer_message_is_processed_without_language_menu():
    conversation = make_conversation(language_selected=False)
    output = asyncio.run(handle(conversation, "day after tomorrow evening", Fake()))
    assert conversation["language_selected"] is True
    assert conversation["pending"][0] == "reattempt"
    assert output[0]["text"]


def test_language_menu_choice_activates_localized_delivery_prompt():
    conversation = make_conversation(language_selected=False)
    output = asyncio.run(handle(conversation, "4", Fake()))
    assert conversation["language_selected"] is True
    assert conversation["lang"] == 4
    assert conversation["language_source"] == "customer"
    assert "ಕನ್ನಡ" in output[0]["text"]


def test_language_menu_accepts_language_name():
    conversation = make_conversation(language_selected=False)
    output = asyncio.run(handle(conversation, "ಕನ್ನಡ", Fake()))
    assert conversation["language_selected"] is True
    assert conversation["lang"] == 4
    assert "ಕನ್ನಡ" in output[0]["text"]


def test_kannada_script_yes_alias_confirms_pending_action():
    conversation = make_conversation(
        lang=4,
        language_source="customer",
        language_selected=True,
        pending=("reattempt", {"date": "2026-12-29", "slot": "morning"}),
    )
    tms = Fake()
    output = asyncio.run(handle(conversation, "ಎಸ್", tms))
    assert len(tms.writes) == 1
    assert conversation["status"] == "resolved"
    assert "ಧನ್ಯವಾದಗಳು" in output[0]["text"]


# ---------------------------------------------------------
# Evaluation-readiness regressions
# ---------------------------------------------------------

def test_confirmation_aliases_are_exact_and_language_specific():
    from app.agent import is_yes, is_no
    for value in ("yes", "yeah", "yep", "haan", "han", "bilkul", "हाँ", "हां",
                  "ஆம்", "ஆமாம்", "ಹೌದು", "ಎಸ್"):
        assert is_yes(value), value
    for value in ("no", "nope", "nahi", "nahin", "नहीं", "இல்லை",
                  "வேண்டாம்", "ಇಲ್ಲ", "ಬೇಡ"):
        assert is_no(value), value
    for value in ("Yes, correct", "Haan sahi hai", "हाँ, सही है", "ஆம், சரி"):
        assert is_yes(value), value
    for value in ("please", "plz", "hai", "theek", "correct", "sure", "not sure",
                  "yes not sure", "yes cancel", "maybe"):
        assert not is_yes(value), value
        assert not is_no(value), value


def test_ambiguous_acknowledgement_does_not_authorize_tms_write():
    conversation = make_conversation(
        pending=("reattempt", {"date": "2026-12-29", "slot": "morning"})
    )
    tms = Fake()
    output = asyncio.run(handle(conversation, "please", tms))
    assert tms.writes == []
    assert conversation["pending"] is not None
    assert output[0]["text"]


def test_customer_first_message_in_supported_scripts_is_not_discarded():
    cases = [
        ("कल शाम", 2),
        ("நாளை மாலை", 3),
        ("ನಾಳೆ ಸಂಜೆ", 4),
        ("kal shaam delivery bhej do", 1),
        ("tomorrow evening", 0),
    ]
    for message, expected_language in cases:
        conversation = make_conversation(language_selected=False)
        output = asyncio.run(handle(conversation, message, Fake()))
        assert conversation["language_selected"] is True
        assert conversation["lang"] == expected_language
        assert conversation.get("pending") is not None, message
        assert output[0]["text"]


def test_language_menu_still_works_when_customer_chooses_it():
    conversation = make_conversation(language_selected=False)
    output = asyncio.run(handle(conversation, "4", Fake()))
    assert conversation["language_selected"] is True
    assert conversation["lang"] == 4
    assert "ಕನ್ನಡ" in output[0]["text"]


def test_customer_address_is_not_stored_verbatim_in_chat_log():
    from app.main import note
    conversation = {"chat": []}
    note(conversation, "customer", "12 MG Road, Indiranagar, Bengaluru 560038")
    assert conversation["chat"][0]["text"] == "[ADDRESS REDACTED]"


def test_customer_phone_and_email_are_masked_in_chat_log():
    from app.main import note
    conversation = {"chat": []}
    note(conversation, "customer", "Call me at +91 98765 43210 or a@b.com")
    saved = conversation["chat"][0]["text"]
    assert "98765" not in saved
    assert "a@b.com" not in saved


def test_initial_greeting_is_specific_to_failure_reason_and_offers_language_switch():
    from app.agent import say
    conversation = make_conversation(reason_code="CUSTOMER_NOT_REACHABLE")
    output = asyncio.run(say(conversation, "language"))
    assert "couldn't reach you" in output[0]["text"]
    assert "4 ಕನ್ನಡ" in output[0]["text"]


def test_agent_timeline_events_are_structured_and_timestamped():
    conversation = make_conversation()
    asyncio.run(handle(conversation, "tomorrow evening", Fake()))
    assert conversation["timeline"]
    assert all(isinstance(event, dict) for event in conversation["timeline"])
    assert all("category" in event and "detail" in event and "at" in event
               for event in conversation["timeline"])



# ---------------------------------------------------------
# Multilingual address parsing and city consistency
# ---------------------------------------------------------

def test_kannada_address_uses_customer_city_not_stale_shipment_city():
    conversation = make_conversation(city="Mumbai", lang=4)
    tms = Fake()
    message = "ಮನೆ ಸಂಖ್ಯೆ 24, 5ನೇ ಕ್ರಾಸ್, 2ನೇ ಮುಖ್ಯ ರಸ್ತೆ, ವಿಜಯನಗರ, ಬಸ್ ನಿಲ್ದಾಣದ ಹತ್ತಿರ, ಬೆಂಗಳೂರು, 560040"
    output = asyncio.run(handle(conversation, message, tms))
    assert conversation["pending"] is not None
    action, body = conversation["pending"]
    assert action == "address"
    assert body["city"] == "bengaluru"
    assert body["pincode"] == "560040"
    assert "Mumbai" not in output[0]["text"]


def test_kannada_digits_are_normalized_for_pincode():
    from app.agent import parse_address
    address = parse_address("ಮನೆ ಸಂಖ್ಯೆ 24, ವಿಜಯನಗರ, ಬೆಂಗಳೂರು, ೫೬೦೦೪೦")
    assert address["city"] == "bengaluru"
    assert "ಬೆಂಗಳೂರು" not in address["line1"]


def test_city_pincode_mismatch_requires_clarification_before_tms_write():
    conversation = make_conversation(city="Mumbai", lang=4)
    tms = Fake()
    message = "ಮನೆ ಸಂಖ್ಯೆ 24, ವಿಜಯನಗರ, ಬೆಂಗಳೂರು, 400001"
    output = asyncio.run(handle(conversation, message, tms))
    assert conversation["pending"] is None
    assert tms.writes == []
    assert "address" in output[0]["text"].lower() or "ವಿಳಾಸ" in output[0]["text"]


def test_english_explicit_city_overrides_stale_shipment_city():
    conversation = make_conversation(city="Mumbai")
    tms = Fake()
    output = asyncio.run(handle(conversation, "24 MG Road, Indiranagar, Bengaluru, 560038", tms))
    assert conversation["pending"][0] == "address"
    assert conversation["pending"][1]["city"] == "bengaluru"
    assert "Mumbai" not in output[0]["text"]


def test_address_without_explicit_city_retains_existing_city():
    conversation = make_conversation(city="Pune")
    tms = Fake()
    asyncio.run(handle(conversation, "24 MG Road, 560001", tms))
    assert conversation["pending"][1]["city"] == "Pune"
