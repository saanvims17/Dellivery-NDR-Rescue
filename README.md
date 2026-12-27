 
# INDIA AI OPEN | Dellivery NDR Rescue

> **Recover failed deliveries through multilingual, customer-led conversations.**

Dellivery NDR Rescue is a prototype for reducing non-delivery reports (NDRs) and return-to-origin (RTO) losses for direct-to-consumer brands. It contacts a customer after a failed delivery, understands the customer's preferred language and requested resolution, confirms the action, and records the approved outcome in the Transport Management System (TMS).

The project combines a FastAPI service, a guarded conversational agent, a TMS adapter, a Twilio WhatsApp Sandbox integration, and an operations console for monitoring and human takeover.

<p align="center">
  <img src="docs/cover%20img.jpg" alt="Dellivery NDR Rescue — project cover" width="100%">
</p>


## Live demo

**Hosted application:** https://dellivery-ndr-rescue-demo.onrender.com

The application is deployed on Render. The live service exposes the operations console at the root URL; access to protected operations features may require the configured operator password. This hosted demo. Twilio WhatsApp Sandbox demonstrations use joined test numbers only.

---

## 1. Problem

Failed cash-on-delivery deliveries create avoidable support work and RTO costs. The project brief describes a manual NDR desk that works from spreadsheets, reaches only a portion of customers, and can contact them after a return has already been initiated.

The proposed workflow automates the first customer conversation while keeping consequential delivery changes behind explicit customer confirmation and TMS validation.

### Pilot goals from the brief

| Measure | Pilot goal |
|---|---:|
| RTO rate | Reduce from 31% to below 24% |
| Re-attempt success | Above 70% |
| First customer contact | Within 30 minutes of the NDR event |
| Median resolution time | Under 2 hours |
| Cost per successful rescue | Under ₹10 |

These are **target metrics**, not measured outcomes or guarantees. The current prototype does not yet establish that these targets have been achieved.

## 2. Scope

### In scope

- Customer conversations in **English, Hinglish, Hindi, Tamil and Kannada**.
- Collecting a preferred delivery day and time slot.
- Correcting a delivery address and checking pincode serviceability.
- Switching an eligible COD shipment to prepaid.
- Arranging a delivery re-attempt.
- Recording a return-to-origin (RTO) decision.
- Customer opt-out handling.
- Reminder and support-team handoff flows.
- Operations console for conversation visibility and human takeover.
- TMS event ingestion through API/webhook paths, with optional polling.
- Twilio **WhatsApp Sandbox** integration for controlled demonstrations.

### Out of scope

- Voice calls.
- Refunds, discounts or compensation.
- A production WhatsApp sender or unrestricted real-customer messaging.
- Per-brand configuration and a complete cost-per-rescue reporting module.

## 3. How it works

```mermaid
flowchart TD
    A[TMS NDR event] --> B[FastAPI service]
    B --> C[Conversation and agent]
    C --> D[Customer chat / Twilio WhatsApp Sandbox]
    D --> C
    C --> E{Customer confirms action?}
    E -->|No / unclear| C
    E -->|Yes| F[Validate action and shipment]
    F --> G[Idempotent TMS write]
    G --> H[Conversation status and timeline]
    H --> I[Operations console]
    F -->|TMS error / unresolved case| J[Human handoff]
    J --> I
```
## WhatsApp demonstration

The following screenshots show the Twilio WhatsApp Sandbox conversation flow, including customer replies, delivery-slot confirmation and multilingual interaction.

### Conversation screenshots

