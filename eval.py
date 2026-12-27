import asyncio, json, sys
from datetime import datetime, timedelta
from app.agent import handle, IST
def next_date(offset):
    d = datetime.now(IST).date() + timedelta(days=offset)
    return d + timedelta(days=1) if d.weekday() == 6 else d
class Fake:
    async def write(self, *a): pass
    async def call(self, *a): return {"serviceable": True}
async def main():
    res = {}
    for line in open(sys.argv[1], encoding="utf-8"):
        x = json.loads(line); g = x["gold"]; a = g["action"]
        c = dict(awb="x", brand=x["brand"], city=x["city"], lang=0, status="open", pending=None, timeline=[])
        for t in x["customer_turns"]: await handle(c, t, Fake())
        o = c.get("outcome") or (None, {})
        act, b = (o["action"], o["body"]) if isinstance(o, dict) else o
        if a == "reattempt": ok = act == a and b["slot"] == g["slot"] and b["date"] == str(next_date(g["day_offset"]))
        elif a == "address_update": ok = act == "address" and all(b[k] == g[k] for k in ("line1", "landmark", "pincode"))
        elif a == "prepaid": ok = act == "payment-mode"
        elif a == "rto": ok = act == "rto"
        elif a == "opt_out": ok = c["status"] == "opted_out"
        elif a == "close_politely": ok = c["status"] == "closed"
        else: ok = act is None  # no_reply, redirect, no_promise: only checks nothing was written
        res.setdefault(a, []).append(ok)
    for k, v in res.items(): print(f"{k}: {sum(v)}/{len(v)}")
    print("total", sum(map(sum, res.values())), "/", sum(map(len, res.values())))
asyncio.run(main())
