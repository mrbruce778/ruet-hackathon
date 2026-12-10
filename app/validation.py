"""Static request validation (PS §7, §8.4). Raises ApiError with the exact error code."""
from .errors import ApiError
from .timeutil import parse_date, parse_ts

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
    "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}

# field -> kind
TYPE_FIELDS = {
    "ANALYST_VERDICT": {"ref_seq": "posint", "verdict": ("enum", VERDICTS)},
    "BENEFICIARY_ADD": {"customer": "customer", "beneficiary": "beneficiary"},
    "BILL_PAY": {"customer": "customer", "account_id": "str", "amount": "amount", "biller_category": "str"},
    "CARD_TXN": {"customer": "customer", "account_id": "str", "amount": "amount", "card_id": "str",
                 "merchant": "merchant", "entry_mode": ("enum", ENTRY_MODES)},
    "DEVICE_CHANGE": {"customer": "customer", "old_device_id": "str", "new_device_id": "str"},
    "LOGIN": {"customer": "customer", "device_id": "str", "geo": "str", "success": "bool"},
    "MFS_CASHOUT": {"customer": "customer", "account_id": "str", "amount": "amount", "agent_id": "str",
                    "geo": "str", "memo": "memo"},
    "PASSWORD_RESET": {"customer": "customer", "device_id": "str", "method": "str"},
    "REMITTANCE_IN": {"customer": "customer", "account_id": "str", "amount": "amount", "source_country": "str"},
    "RULES_UPDATE": {"rules": "object"},
    "SALARY_CREDIT": {"customer": "customer", "account_id": "str", "amount": "amount", "source": "str"},
    "SESSION_END": {},
    "SESSION_START": {"config": "config"},
    "SIM_SWAP": {"customer": "customer"},
    "TRANSFER": {"customer": "customer", "account_id": "str", "amount": "amount", "rail": ("enum", RAILS),
                 "device_id": "str", "geo": "str", "counterparty": "counterparty", "memo": "memo"},
}

CUSTOMER_FIELDS = {"id": "str", "segment": ("enum", SEGMENTS), "age_band": ("enum", AGE_BANDS),
                   "account_age_days": "nonneg", "last_active_days": "nonneg",
                   "avg_monthly_out": "nonneg", "home_geo": "str"}
COUNTERPARTY_FIELDS = {"account_id": "str", "bank": "str", "name": "str", "first_seen": "date_or_null"}
BENEFICIARY_FIELDS = {"account_id": "str", "bank": "str", "name": "str"}
MERCHANT_FIELDS = {"id": "str", "category": "str", "country": "str"}
CONFIG_FIELDS = {"night_start": "ts", "night_end": "ts", "hold_capacity_per_hour": "nonneg",
                 "gap_timeout_ms": "nonneg", "accounts": "accounts", "rules": "object"}
ACCOUNT_FIELDS = {"account_id": "str", "customer_id": "str", "balance": "int"}


def _is_int(v):
    return type(v) is int


def _check_block(obj, fields):
    for name, kind in fields.items():
        if kind == "memo":
            v = obj.get(name)
            if v is not None and type(v) is not str:
                raise ApiError(400, "INVALID_FIELD")
            continue
        if kind == "date_or_null":
            if name not in obj:
                raise ApiError(400, "MISSING_FIELD")
            v = obj[name]
            if v is not None and parse_date(v) is None:
                raise ApiError(400, "INVALID_FIELD")
            continue
        if name not in obj or obj[name] is None:
            raise ApiError(400, "MISSING_FIELD")
        _check_value(obj[name], kind)


def _check_value(v, kind):
    bad = False
    if kind == "str":
        bad = type(v) is not str
    elif kind == "int":
        bad = not _is_int(v)
    elif kind == "posint" or kind == "amount":
        bad = not _is_int(v) or v <= 0
    elif kind == "nonneg":
        bad = not _is_int(v) or v < 0
    elif kind == "bool":
        bad = type(v) is not bool
    elif kind == "ts":
        bad = parse_ts(v) is None
    elif kind == "object":
        bad = type(v) is not dict
    elif isinstance(kind, tuple) and kind[0] == "enum":
        bad = type(v) is not str or v not in kind[1]
    elif kind == "customer":
        if type(v) is not dict:
            raise ApiError(400, "INVALID_FIELD")
        _check_block(v, CUSTOMER_FIELDS)
    elif kind == "counterparty":
        if type(v) is not dict:
            raise ApiError(400, "INVALID_FIELD")
        _check_block(v, COUNTERPARTY_FIELDS)
    elif kind == "beneficiary":
        if type(v) is not dict:
            raise ApiError(400, "INVALID_FIELD")
        _check_block(v, BENEFICIARY_FIELDS)
    elif kind == "merchant":
        if type(v) is not dict:
            raise ApiError(400, "INVALID_FIELD")
        _check_block(v, MERCHANT_FIELDS)
    elif kind == "config":
        if type(v) is not dict:
            raise ApiError(400, "INVALID_FIELD")
        _check_block(v, CONFIG_FIELDS)
    elif kind == "accounts":
        if type(v) is not list:
            raise ApiError(400, "INVALID_FIELD")
        for acc in v:
            if type(acc) is not dict:
                raise ApiError(400, "INVALID_FIELD")
            _check_block(acc, ACCOUNT_FIELDS)
    if bad:
        raise ApiError(400, "INVALID_FIELD")


def validate_static(ev):
    """Envelope + type-specific checks that need no session state."""
    for name in ("session_id", "seq", "type", "ts", "received_at"):
        if name not in ev or ev[name] is None:
            raise ApiError(400, "MISSING_FIELD")
    if type(ev["type"]) is not str:
        raise ApiError(400, "INVALID_FIELD")
    if ev["type"] not in EVENT_TYPES:
        raise ApiError(400, "UNKNOWN_TYPE")
    if type(ev["session_id"]) is not str:
        raise ApiError(400, "INVALID_FIELD")
    if not _is_int(ev["seq"]) or ev["seq"] < 1:
        raise ApiError(400, "INVALID_FIELD")
    if parse_ts(ev["ts"]) is None or parse_ts(ev["received_at"]) is None:
        raise ApiError(400, "INVALID_FIELD")
    _check_block(ev, TYPE_FIELDS[ev["type"]])
    if ev["type"] == "SESSION_START" and ev["seq"] != 1:
        raise ApiError(400, "INVALID_FIELD")
