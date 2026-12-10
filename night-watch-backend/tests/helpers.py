import asyncio
import itertools
from datetime import datetime, timedelta, timezone

import httpx

from main import app

BASE = datetime(2026, 12, 10, 22, 30, 0, tzinfo=timezone(timedelta(hours=6)))
_ids = itertools.count(1)


def ts(minutes=0, seconds=0):
    return (BASE + timedelta(minutes=minutes, seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def new_sid():
    return f"S-T{next(_ids)}"


def customer(cid="C-1"):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
            "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1}


def ruleset(rules=None, version="R-1", default=("APPROVE", "NONE")):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]},
            "rules": rules or []}


def rule(rid, when, decision, reason="ACCOUNT_TAKEOVER", freeze=False, stop=False, priority=10):
    then = {"decision": decision, "reason": reason}
    if freeze:
        then["freeze"] = True
    return {"id": rid, "priority": priority, "enabled": True, "text": "mock", "when": when,
            "then": then, "stop": stop}


def amount_rule(rid, threshold, decision, **kw):
    return rule(rid, {"fact": "event.amount", "op": "gte", "value": threshold}, decision, **kw)


def start(sid, accounts=None, rules=None, hold_capacity=5, gap_ms=300):
    accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                            {"account_id": "A-2", "customer_id": "C-2", "balance": 50000}]
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
            "config": {"night_start": ts(0), "night_end": ts(330), "hold_capacity_per_hour": hold_capacity,
                       "gap_timeout_ms": gap_ms, "accounts": accounts, "rules": rules or ruleset()}}


def base(sid, seq, typ, **fields):
    d = {"session_id": sid, "seq": seq, "type": typ, "ts": ts(seq), "received_at": ts(seq, 2)}
    d.update(fields)
    return d


def transfer(sid, seq, acct="A-1", amount=1000, cp="X-9", rail="NPSB", first_seen=None, cid="C-1", **kw):
    return base(sid, seq, "TRANSFER", customer=customer(cid), account_id=acct, amount=amount, rail=rail,
                device_id="D-1", geo="Dhaka",
                counterparty={"account_id": cp, "bank": "Eastern Bank", "name": "Payee",
                              "first_seen": first_seen}, **kw)


def salary(sid, seq, acct="A-1", amount=5000, cid="C-1"):
    return base(sid, seq, "SALARY_CREDIT", customer=customer(cid), account_id=acct, amount=amount, source="ACME")


def login(sid, seq, success=False):
    return base(sid, seq, "LOGIN", customer=customer(), device_id="D-1", geo="Dhaka", success=success)


def verdict(sid, seq, ref, v):
    return base(sid, seq, "ANALYST_VERDICT", ref_seq=ref, verdict=v)


def end(sid, seq):
    return base(sid, seq, "SESSION_END")


def rules_update(sid, seq, rs):
    return base(sid, seq, "RULES_UPDATE", rules=rs)


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=30)


async def post(c, body):
    r = await c.post("/decide", json=body)
    return r.status_code, r.json()


def run(coro):
    return asyncio.run(coro)