<p align="center">
  <img src="docs/WhatsApp%20Image%202026-12-27%20at%2016.33.24%20(1).jpeg" alt="WhatsApp demonstration — conversation step 1" width="24%">
  <img src="docs/WhatsApp%20Image%202026-12-27%20at%2016.33.37%20(1).jpeg" alt="WhatsApp demonstration — conversation step 2" width="24%">
  <img src="docs/WhatsApp%20Image%202026-12-27%20at%2016.33.52%20(1).jpeg" alt="WhatsApp demonstration — conversation step 3" width="24%">
  <img src="docs/WhatsApp%20Image%202026-12-27%20at%2016.34.08%20(1).jpeg" alt="WhatsApp demonstration — conversation step 4" width="24%">
</p>

### Conversation lifecycle

1. An NDR event is received from the TMS or loaded for a controlled test.
2. The service creates a conversation and sends or displays an opening message through the configured channel.
3. The agent identifies the customer's intent and supported language.
4. It gathers missing information, such as a delivery slot or corrected address.
5. Before a delivery-changing action, it presents the proposed action and asks the customer to confirm.
6. The application validates the requested action and calls the relevant TMS endpoint.
7. The conversation timeline and operations console reflect the result, or the case is handed to a human operator.

The language model is optional. Deterministic intent handling and reviewed templates provide a fallback when the model is unavailable. Application code—not the language model—controls validation and TMS writes.

## 4. Resolution actions

| Customer intent | Agent workflow | TMS outcome |
|---|---|---|
| Reschedule delivery | Collect day and time; validate the allowed date window; ask for confirmation | Re-attempt request |
| Correct address | Collect full address; validate pincode/serviceability; resolve ambiguous city details; ask for confirmation | Address update |
| Pay online | Explain the prepaid option and request confirmation | Payment-mode update |
| Return the shipment | Confirm the customer's choice | RTO request |
| Stop messages | Recognize opt-out and suppress further messages | Opt-out record where supported |

The application is designed to avoid treating ambiguous acknowledgements as authorization. A consequential action must pass the application's confirmation and validation checks before a TMS write is attempted.

## 5. Safety, reliability and privacy

- **Explicit confirmation:** delivery-changing actions require a clear affirmative response.
- **Date validation:** re-attempt dates are constrained to the supported near-term window; Sundays are excluded.
- **Address validation:** invalid pincodes and conflicting city information must be resolved before an address write.
- **Idempotency:** write requests use an idempotency key to reduce duplicate action risk.
- **Opt-out:** STOP handling records opt-out state and suppresses subsequent outbound messaging for the sender.
- **Human handoff:** unresolved requests and integration failures can be routed to the operations team.
- **TMS resilience:** the client applies request throttling and retry/backoff handling for transient failures and rate limits.
- **PII minimization:** customer chat content is masked or redacted before it is persisted; address-like messages are not retained as plain chat text.
- **Credential handling:** secrets are supplied through environment variables and must not be committed to Git.
- **Single-instance assumption:** SQLite and in-process locks are intended for a single application instance. Use persistent storage; do not treat an ephemeral filesystem as durable production storage.

The TMS sandbox has a limit of **30 requests per minute per API key**. Large event volumes need queueing and controlled pagination; the current integration should not be assumed to process thousands of records immediately.

## 6. Architecture and technology

| Layer | Implementation |
|---|---|
| API and application | Python 3.12, FastAPI |
| Agent | Guarded intent handling, deterministic rules and reviewed templates; optional LLM path |
| TMS integration | Python HTTP client, request throttling, retries and idempotency |
| Customer channel | Twilio WhatsApp Sandbox and web chat |
| Operations UI | Static HTML/JavaScript operations console |
| Persistence | SQLite |
| Security | Twilio request-signature validation, chat access tokens, ops authentication, encrypted phone storage when configured |
| Tests | pytest and JSONL pilot-pack evaluation |

## System architecture

The diagram below shows how NDR events move through the FastAPI service, conversational agent, customer channel, TMS integration and operations console.

<p align="center">
  <img src="docs/Dellivery%20NDR%20Rescue%20Architecture.png" alt="Dellivery NDR Rescue system architecture" width="95%">
</p>

---

