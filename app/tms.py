import asyncio, hashlib, json, time, httpx
BASE = "https://d2fx6o52qv8n2b.cloudfront.net"
_hits = {}  # api key -> request times

class TMS:
    def __init__(self, key):
        self.key = key
    async def _throttle(self):
        q = _hits.setdefault(self.key, [])
        while True:
            now = time.monotonic()
            q[:] = [t for t in q if now - t < 60]
            if len(q) < 30:
                return q.append(now)
            await asyncio.sleep(60 - (now - q[0]))
    async def call(self, method, path, body=None, idem=None):
        h = {"Authorization": f"Bearer {self.key}"}
        if idem: h["Idempotency-Key"] = idem
        async with httpx.AsyncClient(base_url=BASE, timeout=15) as c:
            for n in range(6):
                await self._throttle()
                try:
                    r = await c.request(method, path, json=body, headers=h)
                except httpx.TransportError:
                    r = None  # response may be lost: the same key makes the retry safe
                if r is not None and r.status_code != 429 and r.status_code < 500:
                    r.raise_for_status()
                    return r.json()
                wait = r.headers.get("Retry-After") if r is not None else None
                await asyncio.sleep(float(wait or 0.5 * 2 ** n))
        raise RuntimeError("TMS unavailable")
    async def write(self, awb, action, body):
        raw = json.dumps([awb, action, body], sort_keys=True)
        return await self.call("POST", f"/v1/shipments/{awb}/{action}", body,
                               hashlib.sha256(raw.encode()).hexdigest())
