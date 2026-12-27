# Pilot Evaluation Record — 27 December 2026

## Evaluation result

The developer-reported local pilot conversation pack v1.1 evaluation completed with **300/300 scenarios passing (100%)**.

| Category | Passed | Total |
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

## Unit and regression tests

Developer-reported local command:

```bash
python -m pytest -q
```

Observed result on the PR #9 head commit `a4d2c2e0d891fdc5f530dfb0e79e6de0f0f69828`: **109 passed, 4 warnings**.

The warnings are FastAPI lifecycle deprecations; they did not fail the test suite. The health/readiness changes in the submission-readiness PR are additional code and must be rerun locally or in CI before attaching the same test count to that newer commit.

## Evaluation command

```bash
python eval.py "/path/to/pilot-pack-v1.1/sample_conversations.jsonl"
```

The evaluation result above was reported from the developer's local environment. Tie future reruns to the exact code commit and dataset checksum.

## Scope and limitations

- The evaluator uses the supplied pilot pack v1.1 conversation dataset and a fake TMS.
- The 300/300 result measures conversation outcome handling; it does **not** prove live TMS write-back.
- It does not establish end-to-end Twilio delivery, restart-safe persistence, production readiness, or safe real-customer operation.
- The 109-test result is tied to PR #9's head commit, not the additional changes in the submission-readiness PR.
- Live customer messaging and automatic polling must remain disabled during sandbox validation.

## Remaining validation gate

Use controlled sandbox-owned records to verify all five writes: address update, reattempt, prepaid, RTO, and opt-out. Check successful write-back, rejected writes, transient failures, retries, and duplicate/idempotent requests. Verify Twilio inbound delivery and STOP handling using the configured public HTTPS webhook. Record the exact code commit and dataset checksum for each rerun.
