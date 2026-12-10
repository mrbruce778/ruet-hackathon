"""Replay a night file (Night_Watch_Night_0.json format) against the service and diff graded fields.

Usage:  python tools/replay.py NIGHT.json [BASE_URL]     (no URL -> in-process app)

Delivery options understood (in addition to the official format):
  "wave": "ooo" + "block": n   consecutive deliveries with the same block are sent concurrently,
                                in listed order, staggered by 30 ms
  "delay_ms": n                 sleep before sending this delivery
  "raw": "..."                  send this raw body instead of "event"
  "session_suffix"              (set by tests) appended to every session_id for isolation
"""
import asyncio
import json
import sys
import time

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts")


def _client(base_url):
    if base_url:
        return httpx.AsyncClient(base_url=base_url, timeout=10)
    sys.path.insert(0, ".")
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=10)


def diff(expected_status, expected_body, status, body):
    errs = []
    if status != expected_status:
        errs.append(f"status {status} != {expected_status}")
    if expected_status != 200:
        if body != expected_body:
            errs.append(f"body {body} != {expected_body}")
        return errs
    for k in GRADED:
        exp = expected_body.get(k)
        got = body.get(k) if isinstance(body, dict) else None
        if k == "facts":
            exp = exp or {}
            got = got or {}
            for fk, fv in exp.items():
                if fk not in got or got[fk] != fv or type(got[fk]) is not type(fv):
                    errs.append(f"facts[{fk}] {got.get(fk, '<absent>')!r} != {fv!r}")
            continue
        if k == "balance_after" and exp is None:
            continue
        if got != exp:
            errs.append(f"{k} {got!r} != {exp!r}")
    return errs


async def _send(client, d, suffix):
    if d.get("delay_ms"):
        await asyncio.sleep(d["delay_ms"] / 1000)
    if "raw" in d:
        content = d["raw"]
    else:
        ev = dict(d["event"])
        if suffix:
            ev["session_id"] = ev["session_id"] + suffix
        content = json.dumps(ev)
    t0 = time.monotonic()
    r = await client.post("/decide", content=content, headers={"content-type": "application/json"})
    elapsed = time.monotonic() - t0
    try:
        body = r.json()
    except Exception:
        body = r.text
    return r.status_code, body, elapsed


async def replay(night, base_url=None, suffix="", verbose=True):
    deliveries = night["deliveries"]
    results = [None] * len(deliveries)
    async with _client(base_url) as client:
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block = d.get("block")
                j = i
                while j < len(deliveries) and deliveries[j].get("wave") == "ooo" and deliveries[j].get("block") == block:
                    j += 1
                group = list(range(i, j))

                async def staggered(k, n):
                    await asyncio.sleep(0.03 * n)
                    results[k] = await _send(client, deliveries[k], suffix)

                await asyncio.gather(*(staggered(k, n) for n, k in enumerate(group)))
                i = j
            else:
                results[i] = await _send(client, d, suffix)
                i += 1
    failures = 0
    for d, (status, body, elapsed) in zip(deliveries, results):
        seq = d.get("event", {}).get("seq", "?")
        errs = diff(d["status"], d["body"], status, body)
        if elapsed > 7.5:
            errs.append(f"slow: {elapsed:.1f}s")
        if errs:
            failures += 1
        if verbose and errs:
            print(f"seq {seq} ({d.get('event', {}).get('type', 'raw')}): " + "; ".join(errs))
    if verbose:
        print(f"{night.get('night')}: {len(deliveries) - failures}/{len(deliveries)} deliveries fully correct")
    return failures


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        n = json.load(f)
    url = sys.argv[2] if len(sys.argv) > 2 else None
    sys.exit(1 if asyncio.run(replay(n, url, suffix="" if url else "")) else 0)
