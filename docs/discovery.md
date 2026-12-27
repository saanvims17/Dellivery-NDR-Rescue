# Discovery
**Users:** COD customers, the 40-person NDR desk, the ops head, brands.
**Today:** the desk calls from a spreadsheet, reaches about 35%, often after return is marked.
**Metrics:** RTO 31% to below 24%; re-attempt success above 70%; contact within 30 min; median resolve under 2 h; cost per rescue under ₹10.
**In scope:** chat in 5 languages, new slot, address fix, prepaid switch, RTO, opt-out, takeover.
**Out:** voice, refunds, discounts, a production WhatsApp sender (Twilio sandbox only).
**Risks:** misread intent (confirm first); duplicate writes (idempotency key); TMS outage (handoff to desk); PII (redacted before any LLM call); 30 req/min limits reach (2,000 events cannot all be checked quickly).
**Week 1:** contact rate, confirmation rate, fallback replies, handoffs, wrong reschedules, re-attempt success.
