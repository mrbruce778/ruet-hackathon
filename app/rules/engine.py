"""Facts, features and rule evaluation (RL §1.3–1.6, §2)."""
import unicodedata

from ..timeutil import dhaka_date, dhaka_hour, parse_date

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_OUT = OUT4


# ---------------------------------------------------------------- features
def _key_value(ev, key):
    if key == "account":
        return ev.get("account_id")
    if key == "customer":
        c = ev.get("customer")
        return c.get("id") if isinstance(c, dict) else None
    if key == "card":
        return ev.get("card_id")
    if key == "device":
        return ev.get("device_id")
    if key == "payee":
        c = ev.get("counterparty")
        return c.get("account_id") if isinstance(c, dict) else None
    raise KeyError(key)


def _filter_ok(ev, filt):
    if filt is None:
        return True
    if filt == "failed":
        return ev.get("success") is False
    if filt == "success":
        return ev.get("success") is True
    if filt == "amt_ge_10000":
        a = ev.get("amount")
        return type(a) is int and a >= 10000
    if filt == "amt_le_100":
        a = ev.get("amount")
        return type(a) is int and a <= 100
    if filt == "new_payee":
        c = ev.get("counterparty")
        return not isinstance(c, dict) or c.get("first_seen") is None
    raise KeyError(filt)


def _field(ev, name):
    if name == "customer.id":
        c = ev.get("customer")
        return c.get("id") if isinstance(c, dict) else None
    return ev.get(name)


def F(measure, types, key, window=None, filt=None, inc=False, field=None):
    return {"measure": measure, "types": frozenset(types), "key": key, "window": window,
            "filt": filt, "inc": inc, "field": field}