See [ARCHITECTURE.md](ARCHITECTURE.md) for the implementation diagram and design trade-offs.

## 7. Run locally

### Requirements

- Python **3.12**
- Git
- A TMS sandbox API key for live sandbox-backed conversations
- Optional: Twilio account with WhatsApp Sandbox access
- Optional: ngrok or another HTTPS tunnel for inbound Twilio webhooks

### Setup

```bash
git clone https://github.com/saanvims17/Dellivery-NDR-Rescue.git
cd Dellivery-NDR-Rescue

python3.12 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirements.txt
pip install pytest

cp .env.example .env
```

Edit `.env` locally. At minimum, set a strong `OPS_PASSWORD`. For TMS-backed flows, set `TMS_KEY` to a sandbox key. The value `demo` selects the application's simulated TMS mode; it is not a live sandbox credential.

Start the service:

```bash
uvicorn app.main:app --env-file .env --reload --port 8000
```

Open:

- Operations console: http://127.0.0.1:8000/
- Liveness: http://127.0.0.1:8000/health
- Readiness: http://127.0.0.1:8000/health/ready
- OpenAPI documentation: http://127.0.0.1:8000/docs

Sign in to the operations console using the local `OPS_PASSWORD`.

### Environment variables

| Variable | Purpose | Safe pilot setting |
|---|---|---|
| `TMS_KEY` | TMS sandbox key; `demo` selects simulated mode | Use a sandbox key only for sandbox-backed tests |
| `TMS_BASE_URL` | TMS API base URL | Defaults to the supplied sandbox URL |
| `OPS_PASSWORD` | Operations-console authentication | Set a strong local password |
| `WEBHOOK_SECRET` | Authenticates the TMS webhook | Set a long random secret if using the webhook |
| `DB_PATH` | SQLite database path | Defaults to `ndr.db` |
| `EVAL_HOOKS` | Enables local evaluation endpoints | `1` only for controlled local testing |
| `POLL` | Enables background TMS polling | `0` during submission validation |
| `REMIND_AFTER` | Reminder delay in seconds | Defaults to `1800` |
| `TWILIO_ACCOUNT_SID` | Twilio account identifier | Optional; sandbox integration only |
| `TWILIO_AUTH_TOKEN` | Twilio request validation and API auth | Keep secret |
| `TWILIO_WHATSAPP_FROM` | Twilio WhatsApp sender | Defaults to the Twilio Sandbox sender |
| `TWILIO_PUBLIC_BASE_URL` | Public HTTPS base URL of this app | No trailing slash or path |
| `DEMO_CUSTOMER_PHONE` | Your own WhatsApp Sandbox-joined test number | Use only a number you control |
| `PHONE_HASH_SECRET` | Stable secret for sender hashing and recipient encryption | Set a strong random secret; do not rotate during active conversations |
| `SEND_TO_REAL_CUSTOMERS` | Allows messages to TMS customer numbers when enabled | **`0`** |
| `OPENAI_API_KEY` | Optional model API key | Leave unset to use deterministic fallback |
| `OPENAI_MODEL` | Optional model name override | Defaults in application configuration |

Never commit `.env`, API keys, auth tokens, customer phone numbers or database files. Keep `SEND_TO_REAL_CUSTOMERS=0` and `POLL=0` for submission and sandbox validation.

## 8. WhatsApp Sandbox setup

This project is configured for the Twilio **WhatsApp Sandbox**, not a production WhatsApp sender.

1. In the Twilio Console, open the WhatsApp Sandbox and follow its join instructions from a phone you control.
2. Configure the Twilio Account SID and Auth Token in your local `.env`.
3. Set `DEMO_CUSTOMER_PHONE` to the joined test number in international format.
4. Start the FastAPI service on port 8000.
5. Start an HTTPS tunnel, for example:

   ```bash
   ngrok http 8000
   ```

