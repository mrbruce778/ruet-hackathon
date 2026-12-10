import asyncio
import glob
import json
import random
import uuid

import httpx
import pytest

from app.main import app
from app.rules.engine import eval_leaf
from tools.replay import replay

NIGHTS = ["spec_bundle/problem_set/Night_Watch_Night_0.json"] + sorted(glob.glob("tests/nights/night_t0*.json"))


@pytest.mark.parametrize("path", NIGHTS)
def test_night_replay(path):
    with open(path, encoding="utf-8") as f:
        night = json.load(f)
    assert asyncio.run(replay(night, suffix="-" + uuid.uuid4().hex[:6])) == 0


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=10)


def _start(sid, balance=100000, capacity=100, rules=None):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
                       "rules": rules or {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"},
                                          "rules": [{"id": "R-1", "priority": 1, "enabled": True,
                                                     "text": "If the amount is more than 9000 Taka, hold it for the analysts as mule activity and keep checking the rest."}]}}}


def _tr(sid, seq, amount):
    t = f"2026-12-10T23:{seq // 60:02d}:{seq % 60:02d}+06:00"
    return {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": t, "received_at": t,
            "customer": {"id": "C-1", "segment": "GENERAL", "age_band": "36-45", "account_age_days": 10,
                         "last_active_days": 0, "avg_monthly_out": 1000, "home_geo": "Khulna"},
            "account_id": "A-1", "amount": amount, "rail": "NPSB", "device_id": "D-1", "geo": "Khulna",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}}


def test_rush_hour_shuffled_matches_sequential():
    """30 concurrent requests for one account, shuffled with stagger: answers must equal in-seq processing."""
    async def run(shuffle):
        sid = "RUSH-" + uuid.uuid4().hex[:6]
        async with _client() as c:
            assert (await c.post("/decide", json=_start(sid, balance=100000))).status_code == 200
            evs = [_tr(sid, s, 4000 + 1000 * (s % 7)) for s in range(2, 32)]
            order = evs[:]
            if shuffle:
                random.Random(7).shuffle(order)

            async def send(e, i):
                await asyncio.sleep(0.003 * i)
                return e["seq"], (await c.post("/decide", json=e)).json()

            res = dict(await asyncio.gather(*(send(e, i) for i, e in enumerate(order))))
            return [(res[s]["decision"], res[s]["balance_after"]) for s in sorted(res)]

    seq_answers = asyncio.run(run(False))
    assert asyncio.run(run(True)) == seq_answers
    assert any(d == "DECLINE" for d, _ in seq_answers)  # balance ran out: no overdraft
    assert all(b >= 0 for _, b in seq_answers)


def test_isolation_same_ids_different_nights():
    async def go():
        async with _client() as c:
            a, b = "ISO-A-" + uuid.uuid4().hex[:4], "ISO-B-" + uuid.uuid4().hex[:4]
            await c.post("/decide", json=_start(a, balance=5000))
            await c.post("/decide", json=_start(b, balance=50000))
            ra = (await c.post("/decide", json=_tr(a, 2, 1000))).json()
            rb = (await c.post("/decide", json=_tr(b, 2, 1000))).json()
            return ra["balance_after"], rb["balance_after"]
    assert asyncio.run(go()) == (4000, 49000)


def test_duplicate_while_pending_shares_answer():
    async def go():
        async with _client() as c:
            sid = "DUPP-" + uuid.uuid4().hex[:4]
            await c.post("/decide", json=_start(sid))
            e3 = _tr(sid, 3, 100)
            t1 = asyncio.create_task(c.post("/decide", json=e3))
            t2 = asyncio.create_task(c.post("/decide", json=dict(e3, received_at="2026-12-10T23:59:00+06:00")))
            await asyncio.sleep(0.05)
            r2 = await c.post("/decide", json=_tr(sid, 2, 100))
            a, b = await t1, await t2
            return r2.json()["balance_after"], a.json(), b.json()
    bal2, a, b = asyncio.run(go())
    assert bal2 == 99900 and a == b and a["balance_after"] == 99800


@pytest.mark.parametrize("fv,op,v,exp", [
    (1, "eq", True, False), (True, "eq", 1, False), (None, "neq", 5, False), ("a", "neq", 1, False),
    (True, "gt", 0, False), (5, "gte", 5, True), (None, "not_in", [1], False), (2, "not_in", [], True),
    (2, "in", [], False), ("2", "in", [2], False), ("Hello Bkash", "contains_any", ["BKASH"], True),
    ("x", "contains_any", [""], True), ("x", "contains_any", [], False), (5, "contains_any", ["5"], False),
    (None, "is_missing", None, True), (0, "is_missing", None, False), (2 ** 40, "gt", 2 ** 39, True),
])
def test_operators(fv, op, v, exp):
    assert eval_leaf(fv, op, v) is exp
