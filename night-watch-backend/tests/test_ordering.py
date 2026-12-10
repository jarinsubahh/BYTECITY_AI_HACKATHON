import asyncio
import time

from helpers import *
import event_processor


def test_out_of_order_held_back_then_released():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            t4 = asyncio.create_task(post(c, login(sid, 3)))      # arrives first, must wait for seq 2
            await asyncio.sleep(0.05)
            assert not t4.done()
            s2 = await post(c, transfer(sid, 2, amount=1000))
            assert s2[1]["balance_after"] == 99000
            s3 = await asyncio.wait_for(t4, 2)
            assert s3 == (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})
    run(go())


def test_gap_timeout_gives_up_slot_then_stale():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, gap_ms=250))
            t0 = time.monotonic()
            s, b = await post(c, login(sid, 3))                  # seq 2 never comes
            dt = time.monotonic() - t0
            assert s == 200 and 0.2 <= dt < 2.0, dt
            assert await post(c, transfer(sid, 2)) == (409, {"error": "STALE_SEQ"})   # late copy
            assert (await post(c, login(sid, 4)))[0] == 200      # night continues
    run(go())


def test_duplicate_returns_cached_response():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            t = transfer(sid, 2, amount=30000)
            first = await post(c, t)
            again = await post(c, t)
            assert first == again and first[1]["balance_after"] == 70000
            dup2 = dict(t); dup2["received_at"] = ts(50)          # different network delay only
            assert await post(c, dup2) == first
    run(go())


def test_payload_mismatch():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            await post(c, transfer(sid, 2, amount=1000))
            assert await post(c, transfer(sid, 2, amount=2000)) == (409, {"error": "PAYLOAD_MISMATCH"})
            assert await post(c, start(sid, gap_ms=999)) == (409, {"error": "PAYLOAD_MISMATCH"})
    run(go())


def test_duplicate_of_buffered_event_gets_same_answer():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid))
            ev3 = transfer(sid, 3, amount=100)
            a = asyncio.create_task(post(c, ev3))
            b = asyncio.create_task(post(c, ev3))
            await asyncio.sleep(0.05)
            await post(c, login(sid, 2))
            ra, rb = await asyncio.gather(a, b)
            assert ra == rb and ra[0] == 200
            assert ra[1]["balance_after"] == 99900                # applied exactly once
    run(go())


def test_concurrent_burst_same_account_never_overdraws():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}]))
            # 30 requests (seq 2..31) delivered at once in reverse order, each 1000 Taka
            evs = [transfer(sid, s, amount=1000) for s in range(2, 32)][::-1]
            res = await asyncio.gather(*[post(c, e) for e in evs])
            assert all(s == 200 for s, _ in res)
            by_seq = {e["seq"]: r[1] for e, r in zip(evs, res)}
            approved = sorted(s for s, b in by_seq.items() if b["decision"] == "APPROVE")
            assert approved == list(range(2, 12))                 # exactly the first 10 in seq order
            assert by_seq[11]["balance_after"] == 0
            assert by_seq[12]["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            from state import registry
            assert registry.get(sid).balances["A-1"] == 0
    run(go())


def test_many_sessions_concurrently():
    async def go():
        async with client() as c:
            sids = [new_sid() for _ in range(10)]
            await asyncio.gather(*[post(c, start(s)) for s in sids])
            res = await asyncio.gather(*[post(c, transfer(s, 2, amount=1000 * (i + 1))) for i, s in enumerate(sids)])
            assert [b["balance_after"] for _, b in res] == [100000 - 1000 * (i + 1) for i in range(10)]
    run(go())


def test_request_timeout_behaviour_compile_too_slow():
    """compile_rules slower than the budget -> 422, never a hang past the 8 s limit."""
    import time as _t
    import integration
    old = event_processor.COMPILE_TIMEOUT
    event_processor.COMPILE_TIMEOUT = 0.3
    integration._impl["compile"] = lambda rs: (_t.sleep(1.0), {"default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []})[1]
    try:
        async def go():
            async with client() as c:
                t0 = time.monotonic()
                r = await post(c, start(new_sid()))
                assert r == (422, {"error": "COMPILATION_FAILED"})
                assert time.monotonic() - t0 < 1.0
        run(go())
    finally:
        event_processor.COMPILE_TIMEOUT = old


def test_held_back_request_answers_within_8_seconds():
    async def go():
        async with client() as c:
            sid = new_sid()
            await post(c, start(sid, gap_ms=1500))
            t0 = time.monotonic()
            r = await post(c, login(sid, 4))      # seqs 2,3 missing: whole run given up in ONE gap
            assert r[0] == 200 and time.monotonic() - t0 < 4
    run(go())
