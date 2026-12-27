# Architecture
```mermaid
flowchart LR
 TMS -->|poll / webhook| API --> Agent --> Chat
 Agent -->|idempotent writes| TMS
 API --> SQLite --> Console
```
**Data:** `conv(id, awb, JSON: status, language, pending action, chat, timeline)`, `optout(phone hash)`.

**Trade-offs**
- The LLM reads free text and chooses the next step; code validates it, requires a YES, and is the only writer to the TMS. Input guardrails: length and call caps, prompt-injection block, PII masking, addresses never sent. Output guardrails: strict schema, date window, reply filter. Local rules take over if the LLM is unavailable.
- SQLite and in-process locks: run one instance, on a persistent disk.
- Writes happen only after confirmation; the idempotency key is a hash of AWB, action and body.
- Rate limiter is per process and resets on restart.
