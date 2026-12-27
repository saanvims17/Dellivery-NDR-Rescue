
import asyncio
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import httpx


BASE = os.getenv("TMS_BASE_URL", "https://em6eedf3kv.ap-south-1.awsapprunner.com").rstrip("/")

MAX_REQUESTS = 30
WINDOW_SECONDS = 60
MAX_ATTEMPTS = 6
BASE_BACKOFF = 0.5
MAX_BACKOFF = 30

# Shared across TMS instances in this Python process.
_hits = {}
_locks = {}

ALLOWED_WRITES = {
    "reattempt",
    "address",
    "payment-mode",
    "rto",
    "opt-out",
}


def _lock_for(key):
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


def _retry_after(value):
    """Parse Retry-After as seconds or an HTTP date."""
    if not value:
        return None

    try:
        return max(0, float(value))
    except (TypeError, ValueError):
        pass

    try:
        retry_at = parsedate_to_datetime(value)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)

        return max(
            0,
            (retry_at - datetime.now(timezone.utc)).total_seconds()
        )
    except (TypeError, ValueError, OverflowError):
        return None


class TMS:
    def __init__(self, key):
        if not key:
            raise ValueError("TMS API key is required")

        self.key = key

    async def _throttle(self):
        """Enforce a per-key sliding-window limit."""
        q = _hits.setdefault(self.key, [])
        lock = _lock_for(self.key)

        while True:
            async with lock:
                now = time.monotonic()

                q[:] = [
                    timestamp
                    for timestamp in q
                    if now - timestamp < WINDOW_SECONDS
                ]

                if len(q) < MAX_REQUESTS:
                    q.append(now)
                    return

                wait = WINDOW_SECONDS - (now - q[0])

            await asyncio.sleep(max(wait, 0.01))

    async def call(self, method, path, body=None, idem=None):
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Accept": "application/json",
        }

        if body is not None:
            headers["Content-Type"] = "application/json"

        if idem:
            headers["Idempotency-Key"] = idem

        async with httpx.AsyncClient(
            base_url=BASE,
            timeout=httpx.Timeout(20.0),
        ) as client:

            for attempt in range(MAX_ATTEMPTS):
                await self._throttle()

                response = None

                try:
                    response = await client.request(
                        method,
                        path,
                        json=body,
                        headers=headers,
                    )

                except httpx.TransportError:
                    # The server may have completed a write even if
                    # the response was lost. Reuse the same key.
                    pass

                if response is not None:
                    status = response.status_code

                    # Retry rate limits and transient server errors.
                    if status == 429 or status >= 500:
                        retry_delay = _retry_after(
                            response.headers.get("Retry-After")
                        )
                    else:
                        response.raise_for_status()

                        if status == 204 or not response.content:
                            return {}

                        return response.json()
                else:
                    retry_delay = None

                if attempt == MAX_ATTEMPTS - 1:
                    break

                backoff = min(
                    BASE_BACKOFF * (2 ** attempt),
                    MAX_BACKOFF,
                )

                await asyncio.sleep(
                    retry_delay if retry_delay is not None else backoff
                )

        raise RuntimeError(
            f"TMS unavailable after {MAX_ATTEMPTS} attempts: "
            f"{method} {path}"
        )

    async def write(
        self,
        awb,
        action,
        body,
        idempotency_key=None,
    ):
        """Perform an idempotent shipment write."""
        if action not in ALLOWED_WRITES:
            raise ValueError(f"Unsupported TMS write action: {action}")

        if not awb:
            raise ValueError("AWB is required")

        if not isinstance(body, dict):
            raise ValueError("Write body must be a dictionary")

        awb_path = quote(str(awb), safe="")

        if idempotency_key:
            key = idempotency_key
        else:
            raw = json.dumps(
                [str(awb), action, body],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )

            key = hashlib.sha256(raw.encode("utf-8")).hexdigest()

        return await self.call(
            "POST",
            f"/v1/shipments/{awb_path}/{action}",
            body=body,
            idem=key,
        )

    async def get_ndr(self, awb):
        """Fetch one NDR by AWB."""
        awb = quote(str(awb), safe="")
        return await self.call("GET", f"/v1/ndr?awb={awb}")

    async def get_shipments(self, awb):
        """Fetch shipment status and timeline."""
        awb = quote(str(awb), safe="")
        return await self.call("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode):
        """Check delivery serviceability."""
        pincode = quote(str(pincode), safe="")
        return await self.call("GET", f"/v1/pincodes/{pincode}")

    async def list_ndrs(self, status="open", per_page=50):
        """Fetch every page of NDR events."""
        if status not in {"open", "closed"}:
            raise ValueError("Status must be open or closed")

        if not 1 <= per_page <= 50:
            raise ValueError("per_page must be between 1 and 50")

        page = 1
        results = []

        while page:
            response = await self.call(
                "GET",
                f"/v1/ndr?status={status}&page={page}&per_page={per_page}",
            )

            if not isinstance(response, dict):
                raise RuntimeError("Unexpected NDR response format")

            # The API returns a paginated collection and next_page.
            events = next(
                (
                    value
                    for value in response.values()
                    if isinstance(value, list)
                ),
                [],
            )

            results.extend(events)
            page = response.get("next_page")

        return results


# Demo mode: a key of "demo" uses a simulated TMS (for when the sandbox is down).
import uuid

_init, _call, _write = TMS.__init__, TMS.call, TMS.write

def _demo_init(self, key, *args, **kwargs):
    _init(self, key, *args, **kwargs)
    self.demo = key == "demo"

async def _demo_call(self, method, path, *args, **kwargs):
    if not self.demo:
        return await _call(self, method, path, *args, **kwargs)
    if "/pincodes/" in path:
        return {"serviceable": not path.rsplit("/", 1)[1].startswith("99")}
    if path == "/v1/sandbox/ndr":
        n = uuid.uuid4().hex[:8]
        return {"awb": "DEMO" + n, "reason_code": "CUSTOMER_NOT_REACHABLE",
                "brand": "Simulated demo",
                "customer": {"name": "Test", "phone": os.getenv("DEMO_CUSTOMER_PHONE") or n, "preferred_language": "en"},
                "address": {"line1": "12 MG Road", "city": "Bengaluru"}}
    return {}

async def _demo_write(self, *args, **kwargs):
    if not self.demo:
        return await _write(self, *args, **kwargs)
    return {"ok": True, "simulated": True}

TMS.__init__, TMS.call, TMS.write = _demo_init, _demo_call, _demo_write


# Demo shipments rotate through the failure reasons in the pilot dataset.
import itertools, json
from pathlib import Path

_events = itertools.cycle(json.loads((Path(__file__).parent / "demo_events.json").read_text()))
_base_call = TMS.call

async def _dataset_call(self, method, path, *args, **kwargs):
    response = await _base_call(self, method, path, *args, **kwargs)
    if self.demo and path == "/v1/sandbox/ndr":
        event = next(_events)
        response.update(reason_code=event["reason_code"], brand=event["brand"] + " (demo)")
    return response

TMS.call = _dataset_call
