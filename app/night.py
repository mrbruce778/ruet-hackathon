"""One night (session): ordering, idempotency, ledger and the decision pipeline (PS §6, §10)."""
import asyncio
import json

from .errors import ApiError
from .rules.engine import FactContext, Ruleset
from .timeutil import hour_bucket, parse_ts
from .validation import MONEY, MONEY_IN, MONEY_OUT

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def canonical(ev):
    return json.dumps({k: v for k, v in ev.items() if k != "received_at" and not k.startswith("_")},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class Slot:
    __slots__ = ("ev", "canon", "future", "compiled")

    def __init__(self, ev, canon, future, compiled):
        self.ev, self.canon, self.future, self.compiled = ev, canon, future, compiled


class Night:
    def __init__(self, session_id, config):
        self.session_id = session_id
        self.config = config
        self.capacity = config["hold_capacity_per_hour"]
        self.gap_s = config["gap_timeout_ms"] / 1000.0
        self.balances = {}
        self.owner = {}
        for acc in config["accounts"]:
            self.balances[acc["account_id"]] = acc["balance"]
            self.owner[acc["account_id"]] = acc["customer_id"]
        self.frozen = set()
        self.holds = {}  # seq -> {account, amount, status, to}
        self.cap_used = {}
        self.fraud_payees = set()
        self.history = []
        self.ruleset = None
        self.next_seq = 1
        self.pending = {}
        self.results = {}  # seq -> (status, body, canon)
        self.given_up = set()
        self.compiling = set()  # ruleset seqs currently being compiled (never given up)
        self.processed_events = {}  # seq -> event (valid, processed)
        self._timer = None

    # ------------------------------------------------------------ admission
    def check_accounts(self, ev):
        if ev["type"] in MONEY:
            if ev["account_id"] not in self.balances:
                raise ApiError(400, "UNKNOWN_ACCOUNT")
            if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
                if ev["counterparty"]["account_id"] not in self.balances:
                    raise ApiError(400, "UNKNOWN_ACCOUNT")

    def admit(self, ev, compiled):
        """Returns ('done', (status, body)) or ('wait', future)."""
        seq = ev["seq"]
        canon = canonical(ev)
        if seq in self.results:
            status, body, c = self.results[seq]
            if c != canon:
                raise ApiError(409, "PAYLOAD_MISMATCH")
            return "done", (status, body)
        if seq in self.pending:
            slot = self.pending[seq]
            if slot.canon != canon:
                raise ApiError(409, "PAYLOAD_MISMATCH")
            return "wait", slot.future
        if seq < self.next_seq or seq in self.given_up:
            raise ApiError(409, "STALE_SEQ")
        fut = asyncio.get_running_loop().create_future()
        self.pending[seq] = Slot(ev, canon, fut, compiled)
        self._drain()
        return "wait", fut

    # ------------------------------------------------------------ ordering
    def _drain(self):
        progressed = False
        while self.next_seq in self.pending:
            slot = self.pending.pop(self.next_seq)
            try:
                status, body = self._process(slot.ev, slot.compiled)
            except Exception:  # never let one event kill the night
                status, body = 200, dict(ACK)
            self.results[slot.ev["seq"]] = (status, body, slot.canon)
            if not slot.future.done():
                slot.future.set_result((status, body))
            self.next_seq += 1
            progressed = True
        if progressed and self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self.pending and self._timer is None:
            loop = asyncio.get_running_loop()
            self._timer = loop.call_later(self.gap_s, self._on_gap)

    def _on_gap(self):
        self._timer = None
        if self.next_seq in self.compiling:  # ruleset still compiling: it is not lost, wait again
            self._timer = asyncio.get_running_loop().call_later(0.1, self._on_gap)
            return
        self.give_up_until(min(self.pending) if self.pending else self.next_seq)

    def give_up_until(self, seq):
        """Give up every missing seq below `seq` and process what becomes ready."""
        while self.next_seq < seq and self.next_seq not in self.pending and self.next_seq not in self.compiling:
            self.given_up.add(self.next_seq)
            self.next_seq += 1
        self._drain()

    # ------------------------------------------------------------ processing
    def _process(self, ev, compiled):
        typ = ev["type"]
        ev["_t"] = parse_ts(ev["ts"])
        status, body = 200, None
        if typ == "SESSION_START":
            ruleset, ok = compiled
            self.ruleset = ruleset
            body = dict(ACK) if ok else None
            if not ok:
                status, body = 422, {"error": "COMPILATION_FAILED"}
        elif typ == "RULES_UPDATE":
            ruleset, ok = compiled
            if ok:
                self.ruleset = ruleset
                body = dict(ACK)
            else:
                status, body = 422, {"error": "COMPILATION_FAILED"}
        elif typ == "ANALYST_VERDICT":
            self._verdict(ev)
            body = dict(ACK)
        elif typ in MONEY_IN:
            body = self._money_in(ev)
        elif typ in MONEY_OUT:
            body = self._money_out(ev)
        else:
            body = dict(ACK)
        self.history.append(ev)
        self.processed_events[ev["seq"]] = ev
        return status, body

    def _credit(self, account, amount):
        self.balances[account] += amount

    def _money_in(self, ev):
        acc = ev["account_id"]
        self._credit(acc, ev["amount"])
        bal = self.balances[acc]
        return {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                "balance_after": bal, "facts": {},
                "explanation": f"APPROVE: incoming {ev['type']} of {ev['amount']} credited; balance {bal}."}

    def _money_out(self, ev):
        acc, amt = ev["account_id"], ev["amount"]
        avail = self.balances[acc]
        if acc in self.frozen:
            return {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [],
                    "actions": [], "balance_after": avail, "facts": {},
                    "explanation": f"DECLINE: account {acc} is frozen."}
        if avail < amt:
            return {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                    "actions": [], "balance_after": avail, "facts": {},
                    "explanation": f"DECLINE: available balance {avail} is lower than amount {amt}."}
        ruleset = self.ruleset or Ruleset(self._default(), [])
        ctx = FactContext(ev, self.history, avail, self.fraud_payees)
        facts = {k: ctx.get(k) for k in ruleset.fact_keys}
        decision, reasons, matched, freeze = ruleset.evaluate(ctx)
        if decision == "HOLD":
            bucket = hour_bucket(ev["_t"])
            used = self.cap_used.get(bucket, 0)
            if used >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.cap_used[bucket] = used + 1
        actions = []
        if decision == "DECLINE" and freeze:
            actions = [{"type": "FREEZE", "account_id": acc}]
            self.frozen.add(acc)
        internal_to = None
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
            internal_to = ev["counterparty"]["account_id"]
        if decision == "APPROVE":
            self.balances[acc] -= amt
            if internal_to is not None:
                self._credit(internal_to, amt)
        elif decision == "HOLD":
            self.balances[acc] -= amt
            self.holds[ev["seq"]] = {"account": acc, "amount": amt, "status": "open", "to": internal_to}
        bal = self.balances[acc]
        fact_txt = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
        who = ", ".join(matched) if matched else "default"
        expl = f"{decision} by {who} ({', '.join(reasons)}); facts: {fact_txt or 'none'}."
        return {"decision": decision, "reason_codes": reasons, "matched_rules": matched, "actions": actions,
                "balance_after": bal, "facts": facts, "explanation": expl}

    def _default(self):
        rules = self.config.get("rules") if isinstance(self.config.get("rules"), dict) else {}
        d = rules.get("default") if isinstance(rules.get("default"), dict) else {}
        dec = d.get("decision") if d.get("decision") in ("APPROVE", "HOLD", "DECLINE") else "APPROVE"
        return {"decision": dec, "reason": d.get("reason") if type(d.get("reason")) is str else "NONE"}

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        target = self.processed_events.get(ref)
        if target is None or ref >= ev["seq"]:
            return
        hold = self.holds.get(ref)
        if hold is not None and hold["status"] == "open":
            if ev["verdict"] == "FRAUD":
                self.balances[hold["account"]] += hold["amount"]
                hold["status"] = "released"
            else:
                hold["status"] = "captured"
                if hold["to"] is not None:
                    self._credit(hold["to"], hold["amount"])
        if ev["verdict"] == "FRAUD" and target.get("type") == "TRANSFER":
            self.fraud_payees.add(target["counterparty"]["account_id"])
