# Night Watch — Real-Time Banking Fraud Rule Engine

**RUET CSE Fest 2K27 — AI Hackathon (Mission 01: Night Watch)**

A stateful, real-time HTTP fraud detection and banking ledger service built with FastAPI. It processes concurrent, out-of-order streams of banking events across isolated sessions, dynamically compiles natural-English fraud rules into executable ASTs, computes historical velocity/behavioral features, and enforces strict ledger and hold mechanics.

---

## Architecture & File Structure

```text
.
├── main.py             # FastAPI app exposing GET /health and POST /decide
├── models.py           # Strict request schema validation & 400 error mapping
├── state.py            # Per-session isolated state registry & payload fingerprinting
├── event_processor.py  # Sequence ordering, 1500ms gap timeout, idempotency & concurrency locks
├── banking.py          # 7-step decision pipeline, ledger, holds, capacity, freezes & analyst verdicts
├── rule_engine.py      # Natural-English rule compiler & deterministic AST evaluator
├── features.py         # Built-in facts & windowed historical feature calculations
├── integration.py      # Bridge between backend pipeline and rule/feature engine (with mock fallback)
├── mock_engine.py      # Pre-compiled mock rule engine for isolated unit tests
├── conftest.py         # Pytest configuration & session cleanup fixtures
├── requirements.txt    # Python dependencies
├── Procfile            # Process command (single-worker Uvicorn)
└── render.yaml         # Render.com deployment blueprint
