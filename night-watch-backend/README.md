# Night Watch – Backend & Banking Infrastructure (Part 1)

FastAPI service exposing `GET /health` and `POST /decide`. It owns: validation, per-session
state, sequencing / idempotency, the banking ledger and the decision pipeline (Problem
Statement §10). The rule compiler / evaluator / features come from the second developer.

## File tree
```
night-watch-backend/
  main.py             FastAPI app: /health, /decide, JSON + validation error mapping
  models.py           Hand-written request validation (exact 400 error codes)
  state.py            Session + Registry (all per-session state), payload fingerprint
  event_processor.py  submit(): dedupe/stale/mismatch, buffer, pump, gap timer, event dispatch
  banking.py          Decision pipeline steps 1-7, holds, capacity, freeze, analyst verdicts
  integration.py      ONLY bridge to rule_engine/features (+ result normalizer, mock fallback)
  mock_engine.py      Mock engine for development (takes PRE-COMPILED rules, no English)
  conftest.py         pytest: forces mock engine, clears sessions
  tests/              test_api, test_sessions, test_ordering, test_banking,
                      test_integration_mock, test_night0 (real engine, auto-skips), helpers.py,
                      data/Night_Watch_Night_0.json
  requirements.txt  Procfile  render.yaml  .gitignore  README.md
```

## Install / run / test
```bash
python3.11 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1  # ONE worker: state is in memory
pytest -q
```

## Deploy (Render, free tier, HTTPS automatic)
1. Push the repo (include the second developer's `rule_engine.py`, `rule_parser.py`, `features.py`).
2. Render → New → Web Service → connect repo. `render.yaml` is picked up, or set manually:
   Build `pip install -r requirements.txt`, Start `uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1`,
   Health check path `/health`. Any secrets (e.g. an AI API key for the compiler) go in Render
   Environment variables, never in code.
3. Test the public URL:
```bash
curl https://YOUR-APP.onrender.com/health
curl -X POST https://YOUR-APP.onrender.com/decide -H 'content-type: application/json' -d '{bad'
# -> 400 {"error":"MALFORMED_JSON"}
```
4. Replay Night 0 against the deployed URL: send `deliveries` in file order; for the `ooo` wave
   fire seq 4 first and seq 3 ~50 ms later *concurrently*. (`tests/test_night0.py` does this locally.)

## Interface expected from the second developer (project root)
```python
# rule_engine.py
compile_rules(ruleset: dict) -> dict            # raise ANY exception => backend answers 422 COMPILATION_FAILED
evaluate_rules(event: dict, facts: dict, compiled_rules: dict) -> dict
# features.py
calculate_facts(event: dict, session_state: dict) -> dict
```
`compile_rules` is run in a worker thread with a 6 s limit (8 s HTTP limit).
It may be slow/blocking (e.g. an AI API call) without blocking other sessions.

`evaluate_rules` must return:
```python
{ "decision": "APPROVE|HOLD|DECLINE",
  "reason_codes": ["ACCOUNT_TAKEOVER"],      # order matters; ["NONE"] if nothing
  "matched_rules": ["R-ATO-03"],             # in evaluation order
  "freeze": False,                           # True iff ANY matched DECLINE rule has freeze:true
  "facts": {"f.mins_since_sim_swap": 15},    # ONLY facts read by ENABLED rules; None if missing; no event.*
  "explanation": "..." }                     # optional (backend generates one if absent)
```
`integration.normalize_result` also accepts `reason`, `matched`, `freeze_instructions`, or
`actions:[{"type":"FREEZE"}]`. If `facts` is absent it echoes all non-`event.*` facts from calculate_facts.
The backend itself applies hold capacity, final freeze (step 6), balances and storage.

`session_state` passed to `calculate_facts` (live references, do not mutate):
| key | meaning |
|---|---|
| `history` | list of every processed event in seq order **excluding the current one**, raw event dicts + `"_epoch"` (int, UTC seconds of `ts`) |
| `balances` | `{account_id: available_balance}` – use for `account.balance` (value *before* this event) |
| `confirmed_fraud_payees` | set of payee account ids (for `counterparty.confirmed_fraud`) |
| `frozen_accounts`, `holds`, `hold_counts`, `config`, `session_id` | also available |

`mins_since_beneficiary_add`, sim-swap, logins etc. must be derived from `history` (BENEFICIARY_ADD events etc.
are stored there). If `compile_rules` fails on SESSION_START, the backend never calls the evaluator and
uses the ruleset's raw `default` (spec §1.8).
To switch to the real engine, just drop the files in the root: `integration.py` imports them
automatically (falls back to the mock on ImportError; `NIGHT_WATCH_FORCE_MOCK=1` forces the mock).

## Implemented behaviour (source references)
- Sequencing (§6, 8.4, 12): expected-seq counter, out-of-order buffering, request held until its turn,
  gap timer = `config.gap_timeout_ms` (default 1500) gives up the **whole missing run** then continues,
  late event for a given-up slot → `409 STALE_SEQ`, duplicate → cached status+body, different payload → `409 PAYLOAD_MISMATCH`.
  Invalid (400) events are not stored and don't consume their seq; 422 does consume it and is cached.
- Pipeline §10.2 steps 1-7, hold capacity per Dhaka clock hour (only final HOLDs count, never refunded),
  freeze permanent, incoming money always credited, INTERNAL credit immediate on APPROVE / on LEGIT after HOLD,
  analyst verdict rules §10.4 incl. `confirmed_fraud` on FRAUD of any processed TRANSFER.
- One `asyncio.Lock` per session; each session's state is a separate object.

## Assumptions / uncertain requirements
1. `received_at` is ignored when comparing duplicates (spec says it has no order and is network noise).
2. How several matched non-stop rules combine into the final decision / reason_codes is **not stated** in the
   documents I was given; that is the evaluator's job (mock: last matched rule wins). Please agree with dev 2.
3. SESSION_START with unknown session and seq≠1 → `400 INVALID_FIELD`; SESSION_START at seq≠1 in a live session is ACKed, no effect.
4. A verdict referencing a seq with status≠200 (e.g. 422) has no effect.
5. A request held longer than 7.5 s returns `503 {"error":"TIMEOUT"}` (should not happen with 1500 ms gaps).
6. `UNKNOWN_ACCOUNT` is checked only for new events (a payload-mismatch duplicate gets 409 first).
7. Unexpected exceptions in the engine are logged and the event gets the ruleset default (no 500), so the night continues.
8. Account/customer ownership (`customer.id` vs `config.accounts`) is not validated (spec says it always matches).

## Known limitations / bugs
- State is in memory: a restart or a second worker loses nights. Free-tier sleep can cause this – keep the service warm.
- Sessions are never evicted (fine for hackathon load).
- Real-engine integration (`test_night0.py`) has not been run – the engine does not exist yet; mock tests pass.
- Mock engine does not parse English; do not judge rule correctness from it.