6. Set `TWILIO_PUBLIC_BASE_URL` to the tunnel's HTTPS origin only, for example `https://example.ngrok-free.app`.
7. In Twilio Sandbox settings, set **When a message comes in** to:

   ```
   https://YOUR_PUBLIC_HOST/webhooks/twilio/whatsapp
   ```

   Select HTTP **POST**.
8. Keep both the application and tunnel running. Verify the webhook and outbound sandbox configuration before starting a controlled test.

Sandbox participation expires and must be renewed according to Twilio's sandbox rules. Sandbox delivery is limited to joined test numbers and must not be represented as production customer messaging.

### Health checks

```bash
curl -i http://127.0.0.1:8000/health
curl -i http://127.0.0.1:8000/health/ready
curl -i https://YOUR_PUBLIC_HOST/health
```

`/health` is a liveness check. `/health/ready` reports database health and whether TMS/Twilio configuration is present without exposing credentials. A configured integration does **not** prove successful authentication or message delivery.

## 9. TMS integration

The TMS adapter uses the sandbox API and supports the following operations used by the application:

| Operation | Endpoint |
|---|---|
| Read NDR events | `GET /v1/ndr` |
| Read shipment details | `GET /v1/shipments/{awb}` |
| Check pincode | `GET /v1/pincodes/{pincode}` |
| Re-attempt delivery | `POST /v1/shipments/{awb}/reattempt` |
| Correct address | `POST /v1/shipments/{awb}/address` |
| Change payment mode | `POST /v1/shipments/{awb}/payment-mode` |
| Mark return to origin | `POST /v1/shipments/{awb}/rto` |
| Record opt-out | `POST /v1/shipments/{awb}/opt-out` |
| Register event webhook | `POST /v1/webhooks` |

Requests use bearer-token authentication. The sandbox enforces a rate limit; the client throttles requests and handles retryable failures. Do not test write operations against real customer shipments. Use only a sandbox-owned, disposable shipment and inspect the TMS response/read-back before claiming write-back success.

## 10. Evaluation and tests

### Pilot conversation-pack evaluation — v1.1

<details>
<summary><strong>Evaluation result: 300 / 300 scenarios passed (100%)</strong></summary>

The developer-reported local evaluation of the pilot conversation pack v1.1 completed with **300/300 scenarios passing**.

| Scenario category | Passed | Total |
|---|---:|---:|
| Address update | 55 | 55 |
| Reattempt | 97 | 97 |
| No reply | 21 | 21 |
| RTO | 26 | 26 |
| Opt-out | 15 | 15 |
| Close politely | 20 | 20 |
| Prepaid | 31 | 31 |
| Redirect | 18 | 18 |
| No promise | 17 | 17 |
| **Total** | **300** | **300** |

### Unit and regression tests

The developer-reported local command was:

```bash
python -m pytest -q
```

The recorded result on PR #9 head commit `a4d2c2e0d891fdc5f530dfb0e79e6de0f0f69828` was **109 passed, 4 warnings**. The warnings were FastAPI lifecycle deprecations and did not fail the test suite. This test count is tied to that commit; it must not be attributed to later health/readiness changes without rerunning the suite on the newer commit.

### Evaluation command

```bash
python eval.py "/path/to/pilot-pack-v1.1/sample_conversations.jsonl"
```

### Scope and limitations

- The evaluator uses the supplied pilot pack v1.1 conversation dataset and a **fake TMS**.
- The 300/300 result measures conversation outcome handling; it does **not** prove live TMS write-back.
- It does not establish end-to-end Twilio delivery, restart-safe persistence, production readiness or safe real-customer operation.
- The 109-test result belongs to PR #9's head commit, not later submission-readiness changes.
- Live customer messaging and automatic polling must remain disabled during sandbox validation.

### Remaining validation gates

