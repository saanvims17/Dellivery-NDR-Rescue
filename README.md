# Dellivery NDR rescue

## Run with real WhatsApp (Twilio sandbox)
1. `pip install -r requirements.txt pytest`
2. `cp .env.example .env`
3. TMS key: `python -c "import httpx;print(httpx.post('https://em6eedf3kv.ap-south-1.awsapprunner.com/v1/sandbox/tenants',json={'name':'ndr'},timeout=30).json())"` and put it in `TMS_KEY` (`demo` = simulated TMS).
4. Twilio Console: open the WhatsApp Sandbox, send `join <code>` from your phone to the sandbox number. Copy Account SID and Auth Token into `.env`, set `DEMO_CUSTOMER_PHONE=+91...`, `OPS_PASSWORD`.
5. `ngrok http 8000`; put the https URL in `TWILIO_PUBLIC_BASE_URL`.
6. Sandbox settings, "When a message comes in": `<that URL>/webhooks/twilio/whatsapp` (POST).
Check delivery first: `python check_whatsapp.py`.
7. `uvicorn app.main:app --env-file .env`, open http://localhost:8000, sign in, press **New test shipment**.

The sandbox only reaches joined numbers, free-form messages need a message from you in the last 24 h, and the join expires after 3 days (send `join <code>` again).
Sending STOP also opts your number out locally: delete `ndr.db*` to test again. Twilio's sandbox may treat STOP as leaving the sandbox; rejoin afterwards.

## Health checks and integration diagnosis

After starting Uvicorn and the ngrok tunnel, verify the local app and the public tunnel:

```bash
curl -i http://127.0.0.1:8000/health
curl -i https://YOUR_NGROK_HOST/health
curl -i https://YOUR_NGROK_HOST/health/ready
```

`/health` is a liveness check. `/health/ready` reports database health and whether TMS/Twilio configuration is present; it never returns credential values. A configured integration does not prove that the external provider accepts requests. For Twilio, configure the Sandbox inbound URL as `https://YOUR_NGROK_HOST/webhooks/twilio/whatsapp` with POST, and make `TWILIO_PUBLIC_BASE_URL` exactly `https://YOUR_NGROK_HOST` (no path or trailing slash). Keep the tunnel and Uvicorn process running while testing.

The default optional OpenAI model is `gpt-4.1-mini`; set `OPENAI_MODEL` explicitly to override it. The deterministic rules and reviewed templates remain the fallback when no OpenAI key is configured or the model call fails.

## TMS webhook (optional)
Register `<public URL>/api/webhook?token=<WEBHOOK_SECRET>` with `POST /v1/webhooks`.

## Customer language behaviour

The initial outbound greeting offers English, Hinglish, Hindi, Kannada or Tamil. Customers may choose 1–5 or simply reply naturally in their language: the first meaningful message is processed immediately, so dates, addresses and confirmations are never discarded while waiting for a menu choice. The agent detects the supported script/language, preserves it across neutral replies, and allows language switching. Action confirmation accepts exact affirmative/negative aliases only; generic acknowledgements such as “please” are not authorization.

Current deterministic template coverage: English, Hinglish, Hindi, Tamil and Kannada. Other languages require adding reviewed translations before the agent claims to support them.

## Tests
`python -m pytest -q`. The Python 3.12 GitHub Actions workflow runs the same suite on pushes and pull requests. When the pilot-pack conversation JSONL is available locally, run `python eval.py PATH_TO_CONVERSATIONS.jsonl`; the harness reports outcome accuracy by gold action.

## WhatsApp configuration
Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM`, `TWILIO_PUBLIC_BASE_URL`, and a stable `PHONE_HASH_SECRET`. For demo TMS events without a valid customer number, set `DEMO_CUSTOMER_PHONE` to the WhatsApp number joined to your Twilio Sandbox. Recipient numbers are encrypted at rest; the same `PHONE_HASH_SECRET` is used for sender matching and recipient encryption, so do not rotate it while conversations are active. Configure the Twilio Sandbox inbound webhook as `https://YOUR_PUBLIC_HOST/webhooks/twilio/whatsapp` (POST). Human takeover replies and reminders are sent through a single Twilio delivery path; the reminder state is persisted before sending so the application does not schedule a second reminder. Customer chat history masks detected phone numbers, emails, pincodes and address-like messages before persistence.

## Feature status
Built: TMS client, LLM agent with guardrails (`python check_ai.py`) and rule fallback, WhatsApp, eval hooks, reminder, opt-out, takeover, metrics, polling, webhook.
Not built: per-brand config, voice, cost report.

## AI usage log
- Claude (Anthropic): wrote the initial code, tests and docs from the pilot pack. Add your own changes here.
- Claude (Anthropic): fixed WhatsApp delivery, routing, agent and TMS issues.
