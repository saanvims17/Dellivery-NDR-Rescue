# Dellivery NDR rescue
## Setup
    pip install -r requirements.txt pytest
    cp .env.example .env   # fill in, then: set -a; . ./.env; set +a
    uvicorn app.main:app
Console at `/` (login: OPS_PASSWORD). Tests: `python -m pytest`. Eval: `python eval.py sample_conversations.jsonl`.

## WhatsApp configuration
Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM`, `TWILIO_PUBLIC_BASE_URL`, and a stable `PHONE_HASH_SECRET`. For demo TMS events without a valid customer number, set `DEMO_CUSTOMER_PHONE` to the WhatsApp number joined to your Twilio Sandbox. Recipient numbers are encrypted at rest; the same `PHONE_HASH_SECRET` is used for sender matching and recipient encryption, so do not rotate it while conversations are active. Configure the Twilio Sandbox inbound webhook as `https://YOUR_PUBLIC_HOST/webhooks/twilio/whatsapp` (POST). Human takeover replies and reminders are sent through Twilio; automated inbound replies are returned as TwiML.

## Feature status
Built: TMS client, rule-based agent, eval hooks, reminder, handoff, takeover, metrics, polling, webhook.
Not built: per-brand config, voice, cost report.

## AI usage log
- Claude (Anthropic): wrote the initial code, tests and docs from the pilot pack. Add your own changes here.

## Demo mode
Set `TMS_KEY=demo` to use a simulated TMS. Nothing is sent to the real sandbox, and the live TMS flow is not yet verified.
