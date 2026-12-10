import integration
from helpers import *


def test_mock_in_use_and_facts_in_response():
    assert integration.USING_MOCK
    rs = ruleset([rule("R-X", {"all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True}]}, "HOLD")])

    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid, rules=rs))
            await post(c, base(sid, 2, "SIM_SWAP", customer=customer()))
            s, b = await post(c, transfer(sid, 3, amount=1000))   # 1 minute after the swap
            assert b["decision"] == "HOLD" and b["matched_rules"] == ["R-X"]
            assert b["facts"] == {"counterparty.is_new": True, "f.mins_since_sim_swap": 1}
            assert "event.amount" not in b["facts"]
    run(go())


def test_feature_sees_history_from_before_rules_update():
    rs2 = ruleset([rule("R-L", {"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, "HOLD")], "R-2")

    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid))
            await post(c, login(sid, 2)); await post(c, login(sid, 3))
            await post(c, rules_update(sid, 4, rs2))
            b = (await post(c, transfer(sid, 5, amount=1000)))[1]
            assert b["decision"] == "HOLD" and b["facts"]["f.failed_logins_45m"] == 2
    run(go())


def test_adapter_normalizes_other_result_shapes():
    out = integration.normalize_result(
        {"decision": "decline", "reason": "ACCOUNT_TAKEOVER", "matched": ["R1"],
         "actions": [{"type": "FREEZE", "account_id": "A-1"}]},
        {"event.amount": 5, "f.x": 1})
    assert out["decision"] == "DECLINE" and out["freeze"] is True
    assert out["reason_codes"] == ["ACCOUNT_TAKEOVER"] and out["matched_rules"] == ["R1"]
    assert out["facts"] == {"f.x": 1}        # event.* never echoed


def test_engine_exception_falls_back_to_default_not_500():
    def boom(*a, **k):
        raise RuntimeError("engine bug")
    integration._impl["evaluate"] = boom

    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid))
            s, b = await post(c, transfer(sid, 2, amount=1000))
            assert s == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 99000
    run(go())
