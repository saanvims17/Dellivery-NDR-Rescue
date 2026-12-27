import asyncio

import httpx

from app.tms import TMS


def test_write_retries_lost_response_with_same_idempotency_key(monkeypatch):
    committed = {}
    attempts = []
    real_request = httpx.Request("POST", "https://tms.test/write")

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, method, path, json=None, headers=None):
            key = headers["Idempotency-Key"]
            attempts.append(key)
            if key not in committed:
                committed[key] = {"write_id": "one"}
                # The server committed, but the response was lost.
                raise httpx.ReadError("connection dropped after commit")
            return httpx.Response(200, json=committed[key], request=real_request)

    monkeypatch.setattr("app.tms.httpx.AsyncClient", FakeClient)

    async def no_throttle(self):
        return None

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(TMS, "_throttle", no_throttle)
    monkeypatch.setattr("app.tms.asyncio.sleep", no_sleep)

    async def run():
        client = TMS("test-key")
        first = await client.write(
            "AWB-1", "reattempt", {"date": "2026-12-29", "slot": "morning"}
        )
        second = await client.write(
            "AWB-1", "reattempt", {"date": "2026-12-29", "slot": "morning"}
        )
        return first, second

    first, second = asyncio.run(run())
    assert first == {"write_id": "one"}
    assert second == {"write_id": "one"}
    assert len(committed) == 1
    assert len(attempts) == 3
    assert len(set(attempts)) == 1


def test_list_ndrs_follows_every_page(monkeypatch):
    calls = []

    async def fake_call(self, method, path, body=None, idem=None):
        calls.append(path)
        if "page=1" in path:
            return {"data": [{"awb": "A"}], "next_page": 2}
        return {"data": [{"awb": "B"}], "next_page": None}

    monkeypatch.setattr(TMS, "call", fake_call)
    events = asyncio.run(TMS("test-key").list_ndrs(status="open", per_page=50))
    assert [event["awb"] for event in events] == ["A", "B"]
    assert len(calls) == 2
    assert "page=1" in calls[0]
    assert "page=2" in calls[1]


def test_list_ndrs_rejects_invalid_pagination_parameters():
    client = TMS("test-key")
    for status, per_page in (("pending", 50), ("open", 0), ("open", 51)):
        try:
            asyncio.run(client.list_ndrs(status=status, per_page=per_page))
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid pagination arguments must be rejected")
