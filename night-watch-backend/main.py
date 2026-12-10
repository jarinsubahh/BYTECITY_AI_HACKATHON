"""Night Watch backend: GET /health, POST /decide.
Run with ONE worker (state is in memory):  uvicorn main:app --host 0.0.0.0 --port $PORT"""
import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import event_processor
from models import ApiError, validate_event

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health():
    return {"status": "ok"}


def _err(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code})


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except ValueError:
        return _err(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return _err(400, "MALFORMED_JSON")
    try:
        validate_event(ev)
        status, body = await event_processor.submit(ev)
    except ApiError as e:
        return _err(e.status, e.code)
    except Exception:
        logging.getLogger("nightwatch").exception("unhandled error")
        return _err(500, "INTERNAL_ERROR")
    return JSONResponse(status_code=status, content=body)