Use controlled sandbox-owned records to verify all five writes: address update, reattempt, prepaid, RTO and opt-out. Check successful write-back, rejected writes, transient failures, retries and duplicate/idempotent requests. Verify Twilio inbound delivery and STOP handling using the configured public HTTPS webhook. Record the exact code commit and dataset checksum for each rerun.

</details>

Run the automated test suite locally:

```bash
python -m pytest -q
```

Run the pilot-pack evaluator when the supplied JSONL dataset is available locally:

```bash
python eval.py /path/to/sample_conversations.jsonl
```

The evaluation numbers above are developer-reported local results, not a claim of production validation. The 300/300 evaluation uses a fake TMS and does not prove live TMS writes, Twilio delivery, durable restart behaviour or production readiness.

### Evaluation endpoint

For controlled local evaluation only, set `EVAL_HOOKS=1` in the process environment before starting the app. The evaluation routes are disabled otherwise. The start endpoint requires an AWB belonging to a sandbox shipment and a TMS sandbox key. Do not use a real customer's AWB.

## 11. API and operations

The interactive API schema is available at `/docs` while the app is running.

| Route | Purpose |
|---|---|
| `GET /health` | Liveness |
| `GET /health/ready` | Dependency/configuration readiness |
| `POST /webhooks/twilio/whatsapp` | Twilio inbound WhatsApp webhook |
| `POST /api/webhook` | TMS event webhook |
| `GET /api/ops` | Operations list and metrics |
| `GET /api/ops/{cid}` | Conversation detail for an authenticated operator |
| `POST /api/ops/{cid}/{action}` | Operator actions, including handoff controls |
| `POST /api/ops-new` | Create a sandbox test shipment through the operations flow |
| `POST /api/eval/conversations` | Start a local evaluation conversation; requires evaluation hooks |
| `POST /api/eval/conversations/{cid}/messages` | Send a simulated customer reply; requires evaluation hooks |

Use the operations console for routine demo interaction. Evaluation routes are intentionally gated and should not be exposed publicly.

## 12. Known limitations and production-readiness gaps

- The contact-within-30-minutes goal is a pilot target; the current prototype does not guarantee it under all event volumes or provider outages.
- The 30-requests-per-minute TMS limit constrains rapid processing of large NDR backlogs.
- All five TMS write paths need controlled sandbox verification, including rejected writes, retries, duplicate requests and read-back.
- Complete Twilio inbound/outbound round-trip, signature-failure and STOP behaviour need controlled sandbox verification.
- SQLite and in-process locks assume a single instance. Ephemeral hosting filesystems are not suitable for durable conversation or opt-out storage.
- Per-brand configuration, voice outreach and a cost-per-rescue report are not implemented.
- Pilot targets such as RTO reduction, re-attempt success, contact time, resolution time and cost per rescue have not been established by the supplied conversation-pack evaluation.

Do not enable real-customer messaging or background polling as part of a demo. A production rollout would require durable shared storage, operational monitoring, controlled throughput/queueing, provider verification, per-brand configuration, security review and measured pilot outcomes.

## 13. Repository layout

```
.
├── app/
│   ├── agent.py          # Conversation logic, language handling and templates
│   ├── guardrails.py     # Input/output safety and PII handling
│   ├── intent.py         # Intent and language decisions
│   ├── main.py           # FastAPI routes, persistence and orchestration
│   ├── tms.py            # TMS client, throttling and retries
│   ├── translit.py       # Transliteration helpers
│   └── whatsapp.py      # Twilio WhatsApp helpers and signature validation
├── docs/
│   └── evaluation/       # Pilot-pack evaluation record
├── static/
│   ├── chat.html         # Customer chat interface
│   └── console.html      # Operations console
├── tests/                # Automated tests
├── eval.py               # JSONL pilot-pack evaluator
├── check_ai.py           # Optional model connectivity check
├── check_whatsapp.py     # WhatsApp configuration/delivery check
├── ARCHITECTURE.md       # Architecture notes
└── README.md
```
