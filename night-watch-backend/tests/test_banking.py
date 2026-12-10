from helpers import *
from state import registry


def _hold_rules():
    return ruleset([amount_rule("R-H", 5000, "HOLD")])


def test_debit_credit_and_insufficient_funds():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid))
            assert (await post(c, transfer(sid, 2, amount=30000)))[1]["balance_after"] == 70000
            s, b = await post(c, salary(sid, 3, amount=5000))
            assert b["decision"] == "APPROVE" and b["balance_after"] == 75000 and b["reason_codes"] == ["NONE"]
            s, b = await post(c, transfer(sid, 4, amount=80000))
            assert b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            assert b["matched_rules"] == [] and b["actions"] == [] and b["balance_after"] == 75000
            assert isinstance(b["explanation"], str) and b["explanation"]
    run(go())


def test_hold_reserves_and_verdict_fraud_releases():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid, rules=_hold_rules()))
            s, b = await post(c, transfer(sid, 2, amount=6000))
            assert b["decision"] == "HOLD" and b["balance_after"] == 94000
            assert (await post(c, verdict(sid, 3, 2, "FRAUD")))[1]["decision"] == "ACK"
            assert registry.get(sid).balances["A-1"] == 100000            # released
            await post(c, verdict(sid, 4, 2, "FRAUD"))                    # repeated: nothing more
            await post(c, verdict(sid, 5, 2, "LEGIT"))                    # already resolved
            assert registry.get(sid).balances["A-1"] == 100000
            assert "X-9" in registry.get(sid).confirmed_fraud
    run(go())


def test_verdict_legit_captures_and_credits_internal():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid, rules=_hold_rules()))
            b = (await post(c, transfer(sid, 2, amount=6000, rail="INTERNAL", cp="A-2")))[1]
            assert b["decision"] == "HOLD"
            assert registry.get(sid).balances["A-2"] == 50000             # not credited while held
            await post(c, verdict(sid, 3, 2, "LEGIT"))
            assert registry.get(sid).balances["A-1"] == 94000
            assert registry.get(sid).balances["A-2"] == 56000
    run(go())


def test_approved_internal_credits_immediately():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid))
            await post(c, transfer(sid, 2, amount=1000, rail="INTERNAL", cp="A-2"))
            assert registry.get(sid).balances["A-2"] == 51000
    run(go())


def test_verdict_without_effect_cases():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid, rules=_hold_rules()))
            await post(c, transfer(sid, 2, amount=1000))                  # approved, not a hold
            await post(c, verdict(sid, 3, 2, "FRAUD"))                    # no money effect
            await post(c, verdict(sid, 4, 99, "FRAUD"))                   # never processed / future
            await post(c, verdict(sid, 5, 1, "FRAUD"))                    # not a money event
            assert registry.get(sid).balances["A-1"] == 99000
            # FRAUD on a TRANSFER marks its payee even though it was approved
            assert "X-9" in registry.get(sid).confirmed_fraud
    run(go())


def test_hold_capacity_per_hour():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid, rules=_hold_rules(), hold_capacity=2))
            r = [(await post(c, transfer(sid, s, amount=6000)))[1] for s in (2, 3, 4)]
            assert [x["decision"] for x in r] == ["HOLD", "HOLD", "APPROVE"]
            assert r[2]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and r[2]["matched_rules"] == ["R-H"]
            assert r[2]["balance_after"] == 100000 - 18000
            await post(c, verdict(sid, 5, 2, "FRAUD"))                    # capacity does NOT come back
            assert (await post(c, transfer(sid, 6, amount=6000)))[1]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    run(go())


def test_hold_capacity_resets_in_next_hour():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid, rules=_hold_rules(), hold_capacity=1))
            assert (await post(c, transfer(sid, 2, amount=6000)))[1]["decision"] == "HOLD"
            assert (await post(c, transfer(sid, 3, amount=6000)))[1]["decision"] == "APPROVE"
            late = transfer(sid, 4, amount=6000); late["ts"] = ts(90)       # 23:60 -> next Dhaka hour
            assert (await post(c, late))[1]["decision"] == "HOLD"
    run(go())


def test_freeze_declines_later_out_but_not_incoming():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, rules=ruleset([amount_rule("R-F", 50000, "DECLINE", freeze=True, stop=True)])))
            s, b = await post(c, transfer(sid, 2, amount=60000))
            assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
            assert b["balance_after"] == 100000
            b = (await post(c, transfer(sid, 3, amount=10)))[1]
            assert b["reason_codes"] == ["ACCOUNT_FROZEN"] and b["actions"] == [] and b["matched_rules"] == []
            b = (await post(c, salary(sid, 4, amount=500)))[1]
            assert b["decision"] == "APPROVE" and b["balance_after"] == 100500
    run(go())


def test_decline_without_freeze_flag_does_not_freeze():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, rules=ruleset([amount_rule("R-D", 5000, "DECLINE")])))
            b = (await post(c, transfer(sid, 2, amount=6000)))[1]
            assert b["decision"] == "DECLINE" and b["actions"] == []
            assert (await post(c, transfer(sid, 3, amount=100)))[1]["decision"] == "APPROVE"
    run(go())


def test_session_end_ack_and_duplicate_after_end():
    async def go():
        async with client() as c:
            sid = new_sid(); await post(c, start(sid))
            e = end(sid, 2)
            assert (await post(c, e))[1]["decision"] == "ACK"
            assert (await post(c, e))[1]["decision"] == "ACK"
            assert registry.get(sid).ended
    run(go())
