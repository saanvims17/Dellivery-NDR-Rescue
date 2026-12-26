# Dellivery NDR rescue
## Setup
    pip install -r requirements.txt pytest
    cp .env.example .env   # fill in, then: set -a; . ./.env; set +a
    uvicorn app.main:app
Console at `/` (login: OPS_PASSWORD). Tests: `python -m pytest`. Eval: `python eval.py sample_conversations.jsonl`.

## Feature status
Built: TMS client, rule-based agent, eval hooks, reminder, handoff, takeover, metrics, polling, webhook.
Not built: per-brand config, voice, cost report.

## AI usage log
- Claude (Anthropic): wrote the initial code, tests and docs from the pilot pack. Add your own changes here.

## Demo mode
Set `TMS_KEY=demo` to use a simulated TMS. Nothing is sent to the real sandbox, and the live TMS flow is not yet verified.
