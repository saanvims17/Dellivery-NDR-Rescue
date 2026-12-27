# Architecture
```mermaid
flowchart LR
 TMS -->|poll / webhook| API --> Agent --> Chat
 Agent -->|idempotent writes| TMS
 API --> SQLite --> Console
```
**Data:** `conv(id, awb, JSON: status, language, pending action, chat, timeline)`, `optout(phone hash)`.

**Trade-offs**
- Rules first; an optional LLM only classifies redacted intent. Replies are fixed templates, so no invented promises.
- SQLite and in-process locks: run one instance, on a persistent disk.
- Writes happen only after confirmation; the idempotency key is a hash of AWB, action and body.
- Rate limiter is per process and resets on restart.
