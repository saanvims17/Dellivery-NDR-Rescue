import asyncio
from app.agent import handle
class Fake:
    def __init__(self): self.writes = []
    async def write(self, *a): self.writes.append(a)
    async def call(self, *a): return {"serviceable": True}
def run(*turns):
    t = Fake(); c = dict(awb="A", brand="B", city="Pune", lang=0, status="open", pending=None, timeline=[])
    async def go():
        for x in turns: await handle(c, x, t)
    asyncio.run(go()); return c, t.writes
def test_write_only_after_yes_and_only_once():
    assert run("tomorrow evening")[1] == []
    assert len(run("tomorrow evening", "yes", "yes")[1]) == 1
def test_stop_opts_out_even_during_takeover():
    c = dict(awb="A", lang=0, status="human", timeline=[]); t = Fake()
    asyncio.run(handle(c, "STOP", t)); assert c["status"] == "opted_out"
def test_abuse_is_not_opt_out():
    assert run("stop wasting my time you idiots")[0]["status"] == "closed"
