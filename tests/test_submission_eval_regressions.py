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
