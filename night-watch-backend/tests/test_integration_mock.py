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


def test_real_engine_operator_edge_cases():
    from rule_engine import compile_rules, evaluate_rules
    rules = [
        {"id": "R-NOT", "priority": 10, "enabled": True,
         "text": "If it is not the case that the amount is at least 100 Taka, approve it with no fraud reason, and keep checking the rest."},
        {"id": "R-LIST", "priority": 20, "enabled": True,
         "text": 'If the rail is one of "NPSB", "RTGS", decline it as mule activity, and keep checking the rest.'},
        {"id": "R-CONTAIN", "priority": 30, "enabled": True,
         "text": 'If the memo contains any of these, ignoring case: "cash", "urgent", hold it as social engineering scam, and keep checking the rest.'},
        {"id": "R-AGE", "priority": 40, "enabled": True,
         "text": "If the customer is aged 60 or more, hold it as dormant reactivation, and keep checking the rest."},
        {"id": "R-BAL", "priority": 50, "enabled": True,
         "text": "If the account balance is no more than 5000 Taka, decline it as mule activity, and do not check any further rules."},
    ]
    compiled = compile_rules({"version": "EDGE", "default": {"decision": "APPROVE", "reason": "NONE"},
                              "rules": rules})
    event = {"amount": 50, "rail": "RTGS", "memo": "URGENT payment",
             "customer": {"age_band": "60+"}, "account_id": "A-1"}
    result = evaluate_rules(event, {"account.balance": 4000}, compiled)
    assert result["decision"] == "DECLINE"
    assert set(result["reason_codes"]) == {"MULE_ACTIVITY", "DORMANT_REACTIVATION",
                                           "SOCIAL_ENGINEERING_SCAM"}
    assert result["matched_rules"] == ["R-NOT", "R-LIST", "R-CONTAIN", "R-AGE", "R-BAL"]


def test_real_engine_decline_has_priority_over_hold_and_approve():
    from rule_engine import evaluate_rules
    compiled = {
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "H", "priority": 10,
             "when": {"fact": "event.amount", "op": "gte", "value": 1000},
             "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
             "stop": False},
            {"id": "D", "priority": 20,
             "when": {"fact": "event.amount", "op": "gte", "value": 2000},
             "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True},
             "stop": False},
        ],
    }
    result = evaluate_rules({"amount": 2500}, {}, compiled)
    assert result["decision"] == "DECLINE"
    assert result["reason_codes"] == ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"]
    assert result["matched_rules"] == ["H", "D"]
    assert result["freeze"] is True
