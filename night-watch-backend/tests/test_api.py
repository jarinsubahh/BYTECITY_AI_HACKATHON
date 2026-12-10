import json

from helpers import *


def test_health():
    async def go():
        async with client() as c:
            r = await c.get("/health")
            assert r.status_code == 200 and r.json() == {"status": "ok"}
    run(go())


def _expect(body, status, code, prep=True):
    async def go():
        async with client() as c:
            sid = body["session_id"]
            if prep:
                assert (await post(c, start(sid)))[0] == 200
            r = await post(c, body)
            assert r == (status, {"error": code}), r
    run(go())


def test_malformed_json_and_non_object():
    async def go():
        async with client() as c:
            r = await c.post("/decide", content=b"{bad json", headers={"content-type": "application/json"})
            assert (r.status_code, r.json()) == (400, {"error": "MALFORMED_JSON"})
            r = await c.post("/decide", content=b"[1,2]", headers={"content-type": "application/json"})
            assert (r.status_code, r.json()) == (400, {"error": "MALFORMED_JSON"})
    run(go())


def test_missing_field_and_null():
    sid = new_sid()
    t = transfer(sid, 2); del t["amount"]
    _expect(t, 400, "MISSING_FIELD")
    sid = new_sid()
    t = transfer(sid, 2); t["geo"] = None
    _expect(t, 400, "MISSING_FIELD")
    sid = new_sid()
    t = transfer(sid, 2); del t["counterparty"]["first_seen"]
    _expect(t, 400, "MISSING_FIELD")


def test_invalid_fields():
    for bad in (0, -5, 1.5, "100", True):
        sid = new_sid()
        _expect(transfer(sid, 2, amount=bad), 400, "INVALID_FIELD")
    sid = new_sid(); _expect(transfer(sid, 2, rail="SWIFT"), 400, "INVALID_FIELD")
    sid = new_sid(); t = transfer(sid, 2); t["ts"] = "2026-12-10 23:00:00"; _expect(t, 400, "INVALID_FIELD")
    sid = new_sid(); t = transfer(sid, 2); t["ts"] = "2026-12-10T23:00:00+00:00"; _expect(t, 400, "INVALID_FIELD")
    sid = new_sid(); _expect(login(sid, 2, success="yes"), 400, "INVALID_FIELD")


def test_analyst_verdict_ref_seq_must_be_positive():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            assert await post(c, verdict(sid, 2, 0, "LEGIT")) == (400, {"error": "INVALID_FIELD"})
            assert await post(c, verdict(sid, 3, -1, "FRAUD")) == (400, {"error": "INVALID_FIELD"})
            assert await post(c, verdict(sid, 4, 1.5, "LEGIT")) == (400, {"error": "INVALID_FIELD"})
    run(go())


def test_unknown_type_session_account():
    sid = new_sid()
    _expect(base(sid, 2, "WIRE"), 400, "UNKNOWN_TYPE")
    sid = new_sid()
    _expect(transfer(sid, 2), 400, "UNKNOWN_SESSION", prep=False)
    sid = new_sid()
    _expect(transfer(sid, 2, acct="A-404"), 400, "UNKNOWN_ACCOUNT")
    sid = new_sid()
    _expect(transfer(sid, 2, rail="INTERNAL", cp="A-404"), 400, "UNKNOWN_ACCOUNT")


def test_invalid_event_does_not_take_its_seq():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            bad = transfer(sid, 2, amount=-1)
            assert (await post(c, bad))[0] == 400
            s, b = await post(c, transfer(sid, 2, amount=1000))   # valid seq 2 still accepted
            assert s == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 99000
    run(go())


def test_non_money_ack_shape():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            assert await post(c, login(sid, 2)) == (200, {"decision": "ACK", "reason_codes": ["NONE"],
                                                         "matched_rules": [], "actions": []})
    run(go())