T, M, C, B, L = "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN"
FEATURES = {
    "f.agents_90m": F("distinct", [M], "account", 90, inc=True, field="agent_id"),
    "f.bills_20m": F("count", [B], "account", 20),
    "f.card_30m": F("count", [C], "card", 30),
    "f.card_cnt_5m": F("count", [C], "card", 5),
    "f.card_count_10m": F("count", [C], "card", 10),
    "f.card_max_120m": F("max", [C], "card", 120, inc=True),
    "f.card_max_30m": F("max", [C], "card", 30),
    "f.card_txn_15m": F("count", [C], "card", 15),
    "f.cash_count_60m": F("count", [M], "customer", 60),
    "f.cash_max_45m": F("max", [M], "account", 45),
    "f.cashouts_10m": F("count", [M], "account", 10),
    "f.cp_senders_30m": F("distinct", [T], "payee", 30, inc=True, field="account_id"),
    "f.cust_amt_60m": F("sum", [T, L], "customer", 60),
    "f.dev_big_60m": F("count", [T, M], "device", 60, filt="amt_ge_10000"),
    "f.dev_fail_30m": F("count", [L], "device", 30, filt="failed"),
    "f.dev_people_60m": F("distinct", [L, T], "device", 60, field="customer.id"),
    "f.devices_60m": F("distinct", [L], "customer", 60, field="device_id"),
    "f.failed_25m": F("count", [L], "customer", 25, filt="failed"),
    "f.last_memo": F("last", [T], "account", field="memo"),
    "f.last_out_memo": F("last", [T, M], "account", field="memo"),
    "f.last_reset_method": F("last", ["PASSWORD_RESET"], "customer", field="method"),
    "f.mins_since_device_change": F("mins_since", ["DEVICE_CHANGE"], "customer"),
    "f.mins_since_fail": F("mins_since", [L], "customer", filt="failed"),
    "f.mins_since_login": F("mins_since", [L], "customer", filt="success"),
    "f.mins_since_out": F("mins_since", OUT4, "account"),
    "f.mins_since_reset": F("mins_since", ["PASSWORD_RESET"], "customer"),
    "f.mins_since_sim_swap": F("mins_since", ["SIM_SWAP"], "customer"),
    "f.new_device": F("last", ["DEVICE_CHANGE"], "customer", field="new_device_id"),
    "f.out_cnt_60m": F("count", OUT4, "account", 60),
    "f.out_new_sum_90m": F("sum", [T], "account", 90, filt="new_payee"),
    "f.out_sum_30m_inc": F("sum", OUT4, "account", 30, inc=True),
    "f.payers_60m": F("distinct", [T], "payee", 60, field="account_id"),
    "f.senders_15m": F("distinct", [T], "payee", 15, inc=True, field="account_id"),
    "f.senders_to_cp_60m": F("distinct", [T], "payee", 60, inc=True, field="account_id"),
    "f.small_card_10m": F("count", [C], "card", 10, filt="amt_le_100"),
    "f.tr_max_60m": F("max", [T], "account", 60),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = F("count", [L], "customer", _n, filt="failed")
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = F("count", OUT4, "account", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = F("sum", OUT4, "account", _n)


def _jkey(v):
    """Distinct-value key: values of different JSON types differ."""
    t = "bool" if type(v) is bool else "num" if type(v) in (int, float) else type(v).__name__
    return (t, v)


def compute_feature(name, ev, history):
    spec = FEATURES[name]
    kv = _key_value(ev, spec["key"])
    if kv is None:
        return None
    t = ev["_t"]
    lo = t - spec["window"] * 60 if spec["window"] is not None else None
    measure = spec["measure"]

    def qualifies(e):
        if e.get("type") not in spec["types"]:
            return False
        if _key_value(e, spec["key"]) != kv:
            return False
        if not _filter_ok(e, spec["filt"]):
            return False
        if lo is not None and not (lo <= e["_t"] <= t):
            return False
        return True

    if measure in ("last", "mins_since"):
        for e in reversed(history):
            if qualifies(e):
                if measure == "mins_since":
                    return (t - e["_t"]) // 60
                return e.get(spec["field"])
        return None

    items = [e for e in history if qualifies(e)]
    if spec["inc"] and qualifies(ev):
        items.append(ev)
    if measure == "count":
        return len(items)
    if measure == "sum":
        return sum(e["amount"] for e in items if type(e.get("amount")) is int)
    if measure == "max":
        vals = [e["amount"] for e in items if type(e.get("amount")) is int]
        return max(vals) if vals else None
    if measure == "distinct":
        vals = {_jkey(_field(e, spec["field"])) for e in items if _field(e, spec["field"]) is not None}
        return len(vals)
    raise KeyError(measure)


# ---------------------------------------------------------------- built-ins
BUILTINS = {"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
            "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
            "counterparty.mins_since_beneficiary_add"}

EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id",
    "event.rail", "event.memo", "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq", "event.verdict",
}


def is_known(fact):
    if fact in FEATURES or fact in BUILTINS:
        return True
    return fact.startswith("event.")


class FactContext:
    """Resolves fact keywords for one money-out event. Missing → None."""

    def __init__(self, ev, history, balance_before, fraud_payees):
        self.ev = ev
        self.history = history
        self.balance_before = balance_before
        self.fraud_payees = fraud_payees
        self.cache = {}

    def get(self, fact):
        if fact not in self.cache:
            self.cache[fact] = self._compute(fact)
        return self.cache[fact]

    def _compute(self, fact):
        ev = self.ev
        if fact.startswith("event."):
            cur = ev
            for part in fact[6:].split("."):
                if not isinstance(cur, dict) or part not in cur or part.startswith("_"):
                    return None
                cur = cur[part]
            if isinstance(cur, (dict, list)):
                return None
            return cur
        if fact in FEATURES:
            return compute_feature(fact, ev, self.history)
        typ = ev.get("type")
        is_out = typ in MONEY_OUT
        cp = ev.get("counterparty") if typ == "TRANSFER" else None
        if fact == "account.balance":
            return self.balance_before if is_out else None
        if fact == "txn.hour":
            return dhaka_hour(ev["_t"]) if is_out else None
        if fact == "txn.geo_is_home":
            if not is_out or ev.get("geo") is None:
                return None
            return ev.get("geo") == ev.get("customer", {}).get("home_geo")
        if fact == "txn.amount_pct_of_monthly_avg":
            if not is_out:
                return None
            avg = ev.get("customer", {}).get("avg_monthly_out")
            avg = avg if type(avg) is int else 0
            return ev["amount"] * 100 // max(1, avg)
        if cp is None:
            return None
        if fact == "counterparty.is_new":
            return cp.get("first_seen") is None
        if fact == "counterparty.first_seen_days":
            d = parse_date(cp.get("first_seen"))
            if d is None:
                return None
            return (dhaka_date(ev["_t"]) - d).days
        if fact == "counterparty.confirmed_fraud":
            return cp.get("account_id") in self.fraud_payees
        if fact == "counterparty.mins_since_beneficiary_add":
            cid = ev.get("customer", {}).get("id")
            payee = cp.get("account_id")
            for e in reversed(self.history):
                if (e.get("type") == "BENEFICIARY_ADD" and e.get("customer", {}).get("id") == cid
                        and cid is not None
                        and e.get("beneficiary", {}).get("account_id") == payee):
                    return (ev["_t"] - e["_t"]) // 60
            return None
        return None


# ---------------------------------------------------------------- evaluation
def _jtype(v):
    if v is None:
        return "null"
    if type(v) is bool:
        return "bool"
    if type(v) in (int, float):
        return "num"
    if type(v) is str:
        return "str"
    if type(v) is list:
        return "list"
    return "obj"


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fv, op, v):
    if op == "is_missing":
        return fv is None
    if fv is None:
        return False
    if op in ("eq", "neq"):
        if _jtype(fv) != _jtype(v):
            return False
        return fv == v if op == "eq" else fv != v
    if op in ("gt", "gte", "lt", "lte"):
        if _jtype(fv) != "num" or _jtype(v) != "num":
            return False
        return {"gt": fv > v, "gte": fv >= v, "lt": fv < v, "lte": fv <= v}[op]
    if op in ("in", "not_in"):
        if type(v) is not list:
            return False
        hit = any(_jtype(e) == _jtype(fv) and e == fv for e in v)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if type(fv) is not str or type(v) is not list:
            return False
        f = _norm(fv)
        return any(type(e) is str and _norm(e) in f for e in v)
    return False


