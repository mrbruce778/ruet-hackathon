"""Puku integration: validation, fallback on unavailability/timeout, no regressions."""
import asyncio
import json
import os
import sys
import time

import pytest

from app.rules import puku
from app.rules.compiler import compile_ruleset_async, compiled_to_json

NIGHT0 = json.load(open("spec_bundle/problem_set/Night_Watch_Night_0.json", encoding="utf-8"))
R2 = NIGHT0["deliveries"][4]["event"]["rules"]


def test_validate_accepts_good_rule():
    c = puku.validate_rule({"id": "X", "when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                                                        {"not": {"fact": "event.rail", "op": "eq", "value": "RTGS"}}]},
                            "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True})
    assert c["decision"] == "DECLINE" and c["freeze"] is True
    assert compiled_to_json(c["when"])["all"][1] == {"not": {"fact": "event.rail", "op": "eq", "value": "RTGS"}}


@pytest.mark.parametrize("bad", [
    {"when": {"fact": "event.amount", "op": "approx", "value": 1}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False},
    {"when": {"fact": "event.amount", "op": "gt", "value": "5"}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False},
    {"when": {"fact": "event.amount", "op": "in", "value": 5}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False},
    {"when": {"fact": "event.amount", "op": "gt", "value": 5}, "decision": "BLOCK", "reason": "NONE", "freeze": False, "stop": False},
    {"when": {"fact": "event.amount", "op": "gt", "value": 5}, "decision": "HOLD", "reason": "FRAUD", "freeze": False, "stop": False},
    {"when": {"all": [{"fact": "event.amount"}]}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False},
    {"when": {"and": []}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False},
    "not an object",
])
def test_validate_rejects_bad_output(bad):
    assert puku.validate_rule(bad) is None


def test_undefined_keyword_becomes_missing_fact():
    c = puku.validate_rule({"when": {"fact": "risk.score", "op": "gt", "value": 70}, "decision": "DECLINE",
                            "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False})
    assert c["when"][1].startswith("unknown.")


def test_hold_cannot_freeze():
    c = puku.validate_rule({"when": {"all": []}, "decision": "HOLD", "reason": "NONE", "freeze": True, "stop": False})
    assert c["freeze"] is False


def _regex_only():
    os.environ.pop("PUKU_AI_API_KEY", None)
    return asyncio.run(compile_ruleset_async(R2))


def test_unavailable_falls_back_to_regex(monkeypatch, tmp_path):
    baseline, ok0 = _regex_only()
    bad = tmp_path / "compile.mjs"
    bad.write_text("process.stdout.write('{\"ok\":false,\"error\":\"authentication_failed\"}')")
    monkeypatch.setattr(puku, "BRIDGE", str(bad))
    monkeypatch.setenv("PUKU_AI_API_KEY", "test-key")
    monkeypatch.setenv("NW_PUKU_MODE", "llm_first")
    rs, ok = asyncio.run(compile_ruleset_async(R2))
    assert ok and ok0 and [r["when"] for r in rs.rules] == [r["when"] for r in baseline.rules]


def test_timeout_is_bounded_and_falls_back(monkeypatch, tmp_path):
    slow = tmp_path / "compile.mjs"
    slow.write_text("setTimeout(() => {}, 60000)")
    monkeypatch.setattr(puku, "BRIDGE", str(slow))
    monkeypatch.setenv("PUKU_AI_API_KEY", "test-key")
    monkeypatch.setenv("NW_PUKU_MODE", "llm_first")
    monkeypatch.setenv("NW_PUKU_TIMEOUT_MS", "1000")
    t = time.monotonic()
    rs, ok = asyncio.run(compile_ruleset_async(R2))
    assert time.monotonic() - t < 3 and ok and [r["id"] for r in rs.rules] == ["R-ATO-02", "R-ATO-03"]


def test_valid_llm_output_is_used(monkeypatch, tmp_path):
    fake = tmp_path / "compile.mjs"
    fake.write_text("process.stdout.write(JSON.stringify({ok:true, rules:[{id:'R-ATO-03', when:{fact:'f.failed_logins_45m',"
                    "op:'gte', value:3}, decision:'DECLINE', reason:'ACCOUNT_TAKEOVER', freeze:false, stop:false}]}))")
    monkeypatch.setattr(puku, "BRIDGE", str(fake))
    monkeypatch.setenv("PUKU_AI_API_KEY", "test-key")
    monkeypatch.setenv("NW_PUKU_MODE", "llm_first")
    puku._cache.clear()
    rs, ok = asyncio.run(compile_ruleset_async(R2))
    r3 = [r for r in rs.rules if r["id"] == "R-ATO-03"][0]
    r2 = [r for r in rs.rules if r["id"] == "R-ATO-02"][0]
    assert r3["decision"] == "DECLINE" and r3["when"] == ("leaf", "f.failed_logins_45m", "gte", 3)
    assert r2["decision"] == "DECLINE" and r2["stop"] is True  # missing from LLM output -> regex result kept
    puku._cache.clear()


def test_all_rules_uncompilable_gives_422_semantics(monkeypatch):
    monkeypatch.delenv("PUKU_AI_API_KEY", raising=False)
    rs, ok = asyncio.run(compile_ruleset_async({"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"},
                                                "rules": [{"id": "Q", "priority": 1, "enabled": True,
                                                           "text": "Something vague about money."}]}))
    assert ok is False and rs.rules == []
