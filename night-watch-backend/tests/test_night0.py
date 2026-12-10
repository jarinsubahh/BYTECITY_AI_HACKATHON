"""Mandatory integration test: replays Night 0 against the REAL rule engine.
Skipped automatically until rule_engine.py + features.py exist in the project root."""
import asyncio
import json
import pathlib

import pytest

import integration
from helpers import client

NIGHT0 = pathlib.Path(__file__).parent / "data" / "Night_Watch_Night_0.json"


def test_night0_replay_matches_expected():
    if not integration.use_real():
        pytest.skip("real rule_engine.py / features.py not available yet")
    data = json.loads(NIGHT0.read_text(encoding="utf-8"))
    order = {}
    for w in data["waves"]:
        if w["kind"] == "ooo":
            order = {seq: i for i, seq in enumerate(w["order"])}
    dels = data["deliveries"]

    async def check(c, d, delay=0.0):
        await asyncio.sleep(delay)
        r = await c.post("/decide", json=d["event"])
        assert r.status_code == d["status"], d["event"]["seq"]
        got, exp = r.json(), d["body"]
        for k, v in exp.items():
            if k == "explanation":
                continue
            assert got.get(k) == v, (d["event"]["seq"], k, got.get(k), v)

    async def go():
        async with client() as c:
            i = 0
            while i < len(dels):
                if dels[i]["wave"] == "ooo":
                    group = [d for d in dels if d["wave"] == "ooo"]
                    await asyncio.gather(*[check(c, d, 0.05 * order[d["event"]["seq"]]) for d in group])
                    i += len(group)
                else:
                    await check(c, dels[i]); i += 1
    asyncio.run(go())
