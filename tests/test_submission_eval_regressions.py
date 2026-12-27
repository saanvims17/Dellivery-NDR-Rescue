"""Regression tests for corrected-PIN address flow and Hinglish opt-out."""

import asyncio

from app.agent import handle


class FakeTMS:
    def __init__(self):
        self.writes = []
        self.calls = []

    async def write(self, awb, action, body):
        self.writes.append((awb, action, body))

    async def call(self, method, path):
        self.calls.append((method, path))
        return {"serviceable": True}


def make_conversation():
    return {
        "awb": "TEST-AWB",
        "brand": "Demo",
        "city": "Pune",
        "lang": 0,
        "status": "open",
        "pending": None,
        "timeline": [],
        "language_selected": True,
    }


def test_corrected_six_digit_pin_reuses_address_after_five_digit_pin():
    conversation = make_conversation()
    tms = FakeTMS()

    async def scenario():
        await handle(
            conversation,
            "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102",
            tms,
        )
        assert conversation["pending"] is None
        assert conversation["address"]["line1"] == "Flat 302, Shanti Apartments, Sector 21"
        assert tms.calls == []

        await handle(conversation, "Sorry, 411021 hai", tms)
        assert conversation["pending"] is not None
        assert conversation["pending"][0] == "address"
        body = conversation["pending"][1]
        assert body["line1"] == "Flat 302, Shanti Apartments, Sector 21"
        assert body["landmark"] == "SBI ATM"
        assert body["pincode"] == "411021"
        assert len(tms.calls) == 1
        assert tms.writes == []

        await handle(conversation, "Haan sahi hai", tms)

    asyncio.run(scenario())
    assert conversation["status"] == "resolved"
    assert len(tms.writes) == 1
    assert tms.writes[0][1] == "address"
    assert tms.writes[0][2]["pincode"] == "411021"


def test_hinglish_stop_bhejna_band_karo_opts_out_immediately():
    conversation = make_conversation()
    tms = FakeTMS()

    output = asyncio.run(handle(conversation, "stop bhejna band karo", tms))

    assert conversation["status"] == "opted_out"
    assert conversation["pending"] is None
    assert len(tms.writes) == 1
    assert tms.writes[0][1] == "opt-out"
    assert output and "opted out" in output[0]["text"].lower()



def test_multiple_explicit_cities_require_clarification_before_any_tms_call():
    conversation = make_conversation()
    conversation["city"] = "Mumbai"
    conversation["lang"] = 4
    tms = FakeTMS()

    message = (
        "ಮನೆ ಸಂಖ್ಯೆ 24, 5ನೇ ಕ್ರಾಸ್, 2ನೇ ಮುಖ್ಯ ರಸ್ತೆ, ವಿಜಯನಗರ, "
        "ಬಸ್ ನಿಲ್ದಾಣದ ಹತ್ತಿರ, ಬೆಂಗಳೂರು, Mumbai, 560040"
    )
    output = asyncio.run(handle(conversation, message, tms))

    assert conversation["pending"] is None
    assert conversation["address"]["city_conflict"] is True
    assert tms.calls == []
    assert tms.writes == []
    assert output and "ಒಂದಕ್ಕಿಂತ ಹೆಚ್ಚು ನಗರಗಳಿವೆ" in output[0]["text"]


def test_single_explicit_city_is_not_marked_as_conflicting():
    conversation = make_conversation()
    tms = FakeTMS()

    output = asyncio.run(
        handle(
            conversation,
            "24 MG Road, Indiranagar, Bengaluru, 560038",
            tms,
        )
    )

    assert conversation["address"]["city"] == "bengaluru"
    assert conversation["address"]["city_conflict"] is False
    assert conversation["pending"] is not None
    assert conversation["pending"][0] == "address"
    assert tms.writes == []
