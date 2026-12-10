"""Paraphrase corpus: rule text -> expected compiled rule (written by hand from RL §1.7 / §2)."""
import pytest

from app.rules.compiler import compile_text, compiled_to_json

L = lambda f, op, v: {"fact": f, "op": op, "value": v}
OUT = "the 10 minutes before this one"

CASES = [
    # (text, when, decision, reason, freeze, stop)
    ("If the amount is 50000 Taka or more, decline it as an account takeover and don't check any further rules.",
     L("event.amount", "gte", 50000), "DECLINE", "ACCOUNT_TAKEOVER", False, True),
    ("Approve it with no fraud reason and keep checking the rest when the amount is less than 500 Taka.",
     L("event.amount", "lt", 500), "APPROVE", "NONE", False, False),
    ("If it's sent by RTGS, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     L("event.rail", "eq", "RTGS"), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the customer is elderly and the amount is more than 20000 Taka, hold it for the analysts as a social engineering scam and keep checking the rest.",
     {"all": [L("event.customer.segment", "eq", "ELDERLY"), L("event.amount", "gt", 20000)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the customer is aged 60 or more and the memo contains any of these, ignoring case: \"gift\", \"lottery\", \"prize\", hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"all": [L("event.customer.age_band", "eq", "60+"), L("event.memo", "contains_any", ["gift", "lottery", "prize"])]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the customer has been inactive for 365 days or more and the amount is at least 90 percent of their average monthly outgoing amount, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     {"all": [L("event.customer.last_active_days", "gte", 365), L("txn.amount_pct_of_monthly_avg", "gte", 90)]}, "DECLINE", "DORMANT_REACTIVATION", True, True),
    ("If the payee has been confirmed as a fraudster by the bank's analysts, decline it as mule activity and don't check any further rules.",
     L("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", False, True),
    ("If the customer added this payee as a beneficiary 30 minutes ago or less, hold it for the analysts as an account takeover and keep checking the rest.",
     L("counterparty.mins_since_beneficiary_add", "lte", 30), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the customer first paid this payee 3 days ago or less, hold it for the analysts as a social engineering scam and keep checking the rest.",
     L("counterparty.first_seen_days", "lte", 3), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the merchant's country is none of these: \"BD\", hold it for the analysts as card testing and keep checking the rest.",
     L("event.merchant.country", "not_in", ["BD"]), "HOLD", "CARD_TESTING", False, False),
    ("If the merchant's category is one of \"GAMING\" and \"CRYPTO\", decline it as card testing and keep checking the rest.",
     L("event.merchant.category", "in", ["GAMING", "CRYPTO"]), "DECLINE", "CARD_TESTING", False, False),
    ("If the memo is missing or null, approve it with no fraud reason and keep checking the rest.",
     L("event.memo", "is_missing", None), "APPROVE", "NONE", False, False),
    ("If it is not the case that the transfer is made from the customer's home city, hold it for the analysts as an account takeover and keep checking the rest.",
     {"not": L("txn.geo_is_home", "eq", True)}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the hour on a clock in Dhaka is 2 or less, hold it for the analysts as an account takeover and keep checking the rest.",
     L("txn.hour", "lte", 2), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the available balance is less than 1000 Taka, approve it with no fraud reason and keep checking the rest.",
     L("account.balance", "lt", 1000), "APPROVE", "NONE", False, False),
    ("If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 60 minutes before this one is more than 100000 Taka, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.out_sum_60m", "gt", 100000), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this one, including this one, is 80000 Taka or more, decline it as mule activity and keep checking the rest.",
     L("f.out_sum_30m_inc", "gte", 80000), "DECLINE", "MULE_ACTIVITY", False, False),
    ("If the number of different MFS agents that paid cash-outs from the same account in the 90 minutes before this one, including this one, is 3 or more, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.agents_90m", "gte", 3), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the number of different accounts that sent transfers to this payee in the 60 minutes before this one is 2 or more, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.payers_60m", "gte", 2), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the number of different accounts that sent transfers to this payee in the 60 minutes before this one, including this one, is 2 or more, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.senders_to_cp_60m", "gte", 2), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the largest card payment on the same card in the 30 minutes before this one is 100 Taka or less and the amount is more than 5000 Taka, decline it as card testing and keep checking the rest.",
     {"all": [L("f.card_max_30m", "lte", 100), L("event.amount", "gt", 5000)]}, "DECLINE", "CARD_TESTING", False, False),
    ("If the customer's password was reset 30 minutes ago or less and the last password reset was done by \"CALL_CENTER\", hold it for the analysts as an account takeover and keep checking the rest.",
     {"all": [L("f.mins_since_reset", "lte", 30), L("f.last_reset_method", "eq", "CALL_CENTER")]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the customer changed their device 20 minutes ago or less, hold it for the analysts as an account takeover and keep checking the rest.",
     L("f.mins_since_device_change", "lte", 20), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the number of different devices the customer logged in from in the 60 minutes before this one is 3 or more, hold it for the analysts as an account takeover and keep checking the rest.",
     L("f.devices_60m", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the customer failed to log in 3 or more times in the 15 minutes before this one, hold it for the analysts as an account takeover and keep checking the rest.",
     L("unknown", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER", False, False),  # 15-minute window not in the table -> missing
    ("If the customer's risk score is 80 or more, decline it as an account takeover and keep checking the rest.",
     L("unknown", "gte", 80), "DECLINE", "ACCOUNT_TAKEOVER", False, False),
    ("If either the amount is more than 30000 Taka or it is sent by RTGS, and the payee is new to the customer, hold it for the analysts as mule activity and keep checking the rest.",
     {"all": [{"any": [L("event.amount", "gt", 30000), L("event.rail", "eq", "RTGS")]}, L("counterparty.is_new", "eq", True)]}, "HOLD", "MULE_ACTIVITY", False, False),
    ("Hold it for the analysts as an account takeover and keep checking the rest if any one of these is true: the amount is 40000 Taka or more, the merchant's country is \"US\", or the card was used online.",
     {"any": [L("event.amount", "gte", 40000), L("event.merchant.country", "eq", "US"), L("event.entry_mode", "eq", "ONLINE")]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If it is not the case that both the amount is less than 1000 Taka and the merchant's country is \"BD\", hold it for the analysts as card testing and keep checking the rest.",
     {"not": {"all": [L("event.amount", "lt", 1000), L("event.merchant.country", "eq", "BD")]}}, "HOLD", "CARD_TESTING", False, False),
    ("If the payee is new and the payee's name is the string \"7000\", decline it as a social engineering scam and keep checking the rest.",
     {"all": [L("counterparty.is_new", "eq", True), L("event.counterparty.name", "eq", "7000")]}, "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If whether the payee is new equals the number 1, decline it as a social engineering scam and keep checking the rest.",
     L("counterparty.is_new", "eq", 1), "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the amount is one of an empty list of values, which is never true, approve it with no fraud reason and keep checking the rest.",
     L("event.amount", "in", []), "APPROVE", "NONE", False, False),
    ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.",
     {"all": []}, "APPROVE", "NONE", False, False),
    ("If the number of MFS cash-outs from the same account in the 10 minutes before this one is 2 or more and the latest memo on a transfer or MFS cash-out from the same account contains any of these, ignoring case: \"bkash\", decline it as mule activity and keep checking the rest.",
     {"all": [L("f.cashouts_10m", "gte", 2), L("f.last_out_memo", "contains_any", ["bkash"])]}, "DECLINE", "MULE_ACTIVITY", False, False),
    ("If the number of transfers or MFS cash-outs of 10000 Taka or more from the same device in the 60 minutes before this one is at least 2, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.dev_big_60m", "gte", 2), "HOLD", "MULE_ACTIVITY", False, False),
    ("If the amount is -5 or more, approve it with no fraud reason and keep checking the rest.",
     L("event.amount", "gte", -5), "APPROVE", "NONE", False, False),
]


def _norm(c):
    if "fact" in c:
        f = "unknown" if c["fact"].startswith("unknown.") else c["fact"]
        return ("leaf", f, c["op"], repr(c["value"]))
    k = next(iter(c))
    if k == "not":
        return ("not", _norm(c[k]))
    return (k, tuple(sorted(_norm(x) for x in c[k])))


@pytest.mark.parametrize("text,when,dec,reason,freeze,stop", CASES)
def test_compile(text, when, dec, reason, freeze, stop):
    c = compile_text(text)
    assert c is not None
    got = _norm(compiled_to_json(c["when"]))
    assert got == _norm(when), compiled_to_json(c["when"])
    assert (c["decision"], c["reason"], c["freeze"], c["stop"]) == (dec, reason, freeze, stop)
