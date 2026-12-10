"""Builds three hand-worked test nights in the Night_Watch_Night_0.json format.

Every expected answer below was worked out BY HAND from the spec, not produced by the service.
Each delivery carries a "why" string (also kept as the comment next to it) citing the spec section.
PS = Problem Statement, RL = Rule Language.

Run:  python tests/nights/build_nights.py      -> writes tests/nights/*.json
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def cust(cid, avg=30000, home="Rajshahi", segment="SALARIED"):
    return {"id": cid, "segment": segment, "age_band": "26-35", "account_age_days": 900,
            "last_active_days": 1, "avg_monthly_out": avg, "home_geo": home}


def ts(hms, day="10"):
    return f"2026-12-{day}T{hms}+06:00"


def money(decision, reasons, matched, balance, facts, actions=None):
    return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions or [], "balance_after": balance, "facts": facts}


def d(event, status, body, why, **extra):
    out = {"event": event, "wave": extra.pop("wave", "seq"), "status": status, "body": body, "why": why}
    out.update(extra)
    return out


# =====================================================================================
# NIGHT T-01: card testing
# =====================================================================================
def night_card_testing():
    S = "T01-CARD"
    C1, C2 = cust("C-201"), cust("C-202")

    def card(seq, hms, acc, c, card_id, amount):
        return {"session_id": S, "seq": seq, "type": "CARD_TXN", "ts": ts(hms), "received_at": ts(hms),
                "customer": c, "account_id": acc, "amount": amount, "card_id": card_id,
                "merchant": {"id": "M-77", "category": "GAMING", "country": "SG"}, "entry_mode": "ONLINE"}

    rules = {"version": "CT-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-CT-01", "priority": 10, "enabled": True,
         "text": "If there have been 3 or more card payments on the same card in the 5 minutes before this one, "
                 "and the number of card payments of 100 Taka or less on the same card in the 10 minutes before "
                 "this one is at least 2, and the amount is more than 1000 Taka, then decline it as card testing, "
                 "freeze the account, and don't check any further rules."},
        # compiles to all[f.card_cnt_5m gte 3, f.small_card_10m gte 2, event.amount gt 1000] DECLINE CARD_TESTING freeze stop
        {"id": "R-CT-02", "priority": 20, "enabled": True,
         "text": "Hold it for the analysts as card testing and keep checking the rest if the card has been used "
                 "for 2 or more card payments in the 5 minutes before this one."},
        # compiles to f.card_cnt_5m gte 2 -> HOLD CARD_TESTING, stop false
    ]}
    start = {"session_id": S, "seq": 1, "type": "SESSION_START", "ts": ts("22:00:00"), "received_at": ts("22:00:00"),
             "config": {"night_start": ts("22:00:00"), "night_end": ts("04:00:00", "11"),
                        "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-201", "customer_id": "C-201", "balance": 50000},
                                     {"account_id": "A-202", "customer_id": "C-202", "balance": 1000}],
                        "rules": rules}}
    F = lambda cnt, small: {"f.card_cnt_5m": cnt, "f.small_card_10m": small}  # facts both enabled rules read (PS §8.2)
    D = [
        d(start, 200, ACK, "SESSION_START compiles -> plain ACK (RL §1.8)."),
        # seq 2: first charge on card K-1. No earlier card payments -> both counts 0 (RL §2 '0 if none').
        # R-CT-01 false (0<3), R-CT-02 false (0<2) -> default APPROVE NONE. 50000-50 = 49950 (PS §10.1).
        d(card(2, "23:00:00", "A-201", C1, "K-1", 50), 200, money("APPROVE", ["NONE"], [], 49950, F(0, 0)),
          "No earlier card payments: counts 0, no rule matches, default APPROVE; 50000-50=49950."),
        # seq 3: earlier K-1 charge at 23:00 lies in [22:56,23:01] -> cnt 1; amount 50<=100 -> small 1. No match.
        d(card(3, "23:01:00", "A-201", C1, "K-1", 80), 200, money("APPROVE", ["NONE"], [], 49870, F(1, 1)),
          "One earlier charge in window (cnt 1, small 1); no rule matches; 49950-80=49870."),
        # seq 4: earlier charges 23:00, 23:01 -> cnt 2, small 2. R-CT-01 needs cnt>=3 -> false.
        # R-CT-02: 2>=2 -> HOLD CARD_TESTING (stop false; no rules left). Capacity 5, hour 23 used 0 -> HOLD stands,
        # reserves 60: 49870-60 = 49810 (PS §10.1, §10.3).
        d(card(4, "23:02:00", "A-201", C1, "K-1", 60), 200,
          money("HOLD", ["CARD_TESTING"], ["R-CT-02"], 49810, F(2, 2)),
          "cnt 2 -> R-CT-02 HOLD; capacity available; hold reserves 60 -> 49810."),
        # seq 5: earlier 23:00, 23:01, 23:02 (held events are still history, RL §1.6.1) in [22:58,23:03] -> cnt 3;
        # all three <=100 in [22:53,23:03] -> small 3; amount 5000>1000.
        # R-CT-01 matches -> DECLINE CARD_TESTING, freeze, stop. Final DECLINE + freeze rule -> FREEZE action (PS §10.2 step 6).
        # DECLINE changes no money: 49810.
        d(card(5, "23:03:00", "A-201", C1, "K-1", 5000), 200,
          money("DECLINE", ["CARD_TESTING"], ["R-CT-01"], 49810, F(3, 3),
                actions=[{"type": "FREEZE", "account_id": "A-201"}]),
          "cnt 3, small 3, amount>1000 -> R-CT-01 DECLINE with freeze, stops; balance unchanged."),
        # seq 6: A-201 frozen -> step 2 DECLINE ACCOUNT_FROZEN, matched [], actions [], no rules (PS §10.2, §10.5).
        d(card(6, "23:04:00", "A-201", C1, "K-1", 40), 200,
          money("DECLINE", ["ACCOUNT_FROZEN"], [], 49810, {}),
          "Account frozen at seq 5 -> pipeline step 2 decline."),
        # seq 7: money in is credited even into a frozen account (PS §10.1): 49810+10000 = 59810.
        d({"session_id": S, "seq": 7, "type": "SALARY_CREDIT", "ts": ts("23:05:00"), "received_at": ts("23:05:00"),
           "customer": C1, "account_id": "A-201", "amount": 10000, "source": "Byte Corp"}, 200,
          money("APPROVE", ["NONE"], [], 59810, {}),
          "Money-in always credited, even when frozen: 59810."),
        # seq 8: FRAUD verdict on seq 4, an open HOLD -> reservation of 60 released (PS §10.4). Response ACK.
        d({"session_id": S, "seq": 8, "type": "ANALYST_VERDICT", "ts": ts("23:05:30"), "received_at": ts("23:05:30"),
           "ref_seq": 4, "verdict": "FRAUD"}, 200, ACK,
          "Verdict FRAUD on open hold seq 4 releases 60 -> A-201 available 59870; non-money event -> ACK."),
        # seq 9: still frozen -> ACCOUNT_FROZEN. balance_after shows the release: 59810+60 = 59870.
        d(card(9, "23:06:00", "A-201", C1, "K-1", 20), 200,
          money("DECLINE", ["ACCOUNT_FROZEN"], [], 59870, {}),
          "Freeze is permanent (PS §10.5); balance 59870 proves the hold was released."),
        # seq 10: card K-2 on A-202 (balance 1000). Nothing earlier on K-2 -> 0,0. APPROVE: 1000-30 = 970.
        d(card(10, "23:10:00", "A-202", C2, "K-2", 30), 200, money("APPROVE", ["NONE"], [], 970, F(0, 0)),
          "Different card: its own history is empty; APPROVE; 970."),
        d(card(11, "23:14:00", "A-202", C2, "K-2", 30), 200, money("APPROVE", ["NONE"], [], 940, F(1, 1)),
          "One earlier K-2 charge (23:10) in window; no match; 940."),
        # seq 12: amount 2000 > available 940 -> step 3 INSUFFICIENT_FUNDS before any rule (PS §10.2). facts {}.
        d(card(12, "23:15:00", "A-202", C2, "K-2", 2000), 200,
          money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 940, {}),
          "Available 940 < 2000 -> INSUFFICIENT_FUNDS; rules not reached."),
        # seq 13: window [23:10:30, 23:15:30]: 23:10:00 out, 23:14:00 in, 23:15:00 in (declined events are history,
        # RL §1.6.1) -> cnt 2. small_10m window [23:05:30,23:15:30]: 30, 30 small, 2000 not -> 2.
        # R-CT-01 false (2<3); R-CT-02 2>=2 -> HOLD. Capacity hour 23 used 1 of 5 -> HOLD. 940-500 = 440.
        d(card(13, "23:15:30", "A-202", C2, "K-2", 500), 200,
          money("HOLD", ["CARD_TESTING"], ["R-CT-02"], 440, F(2, 2)),
          "Window boundary + declined event still counted: cnt 2 -> HOLD; 440."),
        d({"session_id": S, "seq": 14, "type": "SESSION_END", "ts": ts("23:30:00"), "received_at": ts("23:30:00")},
          200, ACK, "SESSION_END -> ACK."),
    ]
    return {"night": "T-01-card-testing", "path": "main", "waves": [], "deliveries": D}


# =====================================================================================
# NIGHT T-02: mule chain, INTERNAL transfer, HOLD -> FRAUD verdict -> confirmed_fraud
# =====================================================================================
def night_mule():
    S = "T02-MULE"
    CU = {a: cust("C-" + a[2:]) for a in ("A-301", "A-302", "A-303", "A-399")}

    def tr(seq, hms, acc, payee, amount, first_seen=None, rail="NPSB", bank="Eastern Bank"):
        return {"session_id": S, "seq": seq, "type": "TRANSFER", "ts": ts(hms), "received_at": ts(hms),
                "customer": CU[acc], "account_id": acc, "amount": amount, "rail": rail,
                "device_id": "D-" + acc[2:], "geo": "Rajshahi",
                "counterparty": {"account_id": payee, "bank": bank, "name": "Payee " + payee, "first_seen": first_seen},
                "memo": None}

    rules = {"version": "MULE-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-MULE-01", "priority": 10, "enabled": True,
         "text": "If the number of different accounts that sent transfers to this payee in the 15 minutes before "
                 "this one, including this one, is 3 or more, hold it for the analysts as mule activity and keep "
                 "checking the rest."},
        # -> f.senders_15m gte 3 (distinct senders, payee key, current counts)
        {"id": "R-MULE-02", "priority": 5, "enabled": True,
         "text": "Decline it as mule activity and don't check any further rules when the payee has been confirmed "
                 "as a fraudster by the bank's analysts."},
        # -> counterparty.confirmed_fraud eq true, DECLINE MULE_ACTIVITY, stop. Priority 5 -> evaluated first.
        {"id": "R-MULE-03", "priority": 30, "enabled": True,
         "text": "If the number of different accounts that sent transfers to this payee in the 30 minutes before "
                 "this one, counting this one, is at least 4, decline it as mule activity and keep checking the rest."},
        # -> f.cp_senders_30m gte 4
    ]}
    start = {"session_id": S, "seq": 1, "type": "SESSION_START", "ts": ts("22:00:00"), "received_at": ts("22:00:00"),
             "config": {"night_start": ts("22:00:00"), "night_end": ts("04:00:00", "11"),
                        "hold_capacity_per_hour": 2, "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": a, "customer_id": "C-" + a[2:], "balance": b} for a, b in
                                     (("A-301", 100000), ("A-302", 100000), ("A-303", 100000), ("A-399", 5000))],
                        "rules": rules}}

    def F(cf, s15, s30):
        return {"counterparty.confirmed_fraud": cf, "f.senders_15m": s15, "f.cp_senders_30m": s30}

    D = [
        d(start, 200, ACK, "SESSION_START -> ACK."),
        # seq 2: only the current transfer pays X-900 -> distinct senders {A-301} = 1 for both windows (current counts).
        # Order: R-MULE-02 (p5) false, R-MULE-01 1<3, R-MULE-03 1<4 -> default APPROVE. 100000-10000 = 90000.
        d(tr(2, "23:00:00", "A-301", "X-900", 10000), 200, money("APPROVE", ["NONE"], [], 90000, F(False, 1, 1)),
          "First sender to X-900: senders 1; no match; 90000."),
        # seq 3: senders {A-301 (23:00 in [22:50,23:05]), A-302 current} = 2. No match. 90000.
        d(tr(3, "23:05:00", "A-302", "X-900", 10000), 200, money("APPROVE", ["NONE"], [], 90000, F(False, 2, 2)),
          "Two distinct senders; no match; 90000."),
        # seq 4: senders {A-301, A-302, A-303} = 3 -> R-MULE-01 HOLD MULE_ACTIVITY; R-MULE-03 3<4 false.
        # Capacity 2, hour 23 used 0 -> HOLD. Reserve 20000: 80000.
        d(tr(4, "23:08:00", "A-303", "X-900", 20000), 200,
          money("HOLD", ["MULE_ACTIVITY"], ["R-MULE-01"], 80000, F(False, 3, 3)),
          "3 distinct senders -> R-MULE-01 HOLD; 100000-20000 reserved = 80000."),
        # seq 5: INTERNAL transfer A-301 -> A-399 (paid before: first_seen set). Payee A-399 has no earlier
        # transfers -> senders 1. APPROVE debits A-301 (90000-30000=60000) and credits A-399 immediately (PS §10.1):
        # A-399 becomes 5000+30000 = 35000.
        d(tr(5, "23:09:00", "A-301", "A-399", 30000, first_seen="2026-11-01", rail="INTERNAL", bank="Byte City Bank"),
          200, money("APPROVE", ["NONE"], [], 60000, F(False, 1, 1)),
          "INTERNAL approve: A-301 60000, A-399 credited to 35000."),
        # seq 6: A-399 -> X-900 30000. Available 35000 (proves the internal credit) >= 30000.
        # senders_15m window [22:55,23:10]: A-301, A-302, A-303 (held, still history) + A-399 current = 4.
        # cp_senders_30m window [22:40,23:10]: same 4.
        # R-MULE-02 false; R-MULE-01 4>=3 HOLD (continue); R-MULE-03 4>=4 DECLINE (continue).
        # Combination (PLAN A1, spec silent): most severe decision wins -> DECLINE; reasons deduped -> [MULE_ACTIVITY];
        # matched in evaluation order. No freeze. DECLINE -> balance stays 35000.
        d(tr(6, "23:10:00", "A-399", "X-900", 30000), 200,
          money("DECLINE", ["MULE_ACTIVITY"], ["R-MULE-01", "R-MULE-03"], 35000, F(False, 4, 4)),
          "Two rules match; severity policy (A1) -> DECLINE; A-399 still 35000 (internal credit landed)."),
        # seq 7: FRAUD verdict on seq 4 (open HOLD): release 20000 to A-303 -> 100000. Seq 4 is a TRANSFER -> its
        # payee X-900 becomes a confirmed fraudster (PS §10.4). ACK.
        d({"session_id": S, "seq": 7, "type": "ANALYST_VERDICT", "ts": ts("23:12:00"), "received_at": ts("23:12:00"),
           "ref_seq": 4, "verdict": "FRAUD"}, 200, ACK, "Release hold on A-303; X-900 confirmed fraudster; ACK."),
        # seq 8: A-302 -> X-900. confirmed_fraud true -> R-MULE-02 (p5) DECLINE MULE_ACTIVITY, stop -> only R-MULE-02.
        # Facts still list every enabled rule's facts (PS §8.2): senders_15m window [23:05,23:20] (23:05 included):
        # {A-302, A-303, A-399} + current A-302 = 3. cp_senders_30m [22:50,23:20]: {A-301,A-302,A-303,A-399} = 4.
        # No freeze flag. Balance A-302 stays 90000.
        d(tr(8, "23:20:00", "A-302", "X-900", 5000, first_seen="2026-12-10"), 200,
          money("DECLINE", ["MULE_ACTIVITY"], ["R-MULE-02"], 90000, F(True, 3, 4)),
          "confirmed_fraud true -> R-MULE-02 declines and stops; facts of later rules still reported."),
        # seq 9: A-303 -> different payee X-771: confirmed false, senders 1. APPROVE. A-303 had 100000 after release:
        # 100000-1000 = 99000 (proves the FRAUD release).
        d(tr(9, "23:25:00", "A-303", "X-771", 1000, first_seen="2026-01-01"), 200,
          money("APPROVE", ["NONE"], [], 99000, F(False, 1, 1)),
          "Other payee not confirmed; 99000 shows the release."),
        # seq 10: LEGIT verdict on seq 6, which was a DECLINE -> no money effect (PS §10.4). ACK.
        d({"session_id": S, "seq": 10, "type": "ANALYST_VERDICT", "ts": ts("23:26:00"), "received_at": ts("23:26:00"),
           "ref_seq": 6, "verdict": "LEGIT"}, 200, ACK, "Verdict on a non-HOLD event: no effect; ACK."),
        # seq 11: A-399 -> X-771 1000: available still 35000 (the LEGIT on a decline did nothing) -> 34000.
        d(tr(11, "23:27:00", "A-399", "X-771", 1000, first_seen="2026-12-01"), 200,
          money("APPROVE", ["NONE"], [], 34000, F(False, 2, 2)),
          "Senders to X-771: A-303 (23:25) + A-399 = 2; 35000-1000=34000."),
        d({"session_id": S, "seq": 12, "type": "SESSION_END", "ts": ts("23:40:00"), "received_at": ts("23:40:00")},
          200, ACK, "SESSION_END -> ACK."),
    ]
    return {"night": "T-02-mule-chain", "path": "main", "waves": [], "deliveries": D}


# =====================================================================================
# NIGHT T-03: mixed delivery problems + rules update + freeze + funds + capacity + validation
# =====================================================================================
def night_mixed():
    S = "T03-MIX"
    C1, C2 = cust("C-501", avg=20000), cust("C-502", avg=200000)

    def tr(seq, hms, acc, amount, payee="X-100", received=None, **over):
        c = C1 if acc == "A-501" else C2
        ev = {"session_id": S, "seq": seq, "type": "TRANSFER", "ts": ts(hms), "received_at": ts(received or hms),
              "customer": c, "account_id": acc, "amount": amount, "rail": "BEFTN", "device_id": "D-" + acc[2:],
              "geo": "Dhaka", "counterparty": {"account_id": payee, "bank": "City Bank", "name": "Shop",
                                                "first_seen": "2026-06-01"}, "memo": "bazar"}
        ev.update(over)
        return ev

    r1 = {"version": "MIX-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-BIG-01", "priority": 10, "enabled": True,
         "text": "If the amount is more than 10000 Taka, hold it for the analysts with no fraud reason, and keep "
                 "checking the rest."},  # -> event.amount gt 10000 HOLD NONE
    ]}
    r2 = {"version": "MIX-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-BIG-01", "priority": 10, "enabled": True,
         "text": "Hold it for the analysts with no fraud reason and keep checking the rest whenever the amount is "
                 "more than 10000 Taka."},  # same rule, other words
        {"id": "R-DRAIN-02", "priority": 5, "enabled": True,
         "text": "If the amount is at least 90 percent of the customer's average monthly outgoing amount, decline it "
                 "as a dormant reactivation, freeze the account, and don't check any further rules."},
        # -> txn.amount_pct_of_monthly_avg gte 90, DECLINE DORMANT_REACTIVATION freeze stop
    ]}
    start = {"session_id": S, "seq": 1, "type": "SESSION_START", "ts": ts("22:00:00"), "received_at": ts("22:00:00"),
             "config": {"night_start": ts("22:00:00"), "night_end": ts("04:00:00", "11"),
                        "hold_capacity_per_hour": 1, "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-501", "customer_id": "C-501", "balance": 20000},
                                     {"account_id": "A-502", "customer_id": "C-502", "balance": 100000}],
                        "rules": r1}}
    login5 = {"session_id": S, "seq": 5, "type": "LOGIN", "ts": ts("23:04:00"), "received_at": ts("23:04:01"),
              "customer": C2, "device_id": "D-502", "geo": "Dhaka", "success": True}
    PCT = lambda p: {"txn.amount_pct_of_monthly_avg": p}
    D = [
        d(start, 200, ACK, "SESSION_START -> ACK."),
        # seq 2: R-1 reads only event.amount, an event.* fact -> facts {} (PS §8.2). 5000 not > 10000 -> APPROVE. 95000.
        d(tr(2, "23:00:00", "A-502", 5000), 200, money("APPROVE", ["NONE"], [], 95000, {}),
          "Below threshold; only event.* facts read -> facts {}; 95000."),
        # seq 3: 15000 > 10000 -> HOLD NONE. Capacity 1, hour 23 used 0 -> HOLD stands (uses the hour's 1 slot).
        # reason_codes come from the matched rule: ["NONE"]. Reserve: 80000.
        d(tr(3, "23:01:00", "A-502", 15000), 200, money("HOLD", ["NONE"], ["R-BIG-01"], 80000, {}),
          "HOLD with reason NONE; uses the single capacity slot of hour 23; 80000."),
        # duplicate of seq 3 (same payload; only received_at differs, which no step uses) -> exactly the stored answer
        # (PS §6). No second reservation: the next event still sees 80000.
        d(tr(3, "23:01:00", "A-502", 15000, received="23:01:09"), 200,
          money("HOLD", ["NONE"], ["R-BIG-01"], 80000, {}),
          "Duplicate delivery -> same response, no state change."),
        # seq 4: 12000 > 10000 -> rules say HOLD, but hour 23 capacity (1) used -> APPROVE ["HOLD_CAPACITY_EXCEEDED"],
        # matched_rules unchanged (PS §10.2 step 5). APPROVE debits: 80000-12000 = 68000.
        d(tr(4, "23:02:00", "A-502", 12000), 200,
          money("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-BIG-01"], 68000, {}),
          "Capacity exhausted -> HOLD becomes APPROVE with HOLD_CAPACITY_EXCEEDED; 68000."),
        # seq 5 (LOGIN) is lost. seq 6 arrives, waits gap_timeout (1500 ms), seq 5 is given up, seq 6 processed:
        # 1000 -> APPROVE, 67000.
        d(tr(6, "23:06:00", "A-502", 1000), 200, money("APPROVE", ["NONE"], [], 67000, {}),
          "Seq 5 missing: answered after the 1500 ms gap timeout gives it up; 67000."),
        # late copy of seq 5, more than 4 s after its slot was given up -> 409 STALE_SEQ (PS §8.4, §6.2).
        d(login5, 409, {"error": "STALE_SEQ"}, "Late copy of a given-up seq -> STALE_SEQ.", delay_ms=4500),
        # seq 7: RULES_UPDATE -> ACK; new ruleset applies to seq 8+.
        d({"session_id": S, "seq": 7, "type": "RULES_UPDATE", "ts": ts("23:10:00"), "received_at": ts("23:10:00"),
           "rules": r2}, 200, ACK, "RULES_UPDATE compiles -> ACK."),
        # seq 8: A-501 19000. pct = floor(19000*100/20000) = 95 >= 90 -> R-DRAIN-02 (p5, evaluated first) DECLINE
        # DORMANT_REACTIVATION, freeze, stop. (Under MIX-1 this would have been a HOLD: the update changed the answer.)
        # facts: R-BIG-01 reads only event.amount -> just the pct fact. Balance unchanged 20000.
        d(tr(8, "23:15:00", "A-501", 19000), 200,
          money("DECLINE", ["DORMANT_REACTIVATION"], ["R-DRAIN-02"], 20000, PCT(95),
                actions=[{"type": "FREEZE", "account_id": "A-501"}]),
          "New rule: 95% of monthly avg -> DECLINE + FREEZE (was HOLD under the old ruleset)."),
        # seq 9: A-501 frozen -> ACCOUNT_FROZEN at step 2; facts {}.
        d(tr(9, "23:16:00", "A-501", 100), 200, money("DECLINE", ["ACCOUNT_FROZEN"], [], 20000, {}),
          "Frozen account -> ACCOUNT_FROZEN."),
        # seq 10: A-502 70000 > available 67000 -> INSUFFICIENT_FUNDS at step 3.
        d(tr(10, "23:17:00", "A-502", 70000), 200, money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 67000, {}),
          "70000 > 67000 available -> INSUFFICIENT_FUNDS."),
        # seq 11: A-502 9000: pct floor(9000*100/200000) = 4; 9000 not > 10000 -> default APPROVE. 58000.
        d(tr(11, "23:18:00", "A-502", 9000), 200, money("APPROVE", ["NONE"], [], 58000, PCT(4)),
          "pct 4, amount below 10000 -> APPROVE; 58000."),
        # seq 11 again with a different amount -> 409 PAYLOAD_MISMATCH (PS §8.4).
        d(tr(11, "23:18:00", "A-502", 9500), 409, {"error": "PAYLOAD_MISMATCH"}, "Same seq, different payload."),
        # invalid events: each has exactly one problem, gets 400, and does not take seq 12's turn (PS §8.4).
        d(tr(12, "23:19:00", "A-502", -5), 400, {"error": "INVALID_FIELD"}, "Non-positive amount."),
        d(tr(12, "23:19:00", "A-502", 500, rail="SWIFT"), 400, {"error": "INVALID_FIELD"}, "Unknown rail."),
        d(tr(12, "23:19:00", "A-777", 500), 400, {"error": "UNKNOWN_ACCOUNT"}, "account_id not in config.accounts."),
        d({k: v for k, v in tr(12, "23:19:00", "A-502", 500).items() if k != "geo"}, 400, {"error": "MISSING_FIELD"},
          "Required field geo absent."),
        d(dict(tr(12, "23:19:00", "A-502", 500), type="WIRE_OUT"), 400, {"error": "UNKNOWN_TYPE"}, "Unknown type."),
        d(dict(tr(12, "23:19:00", "A-502", 500), session_id="T03-NOPE"), 400, {"error": "UNKNOWN_SESSION"},
          "No SESSION_START for that session."),
        {"raw": "{not json", "status": 400, "body": {"error": "MALFORMED_JSON"}, "wave": "seq", "why": "Bad JSON."},
        # valid seq 12 still gets its turn: SESSION_END -> ACK.
        d({"session_id": S, "seq": 12, "type": "SESSION_END", "ts": ts("23:30:00"), "received_at": ts("23:30:00")},
          200, ACK, "The invalid attempts took no turn; SESSION_END -> ACK."),
    ]
    return {"night": "T-03-mixed", "path": "main", "waves": [], "deliveries": D}


if __name__ == "__main__":
    for name, fn in (("night_t01_card_testing.json", night_card_testing), ("night_t02_mule_chain.json", night_mule),
                     ("night_t03_mixed.json", night_mixed)):
        with open(os.path.join(HERE, name), "w", encoding="utf-8") as f:
            json.dump(fn(), f, indent=1, ensure_ascii=False)
        print("wrote", name)
