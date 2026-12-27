# Pilot Evaluation Record — 27 December 2026

## Result

The pilot conversation pack v1.1 evaluation completed locally with **300/300 scenarios passing (100%)**.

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

## Test suite

Local command:

```bash
python -m pytest -q
```

Observed result: **103 passed, 4 warnings in 0.25s**.

The warnings were FastAPI `on_event` lifecycle deprecations in `app/main.py` and the installed FastAPI package. They did not fail the test suite.

## Evaluation command

```bash
python eval.py "/Users/matadasaanvi/Desktop/files/1797841775583-dellivery_pack_v1.1/sample_conversations.jsonl"
```

Observed output:

```text
address_update: 55/55
reattempt: 97/97
no_reply: 21/21
rto: 26/26
opt_out: 15/15
close_politely: 20/20
prepaid: 31/31
redirect: 18/18
no_promise: 17/17
total 300 / 300
```

## Scope and limitations

- This is a local evaluation result reported from the developer's machine.
- The evaluation uses the supplied pilot pack v1.1 `sample_conversations.jsonl`.
- The evaluator's fake TMS does not establish that live TMS sandbox writes work.
- This result does not establish production readiness, real WhatsApp delivery reliability, persistence across service restarts, or safe real-customer operation.
- Live customer messaging must remain disabled during sandbox validation.

## Reproduction

Use the pilot pack v1.1 file and the commands above. Record the exact Git commit checked out and the dataset checksum alongside any future rerun so results can be tied to an immutable code/data pair.

## Next validation gate

Validate TMS sandbox behavior with controlled test records for address update, reattempt, prepaid, RTO, and opt-out. Verify successful write-back, error handling, retry behavior, and idempotency. Keep real-customer messaging and automatic polling disabled.
