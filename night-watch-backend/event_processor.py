"""Sequencing, buffering, idempotency and event dispatch.

Flow of POST /decide (after validation):
  submit() -> duplicate / mismatch / stale checks -> put event in session.pending
           -> pump() processes every consecutive event from session.expected
           -> caller awaits the Future of its own event (held back if out of order).
A gap timer gives up a missing seq after gap_timeout_ms and moves on.
Everything that mutates a session happens under session.lock.
"""
import asyncio
import logging

import banking
import integration
from models import ApiError, MONEY_TYPES, epoch
from state import Pending, Record, Session, fingerprint, registry

log = logging.getLogger("nightwatch.processor")

COMPILE_TIMEOUT = 6.0     # seconds; the whole request must finish inside 8 s
WAIT_TIMEOUT = 7.5        # seconds a held-back request may wait for its turn


# ------------------------------------------------------------------ submit
def _check_accounts(session: Session, ev: dict):
    if ev["type"] in MONEY_TYPES and ev["account_id"] not in session.balances:
        raise ApiError(400, "UNKNOWN_ACCOUNT")
    if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
            and ev["counterparty"]["account_id"] not in session.balances:
        raise ApiError(400, "UNKNOWN_ACCOUNT")


async def submit(ev: dict):
    """Returns (status, body). Raises ApiError for 400/409 conditions."""
    sid, seq, typ = ev["session_id"], ev["seq"], ev["type"]
    session = registry.get(sid)
    if session is None:
        if typ != "SESSION_START":
            raise ApiError(400, "UNKNOWN_SESSION")
        if seq != 1:
            raise ApiError(400, "INVALID_FIELD")
        session = registry.create(sid, ev["config"])
    fp = fingerprint(ev)

    rec = session.processed.get(seq)
    if rec is not None:                                  # duplicate / mismatch
        if rec.fingerprint != fp:
            raise ApiError(409, "PAYLOAD_MISMATCH")
        return rec.status, rec.body

    pend = session.pending.get(seq)
    if pend is not None:                                 # duplicate of a buffered event
        if pend.fingerprint != fp:
            raise ApiError(409, "PAYLOAD_MISMATCH")
        fut = pend.future
    else:
        if seq < session.expected:                       # slot was given up
            raise ApiError(409, "STALE_SEQ")
        _check_accounts(session, ev)
        fut = asyncio.get_running_loop().create_future()
        session.pending[seq] = Pending(ev, fp, fut)

    await pump(session)
    try:
        return await asyncio.wait_for(asyncio.shield(fut), WAIT_TIMEOUT)
    except asyncio.TimeoutError:
        return 503, {"error": "TIMEOUT"}


# -------------------------------------------------------------- the pump
async def pump(session: Session):
    async with session.lock:
        await _drain(session)
        _arm_timer(session)


async def _drain(session: Session):
    while session.expected in session.pending:
        seq = session.expected
        p = session.pending[seq]          # stays in pending until done (duplicates join its future)
        try:
            status, body = await process_event(session, p.event)
        except Exception:
            log.exception("processing failed: %s seq %s", session.session_id, seq)
            status, body = 500, {"error": "INTERNAL_ERROR"}
        else:
            h = dict(p.event)
            h["_epoch"] = epoch(p.event["ts"])
            session.history.append(h)     # appended AFTER processing: "earlier events" only
            session.events[seq] = p.event
        session.processed[seq] = Record(p.fingerprint, status, body)
        session.expected = seq + 1
        del session.pending[seq]
        if not p.future.done():
            p.future.set_result((status, body))


def _arm_timer(session: Session):
    gap = bool(session.pending) and session.expected not in session.pending
    if gap:
        if session.timer_for != session.expected:
            if session.timer and session.timer is not asyncio.current_task():
                session.timer.cancel()
            session.timer_for = session.expected
            session.timer = asyncio.create_task(_gap_timer(session, session.expected))
    elif session.timer:
        if session.timer is not asyncio.current_task():
            session.timer.cancel()
        session.timer = None
        session.timer_for = None


async def _gap_timer(session: Session, snapshot: int):
    await asyncio.sleep(session.gap_timeout)
    async with session.lock:
        session.timer = None
        session.timer_for = None
        if session.expected == snapshot and session.pending and snapshot not in session.pending:
            nxt = min(session.pending)
            session.given_up.update(range(session.expected, nxt))   # give up the whole missing run
            session.expected = nxt
        await _drain(session)
        _arm_timer(session)


# --------------------------------------------------------------- dispatch
async def _compile(ruleset: dict) -> dict:
    out = await asyncio.wait_for(asyncio.to_thread(integration.compile_rules, ruleset), COMPILE_TIMEOUT)
    return out


def _default_of(ruleset: dict):
    d = ruleset.get("default") if isinstance(ruleset, dict) else None
    if isinstance(d, dict) and isinstance(d.get("decision"), str):
        return {"decision": d["decision"], "reason": d.get("reason", "NONE")}
    return {"decision": "APPROVE", "reason": "NONE"}


COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})


async def process_event(session: Session, ev: dict):
    t = ev["type"]
    if t in MONEY_TYPES:
        return 200, banking.process_money(session, ev)
    if t == "ANALYST_VERDICT":
        return 200, banking.process_verdict(session, ev)
    if t == "SESSION_START":
        if ev["seq"] != 1:
            return 200, banking.ack()
        rules = ev["config"]["rules"]
        session.fallback_default = _default_of(rules)
        try:
            session.compiled = await _compile(rules)
            session.rules_version = rules.get("version")
        except Exception:
            log.exception("SESSION_START compile failed (%s)", session.session_id)
            session.compiled = None
            return COMPILATION_FAILED
        return 200, banking.ack()
    if t == "RULES_UPDATE":
        try:
            session.compiled = await _compile(ev["rules"])   # old ruleset kept on failure
            session.rules_version = ev["rules"].get("version")
        except Exception:
            log.exception("RULES_UPDATE compile failed (%s)", session.session_id)
            return COMPILATION_FAILED
        return 200, banking.ack()
    if t == "SESSION_END":
        session.ended = True
        return 200, banking.ack()
    # LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD: ACK only,
    # but they are stored in history so features can see them.
    return 200, banking.ack()
