
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import time
import uuid

from collections import defaultdict
from pathlib import Path
from statistics import median
from urllib.parse import quote

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .agent import handle, say, valid_webhook_signature
from .tms import TMS


# =========================================================
# Configuration
# =========================================================

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DB_PATH", str(ROOT / "ndr.db")))

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

KEY = os.getenv("TMS_KEY", "").strip()
OPS = os.getenv("OPS_PASSWORD", "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

WAIT = max(60, int(os.getenv("REMIND_AFTER", "1800")))
POLL_ENABLED = os.getenv("POLL", "0") == "1"
EVAL_ENABLED = os.getenv("EVAL_HOOKS", "0") == "1"

app = FastAPI(title="Dellivery NDR Rescue")

# SQLite is shared by the FastAPI application.
db = sqlite3.connect(
    str(DB_PATH),
    check_same_thread=False,
    isolation_level=None,
)

db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA foreign_keys=ON")

db.execute("""
    CREATE TABLE IF NOT EXISTS conv (
        id TEXT PRIMARY KEY,
        awb TEXT NOT NULL,
        data TEXT NOT NULL
    )
""")

db.execute("""
    CREATE TABLE IF NOT EXISTS optout (
        phone TEXT PRIMARY KEY
    )
""")

# A conversation-specific key is kept in memory, never in SQLite.
# Evaluation conversations therefore require the same app process
# to remain alive for their lifetime.
CONVERSATION_KEYS: dict[str, str] = {}

# Per-conversation and per-creation locks.
locks = defaultdict(asyncio.Lock)
creation_locks = defaultdict(asyncio.Lock)

# Prevent concurrent SQLite access from application tasks.
db_lock = asyncio.Lock()


# =========================================================
# Request models
# =========================================================

class Start(BaseModel):
    awb: str = Field(min_length=1, max_length=100)
    tms_api_key: str = Field(min_length=1, max_length=500)


class Msg(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class OperatorMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


# =========================================================
# Database helpers
# =========================================================

def save(conversation: dict) -> None:
    """
    Persist a conversation without credentials.

    Older records containing a raw 'key' field are migrated
    into process memory when loaded.
    """
    safe_conversation = dict(conversation)
    safe_conversation.pop("key", None)

    db.execute(
        """
        INSERT OR REPLACE INTO conv (id, awb, data)
        VALUES (?, ?, ?)
        """,
        (
            safe_conversation["id"],
            safe_conversation["awb"],
            json.dumps(safe_conversation),
        ),
    )


def load(cid: str) -> dict:
    result = db.execute(
        "SELECT data FROM conv WHERE id = ?",
        (cid,),
    ).fetchone()

    if not result:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found",
        )

    conversation = json.loads(result[0])

    # Migrate credentials from older database records.
    legacy_key = conversation.pop("key", None)

    if legacy_key:
        CONVERSATION_KEYS[cid] = legacy_key
        save(conversation)

    return conversation


def everything() -> list[dict]:
    rows = db.execute(
        "SELECT data FROM conv ORDER BY rowid DESC"
    ).fetchall()

    conversations = []

    for row in rows:
        conversation = json.loads(row[0])

        # Never expose a legacy credential through dashboard data.
        legacy_key = conversation.pop("key", None)

        if legacy_key:
            CONVERSATION_KEYS[conversation["id"]] = legacy_key
            save(conversation)

        conversations.append(conversation)

    return conversations


def note(conversation: dict, who: str, text: str) -> None:
    conversation.setdefault("chat", []).append({
        "who": who,
        "text": text,
        "at": time.time(),
    })


def timeline(
    conversation: dict,
    category: str,
    detail: str = "",
) -> None:
    conversation.setdefault("timeline", []).append({
        "category": category,
        "detail": detail,
        "at": time.time(),
    })


def find(obj):
    """
    Recursively locate an NDR event containing reason_code.
    """
    if isinstance(obj, dict):
        if "reason_code" in obj:
            return obj

        for value in obj.values():
            result = find(value)

            if result is not None:
                return result

    elif isinstance(obj, list):
        for value in obj:
            result = find(value)

            if result is not None:
                return result

    return None


def extract_awb(obj) -> str | None:
    if isinstance(obj, dict):
        if isinstance(obj.get("awb"), str):
            return obj["awb"].strip()

        for value in obj.values():
            result = extract_awb(value)

            if result:
                return result

    elif isinstance(obj, list):
        for value in obj:
            result = extract_awb(value)

            if result:
                return result

    return None


def extract_events(response) -> list[dict]:
    """
    Handle common TMS pagination response shapes.
    """
    if isinstance(response, list):
        return [
            item for item in response
            if isinstance(item, dict)
        ]

    if not isinstance(response, dict):
        return []

    for name in ("data", "results", "items", "ndrs"):
        value = response.get(name)

        if isinstance(value, list):
            return [
                item for item in value
                if isinstance(item, dict)
            ]

        if isinstance(value, dict):
            nested = extract_events(value)

            if nested:
                return nested

    return []


def require_tms_key() -> str:
    if not KEY:
        raise HTTPException(
            status_code=503,
            detail="TMS integration is not configured",
        )

    return KEY


def get_conversation_key(cid: str) -> str:
    key = CONVERSATION_KEYS.get(cid) or KEY

    if not key:
        raise HTTPException(
            status_code=503,
            detail="TMS credentials unavailable for this conversation",
        )

    return key


# =========================================================
# Authentication
# =========================================================

def hooks() -> None:
    if not EVAL_ENABLED:
        raise HTTPException(
            status_code=404,
            detail="Evaluation endpoints are disabled",
        )


def ops(password: str) -> None:
    if not OPS or password != OPS:
        raise HTTPException(
            status_code=401,
            detail="Invalid operations credentials",
        )


# =========================================================
# Conversation creation
# =========================================================

async def create(
    awb: str,
    key: str,
    event: dict | None = None,
):
    awb = (awb or "").strip()
    key = (key or "").strip()

    if not awb or not key:
        raise HTTPException(
            status_code=400,
            detail="AWB and TMS API key are required",
        )

    key_fingerprint = hashlib.sha256(
        key.encode("utf-8")
    ).hexdigest()

    lock_key = f"{key_fingerprint}:{awb}"

    async with creation_locks[lock_key]:

        # Return an existing conversation for this AWB and tenant.
        for existing in everything():
            existing_fingerprint = existing.get("key_fingerprint")

            if (
                existing.get("awb") == awb
                and existing_fingerprint == key_fingerprint
            ):
                CONVERSATION_KEYS[existing["id"]] = key
                return existing, []

        # Fetch authoritative NDR data if no event was supplied.
        if event is None:
            response = await TMS(key).call(
                "GET",
                f"/v1/ndr?awb={quote(awb, safe='')}",
            )
            event_data = find(response)

            if event_data is None and isinstance(response, dict):
                if response.get("awb"):
                    event_data = response

        else:
            event_data = event

        if not isinstance(event_data, dict):
            raise HTTPException(
                status_code=404,
                detail="No NDR found for this AWB",
            )

        customer = event_data.get("customer") or {}
        address = event_data.get("address") or {}

        if not isinstance(customer, dict):
            customer = {}

        if not isinstance(address, dict):
            address = {}

        # Store a one-way hash instead of the customer's phone number.
        raw_phone = str(customer.get("phone") or awb)

        phone_hash = hashlib.sha256(
            raw_phone.encode("utf-8")
        ).hexdigest()

        preferred_language = str(
            customer.get("preferred_language", "en")
        ).lower()

        conversation = {
            "id": uuid.uuid4().hex,
            "awb": awb,
            "key_fingerprint": key_fingerprint,
            "brand": event_data.get("brand") or "",
            "phone": phone_hash,
            "city": address.get("city") or "",
            "address": {
                "line1": address.get("line1") or "",
                "landmark": address.get("landmark") or "",
            },
            "lang": {
                "en": 0,
                "english": 0,
                "hinglish": 1,
                "hi": 2,
                "hindi": 2,
                "ta": 3,
                "tamil": 3,
            }.get(preferred_language, 0),
            "reason_code": event_data.get("reason_code", ""),
            "status": "open",
            "pending": None,
            "outcome": None,
            "timeline": [],
            "chat": [],
            "created": time.time(),
            "reminded": False,
            "resolved_at": None,
        }

        already_opted_out = db.execute(
            "SELECT 1 FROM optout WHERE phone = ?",
            (phone_hash,),
        ).fetchone()

        output = []

        if already_opted_out:
            conversation["status"] = "opted_out"
            conversation["resolved_at"] = time.time()

            timeline(
                conversation,
                "optout",
                "Previously opted out",
            )

        else:
            output = await say(
                conversation,
                "ask",
                brand=conversation["brand"] or "your",
            )

            for message in output:
                note(conversation, "agent", message["text"])

            timeline(conversation, "conversation_created")

        CONVERSATION_KEYS[conversation["id"]] = key
        save(conversation)

        return conversation, output


# =========================================================
# Customer message handling
# =========================================================

async def receive(cid: str, text: str) -> list[dict]:
    async with locks[cid]:
        conversation = load(cid)

        if not isinstance(text, str) or not text.strip():
            raise HTTPException(
                status_code=422,
                detail="Message cannot be empty",
            )

        note(conversation, "customer", text)

        key = get_conversation_key(cid)

        try:
            output = await handle(
                conversation,
                text,
                TMS(key),
            )

        except Exception as exc:
            # A failed TMS write must not discard a pending action.
            if conversation.get("pending"):
                conversation["status"] = "open"

                output = await say(
                    conversation,
                    "retry",
                )

                timeline(
                    conversation,
                    "tms_retry_required",
                    type(exc).__name__,
                )

            else:
                conversation["status"] = "handoff"

                timeline(
                    conversation,
                    "tms_error",
                    type(exc).__name__,
                )

                output = []

        for message in output:
            note(conversation, "agent", message["text"])

        if conversation["status"] == "opted_out":
            phone = conversation.get("phone")

            if phone:
                db.execute(
                    "INSERT OR IGNORE INTO optout (phone) VALUES (?)",
                    (phone,),
                )

            conversation["resolved_at"] = (
                conversation.get("resolved_at") or time.time()
            )

            timeline(conversation, "optout")

        elif conversation["status"] == "resolved":
            conversation["resolved_at"] = (
                conversation.get("resolved_at") or time.time()
            )

            timeline(
                conversation,
                "resolved",
                str((conversation.get("outcome") or {}).get("action", "")),
            )

        save(conversation)

        return output


# =========================================================
# Evaluation API
# =========================================================

@app.post("/api/eval/conversations")
async def start(request_data: Start):
    """
    Required evaluation contract:

    POST /api/eval/conversations

    {
        "awb": "...",
        "tms_api_key": "..."
    }

    Returns:
    {
        "conversation_id": "...",
        "messages": [{"text": "..."}]
    }
    """
    hooks()

    conversation, output = await create(
        request_data.awb,
        request_data.tms_api_key,
    )

    return {
        "conversation_id": conversation["id"],
        "messages": [
            {"text": message["text"]}
            for message in output
        ],
    }


@app.post("/api/eval/conversations/{cid}/messages")
async def eval_message(cid: str, message: Msg):
    """
    Evaluation response is returned only after receive()
    finishes its action handling and TMS write attempt.
    """
    hooks()

    output = await receive(cid, message.text)

    return {
        "messages": [
            {"text": response["text"]}
            for response in output
        ],
    }


# =========================================================
# Customer chat API
# =========================================================

@app.get("/api/chat/{cid}")
def chat(cid: str):
    conversation = load(cid)
    return conversation["chat"]


@app.post("/api/chat/{cid}")
async def chat_send(cid: str, message: Msg):
    output = await receive(cid, message.text)

    return {
        "messages": output,
    }


# =========================================================
# Operations dashboard
# =========================================================

@app.get("/api/ops")
def listing(
    x_ops: str = Header(default=""),
):
    ops(x_ops)

    conversations = everything()

    contacted = [
        conversation
        for conversation in conversations
        if conversation.get("chat")
    ]

    resolved = [
        conversation
        for conversation in contacted
        if conversation.get("status") == "resolved"
    ]

    saved = [
        conversation
        for conversation in resolved
        if (
            conversation.get("outcome") or {}
        ).get("action") != "rto"
    ]

    resolution_times = [
        conversation["resolved_at"] - conversation["created"]
        for conversation in resolved
        if conversation.get("resolved_at") is not None
    ]

    return {
        "metrics": {
            "contacted": len(contacted),
            "resolved": len(resolved),
            "rescued": len(saved),
            "rescued_pct": (
                round(100 * len(saved) / len(contacted), 1)
                if contacted else 0
            ),
            "median_minutes": (
                round(median(resolution_times) / 60, 1)
                if resolution_times else 0
            ),
        },
        "rows": [
            {
                "id": conversation["id"],
                "awb": conversation["awb"],
                "brand": conversation.get("brand", ""),
                "status": conversation["status"],
                "created": conversation.get("created"),
                "reason_code": conversation.get("reason_code", ""),
            }
            for conversation in conversations
        ],
    }


@app.get("/api/ops/{cid}")
def detail(
    cid: str,
    x_ops: str = Header(default=""),
):
    ops(x_ops)

    conversation = load(cid)

    return {
        key: conversation.get(key)
        for key in (
            "id",
            "awb",
            "brand",
            "city",
            "status",
            "chat",
            "timeline",
            "outcome",
            "pending",
            "created",
            "resolved_at",
        )
    }


@app.post("/api/ops/{cid}/{action}")
async def act(
    cid: str,
    action: str,
    message: OperatorMessage | None = None,
    x_ops: str = Header(default=""),
):
    ops(x_ops)

    async with locks[cid]:
        conversation = load(cid)

        if conversation["status"] == "opted_out":
            raise HTTPException(
                status_code=409,
                detail="Customer opted out",
            )

        if action == "takeover":
            conversation["status"] = "human"

            timeline(
                conversation,
                "human_takeover",
            )

        elif action == "release":
            if conversation["status"] != "human":
                raise HTTPException(
                    status_code=409,
                    detail="Conversation is not under human control",
                )

            conversation["status"] = "open"

            timeline(
                conversation,
                "human_release",
            )

        elif action == "send":
            if conversation["status"] != "human":
                raise HTTPException(
                    status_code=409,
                    detail="Take over the conversation before sending",
                )

            if message is None:
                raise HTTPException(
                    status_code=422,
                    detail="Operator message is required",
                )

            # This displays the operator message in the web chat.
            # It is not a WhatsApp/SMS delivery integration.
            note(conversation, "agent", message.text)

            timeline(
                conversation,
                "operator_message",
            )

        else:
            raise HTTPException(
                status_code=400,
                detail="Invalid action",
            )

        save(conversation)

        return {"ok": True}


# =========================================================
# Create test NDR
# =========================================================

@app.post("/api/ops-new")
async def new_test(
    x_ops: str = Header(default=""),
):
    ops(x_ops)

    key = require_tms_key()

    response = await TMS(key).call(
        "POST",
        "/v1/sandbox/ndr",
        {
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "en",
            "customer_name": "Test",
        },
    )

    event_data = find(response)

    if event_data is None and isinstance(response, dict):
        event_data = response

    awb = extract_awb(event_data or response)

    if not awb:
        raise HTTPException(
            status_code=502,
            detail="TMS did not return an AWB",
        )

    conversation, _ = await create(
        awb,
        key,
        event_data,
    )

    return {
        "id": conversation["id"],
        "awb": awb,
    }


# =========================================================
# Signed TMS webhook
# =========================================================

@app.post("/api/webhook")
async def webhook(
    request: Request,
    x_webhook_signature: str = Header(
        default="",
        alias="X-Webhook-Signature",
    ),
):
    if not WEBHOOK_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Webhook authentication is not configured",
        )

    raw_body = await request.body()

    if not valid_webhook_signature(
        WEBHOOK_SECRET,
        raw_body,
        x_webhook_signature,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    try:
        body = json.loads(raw_body)

    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON payload",
        )

    if not isinstance(body, dict):
        raise HTTPException(
            status_code=400,
            detail="Webhook payload must be a JSON object",
        )

    awb = extract_awb(body)

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB missing from webhook payload",
        )

    key = require_tms_key()

    # Re-fetch the authoritative NDR from TMS.
    await create(
        awb,
        key,
    )

    return {"ok": True}


