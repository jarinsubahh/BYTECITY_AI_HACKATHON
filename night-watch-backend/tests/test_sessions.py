from helpers import *
from state import registry


def test_start_ack_and_isolation():
    async def go():
        async with client() as c:
            a, b = new_sid(), new_sid()
            for sid in (a, b):
                s, body = await post(c, start(sid))
                assert s == 200 and body["decision"] == "ACK"
            assert (await post(c, transfer(a, 2, amount=40000)))[1]["balance_after"] == 60000
            # same account id in the other night is untouched
            assert (await post(c, transfer(b, 2, amount=1000)))[1]["balance_after"] == 99000
            assert registry.get(a).balances["A-1"] == 60000
            assert registry.get(b).balances["A-1"] == 99000
    run(go())


def test_frozen_does_not_leak_between_sessions():
    async def go():
        async with client() as c:
            a, b = new_sid(), new_sid()
            rs = ruleset([amount_rule("R-F", 1000, "DECLINE", freeze=True, stop=True)])
            await post(c, start(a, rules=rs)); await post(c, start(b))
            s, body = await post(c, transfer(a, 2, amount=2000))
            assert body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
            assert (await post(c, transfer(b, 2, amount=2000)))[1]["decision"] == "APPROVE"
    run(go())


def test_compile_failure_on_start_uses_default_and_is_cached():
    async def go():
        async with client() as c:
            sid = new_sid()
            st = start(sid, rules=ruleset(version="FAIL", default=("APPROVE", "NONE")))
            assert await post(c, st) == (422, {"error": "COMPILATION_FAILED"})
            assert await post(c, st) == (422, {"error": "COMPILATION_FAILED"})   # duplicate -> same 422
            s, body = await post(c, transfer(sid, 2, amount=500))               # seq 2 proceeds, default rules
            assert s == 200 and body["decision"] == "APPROVE" and body["matched_rules"] == []
    run(go())


def test_failed_rules_update_keeps_previous_ruleset():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, rules=ruleset([amount_rule("R-H", 5000, "HOLD")])))
            assert await post(c, rules_update(sid, 2, ruleset(version="FAIL"))) == (422, {"error": "COMPILATION_FAILED"})
            s, body = await post(c, transfer(sid, 3, amount=6000))
            assert body["decision"] == "HOLD" and body["matched_rules"] == ["R-H"]
    run(go())


def test_rules_update_replaces_ruleset():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, rules=ruleset([amount_rule("R-H", 5000, "HOLD")])))
            assert (await post(c, transfer(sid, 2, amount=6000)))[1]["decision"] == "HOLD"
            assert (await post(c, rules_update(sid, 3, ruleset([amount_rule("R-D", 5000, "DECLINE")], "R-2"))))[0] == 200
            body = (await post(c, transfer(sid, 4, amount=6000)))[1]
            assert body["decision"] == "DECLINE" and body["matched_rules"] == ["R-D"]
            # duplicate of seq 2 still returns the ORIGINAL HOLD answer
            assert (await post(c, transfer(sid, 2, amount=6000)))[1]["decision"] == "HOLD"
    run(go())
