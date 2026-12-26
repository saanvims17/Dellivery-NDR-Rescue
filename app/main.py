import asyncio, hashlib, json, os, sqlite3, time, uuid
from collections import defaultdict
from statistics import median
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from .agent import handle, say
from .tms import TMS

db = sqlite3.connect(os.getenv("DB_PATH", "ndr.db"), check_same_thread=False, isolation_level=None)
db.execute("create table if not exists conv(id text primary key, awb text, data text)")
db.execute("create table if not exists optout(phone text primary key)")
locks = defaultdict(asyncio.Lock)
KEY, OPS = os.getenv("TMS_KEY"), os.getenv("OPS_PASSWORD", "")
WAIT = int(os.getenv("REMIND_AFTER", "1800"))
app = FastAPI()

def save(c): db.execute("replace into conv values(?,?,?)", (c["id"], c["awb"], json.dumps(c)))
def load(cid):
    r = db.execute("select data from conv where id=?", (cid,)).fetchone()
    if not r: raise HTTPException(404)
    return json.loads(r[0])
def everything(): return [json.loads(r[0]) for r in db.execute("select data from conv")]
def note(c, who, text): c["chat"].append({"who": who, "text": text, "at": time.time()})
def find(o):
    if isinstance(o, dict) and "reason_code" in o: return o
    for v in (o.values() if isinstance(o, dict) else o if isinstance(o, list) else []):
        if r := find(v): return r

async def create(awb, key, event=None):
    async with locks[awb + key]:
        for c in everything():
            if c["awb"] == awb and c["key"] == key and event: return c, []
        e = event or find(await TMS(key).call("GET", f"/v1/ndr?awb={awb}"))
        if not e: raise HTTPException(404, "No NDR for this AWB")
        cust, addr = e.get("customer") or {}, e.get("address") or {}
        phone = hashlib.sha256(str(cust.get("phone", awb)).encode()).hexdigest()
        c = dict(id=uuid.uuid4().hex, awb=awb, key=key, brand=e.get("brand", ""), phone=phone,
                 city=addr.get("city", "") if isinstance(addr, dict) else "",
                 lang={"hinglish": 1, "hi": 2, "ta": 3}.get(cust.get("preferred_language"), 0),
                 status="open", pending=None, timeline=[], chat=[], created=time.time(), reminded=False, resolved_at=None)
        out = []
        if db.execute("select 1 from optout where phone=?", (phone,)).fetchone(): c["status"] = "opted_out"
        else:
            out = await say(c, "ask", brand=c["brand"]); note(c, "agent", out[0]["text"])
        save(c); return c, out

async def receive(cid, text):
    async with locks[cid]:
        c = load(cid); note(c, "customer", text)
        try: out = await handle(c, text, TMS(c["key"]))
        except Exception:
            c["status"] = "handoff"; c["timeline"].append(("system", "tms_error")); out = []
        for m in out: note(c, "agent", m["text"])
        if c["status"] == "opted_out": db.execute("insert or ignore into optout values(?)", (c["phone"],))
        if c["status"] in ("resolved", "opted_out"): c["resolved_at"] = c["resolved_at"] or time.time()
        save(c); return out

class Start(BaseModel):
    awb: str
    tms_api_key: str
class Msg(BaseModel):
    text: str
def hooks():
    if os.getenv("EVAL_HOOKS") != "1": raise HTTPException(404)
def ops(p):
    if not OPS or p != OPS: raise HTTPException(401)

@app.post("/api/eval/conversations")
async def start(s: Start):
    hooks(); c, out = await create(s.awb, s.tms_api_key)
    return {"conversation_id": c["id"], "messages": out}
@app.post("/api/eval/conversations/{cid}/messages")
async def eval_message(cid: str, m: Msg):
    hooks(); return {"messages": await receive(cid, m.text)}
@app.get("/api/chat/{cid}")
def chat(cid: str): return load(cid)["chat"]
@app.post("/api/chat/{cid}")
async def chat_send(cid: str, m: Msg): return await receive(cid, m.text[:500])

@app.get("/api/ops")
def listing(x_ops: str = Header("")):
    ops(x_ops); cs = everything()
    sent = [c for c in cs if c["chat"]]
    done = [c for c in sent if c["status"] == "resolved"]
    saved = [c for c in done if c.get("outcome", [""])[0] != "rto"]
    times = [c["resolved_at"] - c["created"] for c in done]
    return {"metrics": {"contacted": len(sent), "resolved": len(done),
                        "rescued_pct": round(100 * len(saved) / len(sent)) if sent else 0,
                        "median_minutes": round(median(times) / 60) if times else 0},
            "rows": [{k: c[k] for k in ("id", "awb", "brand", "status")} for c in cs]}
@app.get("/api/ops/{cid}")
def detail(cid: str, x_ops: str = Header("")):
    ops(x_ops); c = load(cid)
    return {k: c[k] for k in ("awb", "status", "chat", "timeline")}
@app.post("/api/ops/{cid}/{action}")
async def act(cid: str, action: str, m: Msg, x_ops: str = Header("")):
    ops(x_ops)
    async with locks[cid]:
        c = load(cid)
        if c["status"] == "opted_out": raise HTTPException(409, "Customer opted out")
        if action == "takeover": c["status"] = "human"
        elif action == "release": c["status"] = "open"
        elif action == "send" and c["status"] == "human": note(c, "desk", m.text)
        else: raise HTTPException(400)
        c["timeline"].append(("desk", action)); save(c)
@app.post("/api/ops-new")
async def new_test(x_ops: str = Header("")):
    ops(x_ops)
    r = await TMS(KEY).call("POST", "/v1/sandbox/ndr", {"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "customer_name": "Test"})
    e = find(r)
    c, _ = await create((e or r)["awb"], KEY, e)
    return {"id": c["id"]}

@app.post("/api/webhook")
async def webhook(body: dict):
    awb = (find(body) or body).get("awb")
    if KEY and awb: await create(awb, KEY)  # details are re-read from the TMS
    return {"ok": True}

async def poll():
    while True:
        try:
            page = 1
            while page:
                r = await TMS(KEY).call("GET", f"/v1/ndr?status=open&page={page}&per_page=50")
                for e in next((v for v in r.values() if isinstance(v, list)), []):
                    await create(e["awb"], KEY, e)
                page = r.get("next_page")
        except Exception as ex: print("poll failed:", type(ex).__name__)
        await asyncio.sleep(300)

def remind_due(now):
    return [c["id"] for c in everything() if c["status"] == "open" and c["chat"] and c["chat"][-1]["who"] == "agent" and now - c["chat"][-1]["at"] > WAIT]
async def remind(cid):
    async with locks[cid]:
        c = load(cid)
        if c["status"] != "open": return
        if c["reminded"]: c["status"] = "handoff"
        else:
            c["reminded"] = True
            note(c, "agent", (await say(c, "remind"))[0]["text"])
        save(c)
async def reminders():
    while True:
        for cid in remind_due(time.time()): await remind(cid)
        await asyncio.sleep(30)

@app.on_event("startup")
async def boot():
    app.state.tasks = [asyncio.create_task(reminders())]
    if KEY and os.getenv("POLL") == "1": app.state.tasks.append(asyncio.create_task(poll()))
@app.get("/chat")
def chat_page(): return FileResponse("static/chat.html")
@app.get("/")
def console(): return FileResponse("static/console.html")