# =========================================================
# TMS polling
# =========================================================

async def poll():
    key = require_tms_key()

    while True:
        try:
            page = 1

            while page:
                response = await TMS(key).call(
                    "GET",
                    f"/v1/ndr?status=open&page={page}&per_page=50",
                )

                events = extract_events(response)

                for event in events:
                    awb = event.get("awb")

                    if awb:
                        try:
                            await create(
                                str(awb),
                                key,
                                event,
                            )

                        except HTTPException as exc:
                            print(
                                "NDR creation failed:",
                                exc.status_code,
                            )

                if not isinstance(response, dict):
                    break

                page = response.get("next_page")

                if page in (None, "", 0, False):
                    break

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            print(
                "TMS polling failed:",
                type(exc).__name__,
            )

        await asyncio.sleep(300)


# =========================================================
# Reminder system
# =========================================================

def remind_due(now: float) -> list[str]:
    due = []

    for conversation in everything():
        if conversation.get("status") != "open":
            continue

        chat_history = conversation.get("chat", [])

        if not chat_history:
            continue

        last_message = chat_history[-1]

        if last_message.get("who") != "agent":
            continue

        if now - last_message.get("at", now) <= WAIT:
            continue

        due.append(conversation["id"])

    return due


async def remind(cid: str):
    async with locks[cid]:
        conversation = load(cid)

        if conversation.get("status") != "open":
            return

        if conversation.get("reminded"):
            conversation["status"] = "handoff"

            timeline(
                conversation,
                "reminder_expired",
            )

        else:
            conversation["reminded"] = True

            output = await say(
                conversation,
                "remind",
            )

            for message in output:
                note(
                    conversation,
                    "agent",
                    message["text"],
                )

            timeline(
                conversation,
                "reminder_sent",
            )

        save(conversation)


async def reminders():
    while True:
        try:
            for cid in remind_due(time.time()):
                try:
                    await remind(cid)

                except asyncio.CancelledError:
                    raise

                except Exception as exc:
                    print(
                        "Reminder failed:",
                        type(exc).__name__,
                    )

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            print(
                "Reminder loop failed:",
                type(exc).__name__,
            )

        await asyncio.sleep(30)


# =========================================================
# Application lifecycle
# =========================================================

@app.on_event("startup")
async def boot():
    app.state.tasks = [
        asyncio.create_task(reminders()),
    ]

    if KEY and POLL_ENABLED:
        app.state.tasks.append(
            asyncio.create_task(poll())
        )


@app.on_event("shutdown")
async def shutdown():
    tasks = getattr(app.state, "tasks", [])

    for task in tasks:
        task.cancel()

    if tasks:
        await asyncio.gather(
            *tasks,
            return_exceptions=True,
        )

    db.close()


# =========================================================
# Frontend pages
# =========================================================

@app.get("/chat")
def chat_page():
    return FileResponse(
        str(ROOT / "static" / "chat.html")
    )


@app.get("/")
def console():
    return FileResponse(
        str(ROOT / "static" / "console.html")
    )