def eval_cond(cond, ctx):
    kind = cond[0]
    if kind == "leaf":
        _, fact, op, v = cond
        fv = ctx.get(fact) if is_known(fact) else None
        return eval_leaf(fv, op, v)
    if kind == "all":
        return all(eval_cond(c, ctx) for c in cond[1])
    if kind == "any":
        return any(eval_cond(c, ctx) for c in cond[1])
    if kind == "not":
        return not eval_cond(cond[1], ctx)
    return False


def cond_facts(cond, out):
    kind = cond[0]
    if kind == "leaf":
        out.append(cond[1])
    elif kind in ("all", "any"):
        for c in cond[1]:
            cond_facts(c, out)
    elif kind == "not":
        cond_facts(cond[1], out)
    return out


SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


class Ruleset:
    """A compiled, ordered ruleset. rules: list of dicts {id, priority, when, decision, reason, freeze, stop}."""

    def __init__(self, default, rules, version=None):
        self.version = version
        self.default = default
        self.rules = sorted(rules, key=lambda r: (r["priority"], r["id"]))
        keys = []
        for r in self.rules:
            for f in cond_facts(r["when"], []):
                if not f.startswith("event.") and is_known(f) and f not in keys:
                    keys.append(f)
        self.fact_keys = keys

    def evaluate(self, ctx):
        matched = []
        for r in self.rules:
            if eval_cond(r["when"], ctx):
                matched.append(r)
                if r["stop"]:
                    break
        if not matched:
            return self.default["decision"], [self.default["reason"]], [], False
        decision = max((r["decision"] for r in matched), key=lambda d: SEVERITY[d])
        reasons = []
        for r in matched:
            # organizer clarification: only reasons of matched rules whose decision is the winning decision
            if r["decision"] == decision and r["reason"] not in reasons:
                reasons.append(r["reason"])
        if len(reasons) > 1 and "NONE" in reasons:
            reasons.remove("NONE")
        freeze = decision == "DECLINE" and any(r["decision"] == "DECLINE" and r["freeze"] for r in matched)
        return decision, reasons, [r["id"] for r in matched], freeze
