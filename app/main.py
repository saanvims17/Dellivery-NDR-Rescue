
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import itertools
import json
import os
import sqlite3
import sys
import time
import uuid

from collections import defaultdict
from pathlib import Path
from statistics import median
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from cryptography.fernet import Fernet, InvalidToken

load_dotenv(Path(__file__).resolve().parent.parent / ".env") if "pytest" not in sys.modules else None

from .agent import handle, is_stop, say, valid_webhook_signature
from .tms import TMS
from .whatsapp import (
    normalize_phone,
    phone_digest,
    encrypt_phone,
    decrypt_phone,
    parse_form,
    valid_twilio_signature,
    twiml,
    send_whatsapp_message,
)


# =========================================================
# Configuration
# =========================================================

ROOT = Path(__file__).resolve().parent.parent
if "pytest" not in sys.modules:
    load_dotenv(ROOT / ".env")
DB_PATH = Path(os.getenv("DB_PATH", str(ROOT / "ndr.db")))

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

KEY = os.getenv("TMS_KEY", "").strip()
OPS = os.getenv("OPS_PASSWORD", "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
PHONE_HASH_SECRET = os.getenv("PHONE_HASH_SECRET", "") or TWILIO_AUTH_TOKEN
TWILIO_PUBLIC_BASE_URL = os.getenv("TWILIO_PUBLIC_BASE_URL", "").rstrip("/")

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
TWILIO_WHATSAPP_FROM = os.getenv(
    "TWILIO_WHATSAPP_FROM",
    "+14155238886",
).strip()
DEMO_CUSTOMER_PHONE = os.getenv("DEMO_CUSTOMER_PHONE", "").strip()

SEND_REAL = os.getenv("SEND_TO_REAL_CUSTOMERS", "0") == "1"
BACKGROUND: set = set()

WAIT = max(60, int(os.getenv("REMIND_AFTER", "1800")))
POLL_ENABLED = os.getenv("POLL", "0") == "1"
EVAL_ENABLED = os.getenv("EVAL_HOOKS", "0") == "1"

app = FastAPI(title="Dellivery NDR Rescue")


@app.get("/health")
def health():
    """Lightweight liveness endpoint for Render/ngrok and uptime checks."""
    return {"status": "ok"}


@app.get("/health/ready")
def readiness():
    """Report dependency configuration without exposing credentials."""
    try:
        db.execute("SELECT 1").fetchone()
        database_ok = True
    except sqlite3.Error:
        database_ok = False

    twilio_ok = all((
        bool(TWILIO_AUTH_TOKEN),
        bool(TWILIO_PUBLIC_BASE_URL),
        bool(PHONE_HASH_SECRET),
        bool(TWILIO_ACCOUNT_SID),
    ))
    tms_ok = bool(os.getenv("TMS_KEY", "").strip() or KEY)
    return {
        "status": "ready" if database_ok else "degraded",
        "database": "ok" if database_ok else "error",
        "tms_configured": tms_ok,
        "twilio_configured": twilio_ok,
        "real_customer_messaging": SEND_REAL,
        "polling_enabled": POLL_ENABLED,
    }


@app.middleware("http")
async def security_response_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response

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

db.execute("""
    CREATE TABLE IF NOT EXISTS twilio_messages (
        sid TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL,
        received_at REAL NOT NULL,
        response TEXT
    )
""")

def ensure_twilio_response_column() -> None:
    """Migrate older databases and lightweight test databases in place."""
    columns = {
        row[1] for row in db.execute("PRAGMA table_info(twilio_messages)").fetchall()
    }
    if "response" not in columns:
        db.execute("ALTER TABLE twilio_messages ADD COLUMN response TEXT")

db.execute("""
    CREATE TABLE IF NOT EXISTS twilio_outbound (
        conversation_id TEXT PRIMARY KEY,
        sid TEXT,
        status TEXT NOT NULL,
        created_at REAL NOT NULL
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

def _conversation_cipher():
    secret = PHONE_HASH_SECRET
    if not secret:
        return None
    key = base64.urlsafe_b64encode(
        hashlib.sha256(("dellivery-conversation-v1:" + secret).encode()).digest()
    )
    return Fernet(key)


def _encode_conversation(conversation: dict) -> str:
    payload = json.dumps(conversation, ensure_ascii=False)
    cipher = _conversation_cipher()
    if not cipher:
        # Local tests and offline development can run without secrets. Production
        # must set PHONE_HASH_SECRET; startup emits a warning otherwise.
        return payload
    return "enc:" + cipher.encrypt(payload.encode("utf-8")).decode("ascii")


def _decode_conversation(value: str) -> dict:
    if value.startswith("enc:"):
        cipher = _conversation_cipher()
        if not cipher:
            raise HTTPException(status_code=503, detail="Conversation encryption key is not configured")
        try:
            value = cipher.decrypt(value[4:].encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, UnicodeDecodeError):
            raise HTTPException(status_code=500, detail="Stored conversation cannot be decrypted")
    return json.loads(value)


def save(conversation: dict) -> None:
    """Persist conversations encrypted at rest when PHONE_HASH_SECRET is set."""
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
            _encode_conversation(safe_conversation),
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

    conversation = _decode_conversation(result[0])
    if not result[0].startswith("enc:") and _conversation_cipher():
        save(conversation)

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
        conversation = _decode_conversation(row[0])

        # Never expose a legacy credential through dashboard data.
        legacy_key = conversation.pop("key", None)

        if legacy_key:
            CONVERSATION_KEYS[conversation["id"]] = legacy_key
            save(conversation)
        elif not row[0].startswith("enc:") and _conversation_cipher():
            save(conversation)

        conversations.append(conversation)

    return conversations


def note(conversation: dict, who: str, text: str) -> None:
    # Conversation history is visible in the ops console and is also retained
    # for support diagnostics. Do not persist customer PII in that log.
    safe_text = text
    if who == "customer":
        from .guardrails import looks_like_address, mask_pii
        safe_text = "[ADDRESS REDACTED]" if looks_like_address(text) else mask_pii(text)
    conversation.setdefault("chat", []).append({
        "who": who,
        "text": safe_text,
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


async def fetch_ndr_event(tms: TMS, awb: str) -> dict | None:
    """Resolve an AWB to its NDR, using the documented shipment endpoint as fallback."""
    response = await tms.call(
        "GET",
        f"/v1/ndr?awb={quote(awb, safe='')}",
    )
    event = find(response)
    if event is not None:
        return event

    # Some sandbox versions expose the NDR reason only through the shipment
    # resource; do not assume the undocumented ?awb= list filter is supported.
    shipment = await tms.get_shipments(awb)
    event = find(shipment)
    if event is not None:
        return event
    if isinstance(shipment, dict) and shipment.get("awb"):
        return shipment
    return None


def recipient_for(event) -> str | None:
    """DEMO_CUSTOMER_PHONE always wins, so test data never messages strangers."""
    if DEMO_CUSTOMER_PHONE:
        return DEMO_CUSTOMER_PHONE
    customer = (event or {}).get("customer") or {}
    phone = str(customer.get("phone") or "") if isinstance(customer, dict) else ""
    return phone if SEND_REAL and normalize_phone(phone) else None


async def push(conversation: dict, texts: list[str]) -> str:
    """Send a late reply over WhatsApp, unless the recipient opted out."""
    phone_hash = conversation.get("phone")
    if conversation.get("status") == "opted_out" or (
        phone_hash and db.execute(
            "SELECT 1 FROM optout WHERE phone = ?",
            (phone_hash,),
        ).fetchone()
    ):
        return "skipped_opted_out"

    to = decrypt_phone(conversation.get("phone_ciphertext"), PHONE_HASH_SECRET)
    if not to:
        return "web_only"
    try:
        for text in texts:
            await send_whatsapp_message(
                TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM, to, text)
        return "sent"
    except Exception as exc:
        timeline(conversation, "whatsapp_send_failed", type(exc).__name__)
        return "failed"


def require_tms_key() -> str:
    """Read the TMS credential at request time, not only at module import.

    Render injects environment variables into each running process at deploy
    time. Reading the current process environment here also avoids relying on
    a stale module-level value if configuration is refreshed during runtime.
    """
    global KEY

    configured_key = os.environ.get("TMS_KEY")
    key = configured_key.strip() if configured_key is not None else KEY

    if not key:
        raise HTTPException(
            status_code=503,
            detail="TMS integration is not configured",
        )

    KEY = key
    return key


def get_conversation_key(cid: str) -> str:
    key = CONVERSATION_KEYS.get(cid) or require_tms_key()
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


_OPS_FAILURES: dict[str, list[float]] = {}

def ops(password: str, request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    failures = [stamp for stamp in _OPS_FAILURES.get(client, []) if now - stamp < 60]
    _OPS_FAILURES[client] = failures
    if len(failures) >= 10:
        raise HTTPException(status_code=429, detail="Too many sign-in attempts")
    if not OPS or not hmac.compare_digest(password or "", OPS):
        failures.append(now)
        _OPS_FAILURES[client] = failures
        raise HTTPException(status_code=401, detail="Invalid operations credentials")
    _OPS_FAILURES.pop(client, None)


# =========================================================
# Conversation creation
# =========================================================

async def create(
    awb: str,
    key: str,
    event: dict | None = None,
    channel: bool = False,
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
                # a new start on a finished shipment gets a fresh conversation
                and (channel or event is not None
                     or existing.get("status") in ("open", "human", "opted_out"))
            ):
                CONVERSATION_KEYS[existing["id"]] = key
                to = recipient_for(event) if channel else None
                if to and existing.get("status") == "open":
                    existing["phone"] = phone_digest(to, PHONE_HASH_SECRET) or existing["phone"]
                    existing["phone_ciphertext"] = encrypt_phone(to, PHONE_HASH_SECRET)
                    save(existing)
                    await send_initial_whatsapp(existing, to)
                return existing, []

        # Fetch authoritative NDR data if no event was supplied.
        if event is None:
            event_data = await fetch_ndr_event(TMS(key), awb)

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
        raw_phone = str(customer.get("phone") or "").strip()

        to = recipient_for(event_data) if channel else None
        if to:
            raw_phone = to

        # Use the same canonical E.164 representation as Twilio.
        phone_hash = phone_digest(raw_phone, PHONE_HASH_SECRET) if raw_phone else None

        # Preserve a non-matchable fallback when the TMS has no phone.
        if not phone_hash:
            phone_hash = hashlib.sha256(
                awb.encode("utf-8")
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
            "phone_ciphertext": encrypt_phone(to, PHONE_HASH_SECRET) if to else None,
            "city": address.get("city") or "",
            "address": {
                "line1": address.get("line1") or "",
                "landmark": address.get("landmark") or "",
            },
            "language_selected": False,
            "lang": {
                "en": 0,
                "english": 0,
                "hinglish": 1,
                "hi": 2,
                "hindi": 2,
                "kn": 4,
                "kannada": 4,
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
            output = await say(conversation, "language")

            for message in output:
                note(conversation, "agent", message["text"])

            timeline(conversation, "conversation_created")

        CONVERSATION_KEYS[conversation["id"]] = key
        save(conversation)
        if to:
            await send_initial_whatsapp(conversation, to)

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
            if is_stop(text):
                output = await handle(conversation, text, TMS(key))
            elif conversation.get("status") == "human":
                output = await say(conversation, "human")
            elif conversation.get("status") == "handoff":
                output = await say(conversation, "handoff")
            elif conversation.get("status") in {"resolved", "closed"}:
                output = await say(conversation, "closed")
            else:
                output = await handle(conversation, text, TMS(key))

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

                output = await say(conversation, "handoff")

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

            for other in everything():
                if (other["id"] != cid and other.get("phone") == phone
                        and other.get("status") in ("open", "human", "handoff")):
                    other.update(status="opted_out", pending=None)
                    timeline(other, "optout")
                    save(other)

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

    if not output and conversation["status"] == "open":
        output = [m for m in conversation["chat"] if m["who"] == "agent"][:1]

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
def chat_token(cid: str) -> str:
    """Derive a customer-chat capability without storing a bearer secret."""
    if not PHONE_HASH_SECRET:
        raise HTTPException(status_code=503, detail="Customer chat access is not configured")
    return hmac.new(
        PHONE_HASH_SECRET.encode(),
        ("dellivery-chat-v1:" + cid).encode(),
        hashlib.sha256,
    ).hexdigest()


def require_chat_access(cid: str, supplied: str) -> None:
    expected = chat_token(cid)
    if not supplied or not hmac.compare_digest(expected, supplied):
        raise HTTPException(status_code=404, detail="Conversation not found")


@app.get("/api/chat/{cid}")
def chat(cid: str, x_chat_token: str = Header(default="", alias="X-Chat-Token")):
    require_chat_access(cid, x_chat_token)
    conversation = load(cid)
    return conversation["chat"]


@app.post("/api/chat/{cid}")
async def chat_send(
    cid: str,
    message: Msg,
    x_chat_token: str = Header(default="", alias="X-Chat-Token"),
):
    require_chat_access(cid, x_chat_token)
    output = await receive(cid, message.text)

    return {
        "messages": output,
    }


# =========================================================
# Operations dashboard
# =========================================================

@app.get("/api/ops")
def listing(
    request: Request,
    x_ops: str = Header(default=""),
):
    ops(x_ops, request)

    conversations = everything()

    contacted = [
        conversation
        for conversation in conversations
        if conversation.get("whatsapp") == "sent"
        or any(item.get("who") == "customer" for item in conversation.get("chat", []))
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
    request: Request,
    x_ops: str = Header(default=""),
):
    ops(x_ops, request)

    conversation = load(cid)

    result = {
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
    result["chat_access_token"] = chat_token(cid)
    return result


@app.post("/api/ops/{cid}/{action}")
async def act(
    cid: str,
    action: str,
    request: Request,
    message: OperatorMessage | None = None,
    x_ops: str = Header(default=""),
):
    ops(x_ops, request)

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

            recipient = decrypt_phone(conversation.get("phone_ciphertext"), PHONE_HASH_SECRET)
            if not recipient:
                raise HTTPException(status_code=409, detail="Customer WhatsApp number is unavailable for this conversation")
            try:
                sid = await send_whatsapp_message(
                    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN,
                    TWILIO_WHATSAPP_FROM, recipient, message.text,
                )
            except Exception as exc:
                timeline(conversation, "operator_message_failed", type(exc).__name__)
                save(conversation)
                raise HTTPException(status_code=502, detail="WhatsApp message could not be delivered")

            note(conversation, "agent", message.text)
            timeline(conversation, "operator_message", sid)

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

def twilio_error(exc) -> str:
    try:
        response = exc.response
        return f"Twilio HTTP {response.status_code}, code {response.json().get('code')}"
    except Exception:
        return type(exc).__name__


async def send_initial_whatsapp(
    conversation: dict,
    recipient: str,
) -> str:
    status = await _send_initial(conversation, recipient)
    conversation["whatsapp"] = status
    save(conversation)
    return status


async def _send_initial(conversation: dict, recipient: str) -> str:
    """Send one initial greeting with database-backed duplicate protection."""

    cid = conversation["id"]

    phone_hash = conversation.get("phone")
    if conversation.get("status") == "opted_out" or (
        phone_hash and db.execute(
            "SELECT 1 FROM optout WHERE phone = ?",
            (phone_hash,),
        ).fetchone()
    ):
        return "skipped_opted_out"

    if not normalize_phone(recipient):
        return "skipped: set DEMO_CUSTOMER_PHONE"

    missing = [name for name, value in (
        ("TWILIO_ACCOUNT_SID", TWILIO_ACCOUNT_SID),
        ("TWILIO_AUTH_TOKEN", TWILIO_AUTH_TOKEN),
    ) if not value]
    if missing:
        return "skipped: set " + ", ".join(missing)

    greeting = next(
        (
            item.get("text", "")
            for item in conversation.get("chat", [])
            if item.get("who") == "agent" and item.get("text")
        ),
        "",
    )

    if not greeting:
        return "skipped_no_greeting"

    cursor = db.execute(
        """
        INSERT OR IGNORE INTO twilio_outbound
        (conversation_id, sid, status, created_at)
        VALUES (?, NULL, 'sending', ?)
        """,
        (cid, time.time()),
    )

    if cursor.rowcount == 0:
        row = db.execute(
            "SELECT status FROM twilio_outbound WHERE conversation_id = ?",
            (cid,),
        ).fetchone()
        if not row or row[0] != "failed":
            return row[0] if row else "duplicate_prevented"
        db.execute(
            "UPDATE twilio_outbound SET sid = NULL, status = 'sending', created_at = ? WHERE conversation_id = ? AND status = 'failed'",
            (time.time(), cid),
        )

    try:
        sid = await send_whatsapp_message(
            TWILIO_ACCOUNT_SID,
            TWILIO_AUTH_TOKEN,
            TWILIO_WHATSAPP_FROM,
            recipient,
            greeting,
        )

        db.execute(
            """
            UPDATE twilio_outbound
            SET sid = ?, status = 'sent'
            WHERE conversation_id = ?
            """,
            (sid, cid),
        )
        timeline(conversation, "whatsapp_greeting_sent")
        save(conversation)
        return "sent"

    except Exception as exc:
        db.execute(
            """
            UPDATE twilio_outbound
            SET status = 'failed'
            WHERE conversation_id = ?
            """,
            (cid,),
        )
        reason = twilio_error(exc)
        timeline(conversation, "whatsapp_greeting_failed", reason)
        return "failed: " + reason


TEST_REASONS = itertools.cycle((
    "CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "COD_NOT_READY",
    "CUSTOMER_REFUSED", "FUTURE_DELIVERY_REQUESTED",
))


@app.post("/api/ops-new")
async def new_test(
    request: Request,
    x_ops: str = Header(default=""),
):
    ops(x_ops, request)

    key = require_tms_key()

    response = await TMS(key).call(
        "POST",
        "/v1/sandbox/ndr",
        {
            "reason_code": next(TEST_REASONS),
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

    # A partial create response is re-read from the TMS.
    full = event_data if isinstance(event_data, dict) and "reason_code" in event_data else None
    conversation, _ = await create(awb, key, full, channel=True)

    return {
        "id": conversation["id"],
        "awb": awb,
        "whatsapp": conversation.get("whatsapp") or "skipped: set DEMO_CUSTOMER_PHONE",
    }


# =========================================================
# Twilio WhatsApp inbound webhook
# =========================================================

@app.post("/webhooks/twilio/whatsapp")
async def twilio_whatsapp(request: Request):
    if not TWILIO_AUTH_TOKEN or not TWILIO_PUBLIC_BASE_URL or not PHONE_HASH_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Twilio integration is not configured",
        )

    raw_body = await request.body()
    params = parse_form(raw_body)

    # Twilio sends a single value for these fields.
    def field(name: str) -> str:
        values = params.get(name, [])
        return values[0] if values else ""

    signature = request.headers.get("X-Twilio-Signature", "")
    callback_url = (
        TWILIO_PUBLIC_BASE_URL + "/webhooks/twilio/whatsapp"
    )

    if not valid_twilio_signature(
        TWILIO_AUTH_TOKEN,
        callback_url,
        params,
        signature,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid Twilio signature",
        )

    sender = field("From")
    message = field("Body")
    message_sid = field("MessageSid")

    if not sender or not message_sid:
        raise HTTPException(
            status_code=400,
            detail="Missing WhatsApp sender or MessageSid",
        )

    sender_hash = phone_digest(sender, PHONE_HASH_SECRET)

    if not sender_hash:
        return Response(
            twiml(["We couldn't identify this delivery. Please contact the seller for help."]),
            media_type="application/xml",
        )

    # STOP is global for this WhatsApp sender, not scoped to one AWB.
    # Persist it even when no active conversation can be found.
    if is_stop(message):
        ensure_twilio_response_column()
        try:
            db.execute(
                """
                INSERT INTO twilio_messages (sid, conversation_id, received_at, response)
                VALUES (?, '', ?, NULL)
                """,
                (message_sid, time.time()),
            )
        except sqlite3.IntegrityError:
            row = db.execute(
                "SELECT response FROM twilio_messages WHERE sid = ?",
                (message_sid,),
            ).fetchone()
            if row and row[0]:
                return Response(row[0], media_type="application/xml")
            raise HTTPException(status_code=503, detail="Inbound message is still processing")

        db.execute(
            "INSERT OR IGNORE INTO optout (phone) VALUES (?)",
            (sender_hash,),
        )
        for row in db.execute(
            "SELECT id, data FROM conv ORDER BY rowid DESC"
        ).fetchall():
            try:
                saved = _decode_conversation(row[1])
            except (TypeError, ValueError, HTTPException):
                continue
            if saved.get("phone") != sender_hash:
                continue
            if saved.get("status") != "opted_out" or saved.get("pending") is not None:
                saved["status"] = "opted_out"
                saved["pending"] = None
                saved["resolved_at"] = saved.get("resolved_at") or time.time()
                timeline(saved, "optout", "Twilio STOP")
                save(saved)

        response_xml = twiml([
            "You have been opted out and will not receive further delivery messages."
        ])
        db.execute(
            "UPDATE twilio_messages SET response = ? WHERE sid = ?",
            (response_xml, message_sid),
        )
        return Response(response_xml, media_type="application/xml")

    # Find the newest active conversation without storing the sender's raw phone number.
    matching_conversations = []

    for row in db.execute(
        "SELECT id, data FROM conv ORDER BY rowid DESC"
    ).fetchall():
        try:
            saved = _decode_conversation(row[1])
        except (TypeError, ValueError):
            continue

        if saved.get("phone") == sender_hash:
            matching_conversations.append(
                (row[0], saved.get("status"))
            )

    # Prefer the newest open conversation.
    conversation_id = next(
        (
            cid for cid, status in matching_conversations
            if status in ("open", "human", "handoff")
        ),
        matching_conversations[0][0] if matching_conversations else None,
    )

    if not conversation_id:
        return Response(
            twiml(["We couldn't find an active delivery conversation for this number. Please contact the seller for assistance."]),
            media_type="application/xml",
        )

    if not message.strip():
        return Response(twiml([]), media_type="application/xml")

    # Store the response with the inbound SID. Twilio retries must replay the
    # exact original TwiML without running the agent or TMS action a second time.
    ensure_twilio_response_column()
    try:
        db.execute(
            """
            INSERT INTO twilio_messages (sid, conversation_id, received_at, response)
            VALUES (?, ?, ?, NULL)
            """,
            (message_sid, conversation_id, time.time()),
        )
    except sqlite3.IntegrityError:
        row = db.execute(
            "SELECT response FROM twilio_messages WHERE sid = ?",
            (message_sid,),
        ).fetchone()
        if row and row[0]:
            return Response(row[0], media_type="application/xml")
        # Processing for this SID has not finished (or the prior attempt was
        # interrupted). Ask Twilio to retry instead of acknowledging silently.
        raise HTTPException(status_code=503, detail="Inbound message is still processing")

    # Twilio gives up after 15 s; slow TMS retries are answered over REST instead.
    task = asyncio.create_task(receive(conversation_id, message))
    done, _ = await asyncio.wait({task}, timeout=10)

    if not done:
        BACKGROUND.add(task)

        async def later():
            try:
                replies = await task
                await push(load(conversation_id), [r["text"] for r in replies])
            finally:
                BACKGROUND.discard(task)

        follow_up = asyncio.create_task(later())
        BACKGROUND.add(follow_up)
        follow_up.add_done_callback(BACKGROUND.discard)
        return Response(twiml([]), media_type="application/xml")

    try:
        output = task.result()
        response_xml = twiml([item["text"] for item in output])
        db.execute(
            "UPDATE twilio_messages SET response = ? WHERE sid = ?",
            (response_xml, message_sid),
        )
    except Exception:
        # Allow Twilio to retry if processing did not complete.
        db.execute("DELETE FROM twilio_messages WHERE sid = ?", (message_sid,))
        raise

    return Response(response_xml, media_type="application/xml")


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
        channel=True,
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
                                # never flood the demo phone from a backlog
                                channel=not DEMO_CUSTOMER_PHONE,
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
        if conversation.get("status") != "open" or conversation.get("pending"):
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

        if conversation.get("status") != "open" or conversation.get("pending"):
            return

        if conversation.get("reminded"):
            conversation["status"] = "handoff"

            timeline(
                conversation,
                "reminder_expired",
            )

        else:
            conversation["reminded"] = True
            # Persist the one-shot claim before the external send. A process
            # restart after delivery must not schedule the same reminder again.
            save(conversation)

            output = await say(conversation, "remind")
            for message in output:
                note(conversation, "agent", message["text"])

            # push() is the single delivery path. Previously this code sent
            # directly through Twilio and then called push(), duplicating the
            # reminder to the same WhatsApp recipient.
            delivery = await push(conversation, [m["text"] for m in output])
            timeline(
                conversation,
                "reminder_sent",
                delivery,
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
    model = os.getenv("OPENAI_MODEL", "").strip() or "gpt-4.1-mini"
    print("AI agent:", f"ON ({model})" if os.getenv("OPENAI_API_KEY", "").strip() else "OFF (rules only)", flush=True)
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
