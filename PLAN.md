# Night Watch — Analysis & Implementation Plan

Sources (the only source of truth):
- **PS** = `Night_Watch_Problem_Statement.pdf`
- **RL** = `Night_Watch_Rule_Language.pdf`
- **N0** = `Night_Watch_Night_0.json` (night P-03)
- Referenced but **not in the zip**: *Night Watch Participant Guidelines* (PS p.4). Get it before you submit: it covers conduct rules and the submission form.

Build window: 10 Dec, 18:00–22:00 BST. Evaluation: 48 h after that. The service must stay up the whole time (PS §4, §12).

---

## 1. Understanding the problem

We are building **one stateful HTTP service** with `GET /health` and `POST /decide` (PS §5). A grader plays many small simulated "nights" (sessions) against it, several nights at the same time. Each night is a numbered stream of events (`seq = 1..N`). `seq=1` is always `SESSION_START` and `seq=N` is always `SESSION_END` (PS §6). For each event we must reply synchronously, within 8 s, with the one correct response (PS §2, §5.1).

The hard parts (PS §3):
1. **Rules arrive as English.** We compile each rule text into an exact rule tree (condition, outcome, stop) using only the keyword table (RL §2), following the desk's conventions (RL §1.7). The ruleset can be replaced mid-night (`RULES_UPDATE`).
2. **Money is real.** We keep per-account available balances with debits, holds, credits, freezes and analyst verdicts, and must never double-spend during bursts.
3. **Delivery is messy.** Events can arrive out of order, duplicated, late or never. We reorder by `seq`. We wait at most `gap_timeout_ms` (1500 ms) for a missing seq, then give it up. A late copy of a given-up seq gets `409 STALE_SEQ`.
4. **Consequences.** Missed fraud makes the attacker return later in the night. Scoring compares us with a *correct* service, so **applying the official rules exactly scores full Taka marks**. We add no fraud logic of our own (RL §1.7 "Street tip"; PS §11.1).

Grading is per field per response: HTTP status/error code, `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, and **each value inside `facts`** (PS §11). Later answers are graded against *our own* earlier answers, so one mistake does not cascade (PS §11). `explanation` is required on money events but is not scored (PS §8.2).

---

## 2. Requirements checklist (with spec references)

### 2.1 Endpoints & HTTP (PS §5, §5.1, §12)
- [ ] `GET /health` → `200 {"status":"ok"}`; must answer within 90 s of the grader's first call.
- [ ] `POST /decide` accepts every event type and dispatches on `type`.
- [ ] Every valid event → `200` + JSON body. Errors → `400`/`409` + `{"error":"<CODE>"}`. Never any other status (FastAPI's default 422 must be disabled for this route).
- [ ] `422 {"error":"COMPILATION_FAILED"}` is allowed only on `SESSION_START`/`RULES_UPDATE` and is never the expected answer (RL §1.8). Strategy: **avoid it and compile best-effort** (§9 A13).
- [ ] Respond within 8 s, including events we are holding back for reordering. A timeout counts as "no money effect" for the grader, so we must never time out.

### 2.2 Envelope & event types (PS §7.2, §7.3)
| type | fields besides envelope | class |
|---|---|---|
| SESSION_START | config | control |
| SESSION_END | – | control |
| RULES_UPDATE | rules | control |
| ANALYST_VERDICT | ref_seq, verdict | non-money |
| LOGIN | customer, device_id, geo, success | non-money |
| DEVICE_CHANGE | customer, old_device_id, new_device_id | non-money |
| SIM_SWAP | customer | non-money |
| PASSWORD_RESET | customer, device_id, method | non-money |
| BENEFICIARY_ADD | customer, beneficiary | non-money |
| SALARY_CREDIT | customer, account_id, amount, source | **money-in** |
| REMITTANCE_IN | customer, account_id, amount, source_country | **money-in** |
| TRANSFER | customer, account_id, amount, rail, device_id, geo, counterparty, memo? | **money-out** |
| MFS_CASHOUT | customer, account_id, amount, agent_id, geo, memo? | **money-out** |
| CARD_TXN | customer, account_id, amount, card_id, merchant, entry_mode | **money-out** |
| BILL_PAY | customer, account_id, amount, biller_category | **money-out** |

- Envelope fields `session_id`, `seq`, `type`, `ts` and `received_at` are on every event. Timestamps use the format `YYYY-MM-DDTHH:MM:SS+06:00`. `ts` strictly increases with `seq`. `received_at` is never used for logic (PS §7.2).
- Every listed field is required except `memo`, which may be absent or null (PS §7.3).
- Unknown extra fields are ignored (PS §7.2).
- Field types and enums are in PS §7.4–7.7: rail ∈ {NPSB, BEFTN, RTGS, INTERNAL}; entry_mode ∈ {ONLINE, POS}; verdict ∈ {FRAUD, LEGIT}; segment ∈ {STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL}; age_band ∈ {18-25, 26-35, 36-45, 46-59, 60+}; amount is a positive integer; `counterparty.first_seen` is a `YYYY-MM-DD` date or null, and the key is required.
- The customer profile never changes within a night. Each customer owns exactly one account (PS §7.5).

### 2.3 Responses (PS §8)
- [ ] Non-money events → exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- [ ] Money-in → `APPROVE`, `["NONE"]`, `[]`, `[]`, `balance_after` and `explanation`. No rules are evaluated.
- [ ] Money-out → `APPROVE|HOLD|DECLINE`, plus `reason_codes`, `matched_rules` (evaluation order), `actions`, `balance_after`, `facts` and `explanation`.
- [ ] `facts`: every built-in fact and feature that **any enabled rule of the live ruleset** reads, computed for this event, with `null` if missing. Exclude `event.*` facts and names not in the keyword table (PS §8.2). This includes facts of rules that were never evaluated because an earlier rule had `stop`. N0 seq 6 confirms this: R-ATO-02's facts appear although only R-ATO-03 matched.
- [ ] Responses from steps 2 and 3 of the pipeline: `matched_rules: []`, `actions: []`, and `facts` may be `{}`.

### 2.4 Errors (PS §8.4)
| status | code | when |
|---|---|---|
| 400 | MALFORMED_JSON | body not JSON or not an object |
| 400 | MISSING_FIELD | required field absent or `null` |
| 400 | INVALID_FIELD | wrong type or impossible value (non-int or ≤0 amount, unknown enum, bad timestamp, …) |
| 400 | UNKNOWN_TYPE | `type` not in §7.3 |
| 400 | UNKNOWN_SESSION | no SESSION_START seen for `session_id` |
| 400 | UNKNOWN_ACCOUNT | money event `account_id` or INTERNAL `counterparty.account_id` not in `config.accounts` |
| 409 | PAYLOAD_MISMATCH | known seq arrives with a different payload |
| 409 | STALE_SEQ | arrives after the night moved past its seq without it |
| 422 | COMPILATION_FAILED | ruleset could not be compiled |

- A 400 changes no state, is not stored and does **not** take its seq's turn (PS §8.4).
- A 422 **does** take the turn, and duplicates of that event get the same 422 (RL §1.8).
- Each invalid test event has exactly one problem.

### 2.5 Session lifecycle, ordering, idempotency (PS §6, §6.2)
- [ ] State is kept per `session_id`. Nothing carries over between nights (PS §2).
- [ ] SESSION_START is sent alone and the grader waits for its ACK.
- [ ] Process events strictly in `seq` order. Buffer early arrivals. Wait for a missing seq for up to `config.gap_timeout_ms` (1500), then give it up.
- [ ] Out-of-order stagger is at most 100 ms. A late copy of a dropped event arrives at least 4 s after its slot was given up, so it gets STALE_SEQ.
- [ ] Duplicate (same seq, same payload) → byte-for-byte the **first** stored response (status + body), even if the rules have changed since.
- [ ] Rush hour: up to about 30 concurrent requests, several nights in parallel (PS §12).

### 2.6 Ledger (PS §10.1, §10.3–10.5)
- [ ] Opening balances come from `config.accounts`.
- [ ] Available balance = opening + credits − approved debits − open hold reservations.
- [ ] APPROVE (money-out) debits. HOLD reserves. DECLINE changes nothing.
- [ ] Money-in is always credited, even into a frozen account.
- [ ] INTERNAL transfer: APPROVE credits the receiving A- account immediately. HOLD credits it only on a later LEGIT verdict. A HOLD converted to APPROVE at step 5 is an approve and credits immediately.
- [ ] `balance_after` = available balance of `account_id` after the event (money events only).

### 2.7 Decision pipeline (PS §10.2) — exact order
1. Money-in → credit, `APPROVE ["NONE"]`, no rules.
2. Account frozen → `DECLINE ["ACCOUNT_FROZEN"]`.
3. Available < amount → `DECLINE ["INSUFFICIENT_FUNDS"]`.
4. Rule engine (RL §1).
5. HOLD and this hour's capacity is used up → `APPROVE ["HOLD_CAPACITY_EXCEEDED"]`. `matched_rules` is unchanged.
6. Final decision is DECLINE **and** any matched DECLINE rule has freeze → `actions=[FREEZE]` and the account is frozen for the rest of the night.
7. Apply the money effect, set `balance_after` and store the response under its seq.

### 2.8 Hold capacity (PS §10.3)
- [ ] At most `hold_capacity_per_hour` final HOLDs per Dhaka clock hour of the **held event's `ts`** (bucket = date+hour).
- [ ] Converted HOLDs do not consume capacity. Capacity is never returned during that hour.

### 2.9 Analyst verdicts (PS §10.4)
- [ ] If the referenced event's stored decision is HOLD and the hold is still open: FRAUD releases the reservation; LEGIT captures it (final debit) and, on INTERNAL, credits the receiver.
- [ ] Otherwise there is no money effect: not a HOLD, already resolved, never processed, given up, in the future, or not a money event.
- [ ] A FRAUD verdict on a processed TRANSFER (any decision) marks `counterparty.account_id` as a confirmed fraudster for the rest of the night. A repeated verdict does nothing more.
- [ ] The verdict response itself is the plain ACK.

### 2.10 Rule language (RL §1.1–1.5, §1.8)
- [ ] Ruleset = `{version, default{decision,reason}, rules[{id,priority,enabled,text}]}`. Only `text` is English.
- [ ] Compiled rule = `{id, when: condition, then{decision, reason, freeze}, stop}`. Condition kinds: leaf `{fact,op,value}`, `all`, `any`, `not`. Nesting is at most 5 levels.
- [ ] Order: enabled rules only, sorted by `priority` ascending, ties broken by `id` in codepoint order. `stop` takes effect only when the rule matches. No match → `default`.
- [ ] Semantics: empty `all` = true; empty `any` = false; two-valued logic, never raises.
- [ ] Operators:
  - `eq`/`neq`: same JSON type, exact string compare.
  - `gt/gte/lt/lte`: integer fact and integer value, where **bool is not a number**.
  - `in`/`not_in`: array value; an element of a different type never matches.
  - `contains_any`: NFC normalisation and lower-case on both sides; string fact only; empty array → false; an empty-string element matches any string.
  - `is_missing`: true if the fact is missing or null.
- [ ] For every operator except `is_missing`, a missing or null fact, or a type mismatch, makes the leaf **false**. That includes `neq` and `not_in`. A `not` around it then gives true.
- [ ] Unknown keyword → missing fact. It is never computed and never echoed in `facts`.
- [ ] Ruleset in force for an event = the SESSION_START ruleset or the latest RULES_UPDATE before it **in seq order** (RL §1).
- [ ] After a failed SESSION_START there are no rules and the default applies. After a failed RULES_UPDATE the previous ruleset stays (RL §1.8).

### 2.11 Facts & features (RL §1.5, §1.6, §2)
**Built-ins**:
- `account.balance`: available balance before the event; money-out only.
- `txn.hour`: Dhaka hour 0–23; money-out only.
- `txn.geo_is_home`: money-out events that carry a `geo`, i.e. TRANSFER and MFS_CASHOUT.
- `txn.amount_pct_of_monthly_avg` = ⌊amount·100 / max(1, avg_monthly_out)⌋; money-out only.
- `counterparty.is_new`: TRANSFER only.
- `counterparty.first_seen_days`: Dhaka calendar days between `first_seen` and the event's date; TRANSFER only; missing if `first_seen` is null.
- `counterparty.confirmed_fraud`: TRANSFER only; false until confirmed.
- `counterparty.mins_since_beneficiary_add`: latest earlier BENEFICIARY_ADD by the same customer with matching account; floor of minutes; TRANSFER only.

**Feature computation rules (RL §1.6)**:
- History = every valid, non-duplicate, processed event of this night, in seq order, whatever its decision. Lost, invalid and duplicate events are excluded.
- Features see all history, including events from before the RULES_UPDATE whose rule first reads them.
- **Key:** a past event counts only if it has the same key value as the current event. If the current event has no key value, the feature is missing.
- **Window** `[t−W, t]` is inclusive at both ends. "Minutes since" means whole minutes, rounded down.
- Features are computed only for events that reach step 4.

**Feature table** (all 36 concrete keywords once `{N}` is expanded):

| keyword | measure | event types | key | filter | W (min) | current counts | empty value |
|---|---|---|---|---|---|---|---|
| f.agents_90m | distinct agent_id | MFS_CASHOUT | account | – | 90 | **yes** | 0 |
| f.bills_20m | count | BILL_PAY | account | – | 20 | no | 0 |
| f.card_30m | count | CARD_TXN | card | – | 30 | no | 0 |
| f.card_cnt_5m | count | CARD_TXN | card | – | 5 | no | 0 |
| f.card_count_10m | count | CARD_TXN | card | – | 10 | no | 0 |
| f.card_txn_15m | count | CARD_TXN | card | – | 15 | no | 0 |
| f.card_max_120m | max amount | CARD_TXN | card | – | 120 | **yes** | missing |
| f.card_max_30m | max amount | CARD_TXN | card | – | 30 | no | missing |
| f.cash_count_60m | count | MFS_CASHOUT | **customer** | – | 60 | no | 0 |
| f.cash_max_45m | max amount | MFS_CASHOUT | account | – | 45 | no | missing |
| f.cashouts_10m | count | MFS_CASHOUT | account | – | 10 | no | 0 |
| f.cp_senders_30m | distinct account_id | TRANSFER | payee acct | – | 30 | **yes** | 0 |
| f.cust_amt_60m | sum amount | TRANSFER, LOGIN | customer | (logins have no amount and are skipped) | 60 | no | 0 |
| f.dev_big_60m | count | TRANSFER, MFS_CASHOUT | device | amount ≥ 10000 | 60 | no | 0 |
| f.dev_fail_30m | count | LOGIN | device | success == false | 30 | no | 0 |
| f.dev_people_60m | distinct customer.id | LOGIN, TRANSFER | device | – | 60 | no | 0 |
| f.devices_60m | distinct device_id | LOGIN | customer | – | 60 | no | 0 |
| f.failed_25m | count | LOGIN | customer | success == false | 25 | no | 0 |
| f.failed_logins_{20,30,45,60}m | count | LOGIN | customer | success == false | N | no | 0 |
| f.last_memo | last memo | TRANSFER | account | – | ∞ | no | missing |
| f.last_out_memo | last memo | TRANSFER, MFS_CASHOUT | account | – | ∞ | no | missing |
| f.last_reset_method | last method | PASSWORD_RESET | customer | – | ∞ | no | missing |
| f.mins_since_device_change | mins since latest | DEVICE_CHANGE | customer | – | ∞ | no | missing |
| f.mins_since_fail | mins since latest | LOGIN | customer | success == false | ∞ | no | missing |
| f.mins_since_login | mins since latest | LOGIN | customer | success == true | ∞ | no | missing |
| f.mins_since_out | mins since latest | 4 out kinds | account | – | ∞ | no | missing |
| f.mins_since_reset | mins since latest | PASSWORD_RESET | customer | – | ∞ | no | missing |
| f.mins_since_sim_swap | mins since latest | SIM_SWAP | customer | – | ∞ | no | missing |
| f.new_device | last new_device_id | DEVICE_CHANGE | customer | – | ∞ | no | missing |
| f.out_cnt_60m | count | 4 out kinds | account | – | 60 | no | 0 |
| f.out_count_{10,15,20,25,30}m | count | 4 out kinds | account | – | N | no | 0 |
| f.out_new_sum_90m | sum amount | TRANSFER | account | first_seen null/missing | 90 | no | 0 |
| f.out_sum_30m_inc | sum amount | 4 out kinds | account | – | 30 | **yes** | 0 |
| f.out_sum_{15,30,60,90}m | sum amount | 4 out kinds | account | – | N | no | 0 |
| f.payers_60m | distinct account_id | TRANSFER | payee acct | – | 60 | **no** | 0 |
| f.senders_15m | distinct account_id | TRANSFER | payee acct | – | 15 | **yes** | 0 |
| f.senders_to_cp_60m | distinct account_id | TRANSFER | payee acct | – | 60 | **yes** | 0 |
| f.small_card_10m | count | CARD_TXN | card | amount ≤ 100 | 10 | no | 0 |
| f.tr_max_60m | max amount | TRANSFER | account | – | 60 | no | missing |

"4 out kinds" = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY. "Last X … missing if that event has no X" means: take the latest qualifying event, and if its field is absent or null the feature is missing. Do not fall back to an older event.

Note the pairs that differ **only** by "current counts": `f.payers_60m` vs `f.senders_to_cp_60m`, and `f.out_sum_30m` vs `f.out_sum_30m_inc`. The parser must detect "including this one" wording.

### 2.12 Scoring & submission (PS §11, §13)
- Marks: Facts & features 18, Rule engine 14, Concurrency 12, Out-of-order 12, Consequences (Taka) 12, Ledger 10, Idempotency 9, Validation 7, Isolation 6.
- Submit before 22:00: base URL, GitHub repo, and the explanation video (which is used only for tie-breaks).

---

## 3. Scoring-wise implementation priorities

| # | Work item | Dimensions it feeds | Why first |
|---|---|---|---|
| P0 | Deploy a skeleton (`/health`, `/decide` → ACK) to the final host | all (uptime) | A server that is down fails every check. Hosting surprises (sleeping free tiers) must be found early. |
| P0 | Sequencer (reorder, gap timeout, dedupe, stale) + per-session state | OOO 12, Idempotency 9, Concurrency 12, Isolation 6 | 39 marks depend on this one component, and it is mechanical and testable. |
| P0 | Ledger + pipeline steps 1–7 + verdicts + capacity + freeze | Ledger 10, Concurrency, Taka 12 | Deterministic and fully specified. |
| P1 | Rule evaluator + all built-ins + all 36 features (on hand-written compiled JSON) | Facts 18, Rule engine 14 | Exactly specified and highly testable. Each fact value is its own check, so this has the largest check count. |
| P1 | Validation and error codes | Validation 7 | Table-driven and quick. |
| P2 | **English → rule compiler** | multiplies Facts, Rule engine, Taka | Highest risk. A wrong parse costs checks on every event it touches. We build it incrementally against a large paraphrase corpus. |
| P3 | Explanation text, logging, optional LLM fallback | – | Not scored. |

The compiler is P2 in build order only because P0/P1 are cheap and certain. In time spent it gets the **largest single block**, since nearly 44 marks (Facts + Rule engine + Taka) flow through it.

---

## 4. Proposed architecture

**Single process, single asyncio event loop, in-memory state.** Python 3.11+, FastAPI, Uvicorn with `--workers 1`. Multiple workers would split the session state across processes. No DB, Redis or broker: nights are small, the grader runs the service for 48 h, and per-night state is a few KB.

Because all session mutation runs **synchronously inside one event-loop task with no `await` in the critical section**, there are no data races and no deadlocks by construction. Concurrency control reduces to *ordering* (the sequencer), not locking.

```
HTTP (FastAPI, raw body)                           ┌──────────────────────────┐
  POST /decide ─► parse JSON ─► validate (static) ─►│ SessionRegistry          │
                                                    │  session_id → Night      │
                                                    └────────────┬─────────────┘
                                                                 ▼
                     ┌────────────────────── Night (per session) ───────────────────────┐
                     │ Sequencer: next_seq, pending{seq→Slot}, results{seq→Resp},        │
                     │            given_up{}, gap timer                                  │
                     │   └─ drain(): while next_seq ready → Processor.process(event)    │
                     │ State: Ledger(accounts, holds, frozen), History(list of events),  │
                     │        HoldCapacity(bucket→count), FraudPayees, live Ruleset      │
                     └──────────────────────────────┬────────────────────────────────────┘
                                                    ▼
             Processor: control events │ non-money ACK │ money pipeline (steps 1-7) │ verdicts
                                                    ▼
             RuleEngine: FactResolver(event, state) ─► Evaluator(compiled rules)
                         ├─ builtins.py   ├─ features.py (spec-table driven)
                                                    ▲
             RuleCompiler (pure function text → CompiledRule, LRU-cached by text)
               normalize → outcome extractor → structure parser → leaf resolver
               (→ optional LLM fallback, validated against keyword whitelist)
```

Key design decisions:
- **Raw-body handling**: the `/decide` handler reads `await request.body()` and calls `json.loads` itself, so it fully controls 400 codes. It does not use Pydantic request models, because FastAPI would emit 422 and Pydantic's lax mode coerces `"15000"` → `15000` and `True` → `1`. Validation is hand-written and table-driven with strict `type(x) is int` checks.
- **Static vs stateful validation**: static checks (JSON, fields, types, enums, timestamps) need no session. Stateful checks (UNKNOWN_SESSION, UNKNOWN_ACCOUNT, PAYLOAD_MISMATCH, STALE_SEQ) need the session. Every check runs **before** the event enters the sequencer, so a 400 never takes a turn.
- **Compile on arrival, apply at its turn**: a RULES_UPDATE is compiled as soon as it arrives, outside the ordering wait, and becomes live when its seq is processed. Compilation is a pure function of the text, so results can be cached across sessions without leaking state.
- **History** is an append-only list of normalised event records per night. Features scan it linearly; nights are small, so this costs microseconds. A per-key index is optional later.
- **Feature engine is data-driven**: one spec table (measure, types, key, filter, window, include_current, empty) drives one generic function. This avoids 36 bespoke functions and the bugs they would carry.
- **Integers only**: amounts and balances are Python ints, which have arbitrary precision (RL §1.4 says numbers may exceed 32 bits). No floats anywhere.
- **Time**: parse `ts` into a timezone-aware datetime and convert to Asia/Dhaka (fixed +06:00, no DST). Use `zoneinfo`, or a fixed offset so there is no tzdata dependency on slim images.

---

## 5. Proposed directory structure

```
nightwatch/
├─ app/
│  ├─ main.py                 # FastAPI app, /health, /decide (raw body), exception → status mapping
│  ├─ errors.py               # ApiError(status, code); COMPILATION_FAILED
│  ├─ timeutil.py             # strict ts/date parsing, dhaka_hour, dhaka_date, floor_minutes
│  ├─ validation.py           # per-type field tables, strict type/enum checks → 400 codes
│  ├─ canonical.py            # canonical payload for dedupe comparison
│  ├─ session/
│  │  ├─ registry.py          # session_id → Night; LRU eviction of finished nights
│  │  ├─ sequencer.py         # ordering, futures, gap timer, give-up, dedupe, stale
│  │  └─ night.py             # Night state container (config, ledger, history, rules, caps)
│  ├─ bank/
│  │  ├─ ledger.py            # balances, holds (open/released/captured), freeze, internal credit
│  │  ├─ pipeline.py          # steps 1–7 for money events
│  │  └─ verdicts.py          # ANALYST_VERDICT effects, fraud-payee registry
│  ├─ rules/
│  │  ├─ model.py             # CompiledRule, Condition dataclasses (+ to_json for debugging)
│  │  ├─ keywords.py          # keyword registry: event fields, built-ins, feature names
│  │  ├─ evaluator.py         # operator semantics, ordering, stop, decision combination
│  │  ├─ builtins.py          # account.*, txn.*, counterparty.*
│  │  ├─ features.py          # FEATURE_SPECS table + generic compute
│  │  └─ compiler/
│  │     ├─ __init__.py       # compile_ruleset(): cache, best-effort, never raises
│  │     ├─ normalize.py      # quotes, whitespace, placeholders for "quoted" literals
│  │     ├─ outcome.py        # decision / reason / freeze / stop extraction
│  │     ├─ structure.py      # grouping grammar → all/any/not tree of leaf phrases
│  │     ├─ leaves.py         # leaf phrase → (fact, op, value)
│  │     ├─ feature_sig.py    # phrase → feature signature → keyword (or UNKNOWN)
│  │     ├─ validate.py       # whitelist check of compiled output
│  │     └─ llm_fallback.py   # optional; disabled unless NW_LLM_* env vars present
│  └─ explain.py              # explanation string
├─ tests/
│  ├─ unit/ (test_validation, test_sequencer, test_ledger, test_pipeline, test_verdicts,
│  │         test_capacity, test_operators, test_builtins, test_features, test_compiler)
│  ├─ corpus/rule_texts.jsonl # {text, expected compiled rule} — paraphrase corpus
│  ├─ replay/test_night0.py   # end-to-end replay of N0 incl. ooo wave
│  └─ synthetic/              # generated nights: rush, gaps, dupes, stale, isolation
├─ tools/
│  ├─ replay.py               # replay a night JSON against any base URL (local or deployed)
│  └─ compile_cli.py          # print compiled JSON for a rule text (debug the parser)
├─ requirements.txt           # fastapi, uvicorn[standard], pytest, httpx
├─ Dockerfile / Procfile
└─ README.md
```

---

## 6. Event processing flow

```
POST /decide
 1. body → json.loads; failure or non-object        → 400 MALFORMED_JSON
 2. envelope: session_id, seq, type, ts, received_at
      absent/null                                    → 400 MISSING_FIELD
      wrong type / bad ts / seq<1                    → 400 INVALID_FIELD
    type not in the 14 types                         → 400 UNKNOWN_TYPE
 3. type-specific required fields, nested blocks, enums, amount>0 int
                                                     → 400 MISSING_FIELD / INVALID_FIELD
 4. session lookup (unless SESSION_START)            → 400 UNKNOWN_SESSION
 5. money event: account_id ∉ accounts; INTERNAL counterparty ∉ accounts
                                                     → 400 UNKNOWN_ACCOUNT
 6. idempotency (per night):
      seq already has a stored result:  same canonical payload → replay stored status+body
                                        different              → 409 PAYLOAD_MISMATCH
      seq currently pending:            same → await the same future; different → 409
      seq < next_seq and given up                    → 409 STALE_SEQ
 7. (RULES_UPDATE) compile now, outside the turn; result attached to the slot
 8. enqueue Slot(seq, event, future); drain(); if still blocked, arm the gap timer
 9. await future (safety cap ≈ 7 s) → return stored (status, body)

drain(): while next_seq in pending: process(slot) synchronously; results[seq]=resp;
         history.append(event) if status 200; resolve future; next_seq += 1
gap timer: fires gap_timeout_ms after the frontier became blocked with something pending →
         give up every seq in [next_seq, min(pending)) → drain() → re-arm if still blocked

process(event):
  SESSION_START   → (handled at creation) ACK, or 422 if compile failed (night still exists, no rules)
  RULES_UPDATE    → install compiled ruleset → ACK (or 422, keeping the previous one)
  SESSION_END     → ACK (mark ended; keep results for late duplicates)
  ANALYST_VERDICT → verdict effects (§2.9) → ACK
  other non-money → ACK
  money-in        → credit → APPROVE ["NONE"], balance_after
  money-out       → frozen? → funds? → facts+rules → capacity → freeze → apply → store
```

SESSION_START creation: if the session is unknown and seq == 1, create the Night and process it immediately (`next_seq = 2`). A duplicate SESSION_START is handled by step 6.

---

## 7. Phased implementation roadmap (fits the 4-hour window)

| Slot | Phase | Deliverable | Exit test |
|---|---|---|---|
| T+0:00–0:25 | 0. Skeleton + deploy | FastAPI app, `/health`, `/decide` echo-ACK, Dockerfile; deployed to the chosen always-on host; repo pushed | `curl` on the public URL |
| T+0:25–1:00 | 1. Core night | validation tables, registry, sequencer (dedupe, ooo, gap, stale), ACK paths | sequencer + validation unit tests |
| T+1:00–1:30 | 2. Bank | ledger, pipeline 1–7, capacity, freeze, verdicts, INTERNAL credits | ledger/pipeline tests |
| T+1:30–2:00 | 3. Rule engine | evaluator, builtins, feature spec table (all 36), facts collection | operator/feature tests; N0 replay with hand-compiled rules |
| T+2:00–3:15 | 4. Compiler | outcome extractor → leaf resolver → structure parser; corpus-driven iteration | corpus pass rate; N0 replay end-to-end from English |
| T+3:15–3:40 | 5. Hardening | synthetic nights (rush, gaps, dupes, isolation), load burst on the deployed URL, safety timeouts | replay tool against prod |
| T+3:40–3:55 | 6. Ship | final deploy, uptime pinger on `/health`, README, submission form | form submitted before 22:00 |

Redeploy after every phase: there is no penalty, and the last good build is always live.

---

## 8. Testing strategy

1. **Unit — operators (RL §1.4)**: every op × {match, no-match, missing, null, wrong type, bool-vs-int, empty list, NFC/case in contains_any, empty-string element, big ints, negative numbers}. Also `not` over a missing leaf → true, and `neq` on missing → false.
2. **Unit — built-ins**: balance after holds and credits; hour at 23:59:59 / 00:00:00 across midnight; geo_is_home exact case; pct floor with avg 0; first_seen_days across midnight in Dhaka; confirmed_fraud before and after a verdict; mins_since_beneficiary_add with multiple adds (latest wins).
3. **Unit — features**: for each spec, check window boundaries exactly at t−W (counts) and at t−W−1s (excluded); include-current vs not; key missing on the current event → missing; past events lacking the key are ignored; distinct counting across types; "last X" whose latest event lacks the field → missing; history includes declined, frozen-declined and insufficient-funds events; history excludes given-up, invalid and duplicate events.
4. **Unit — compiler**: a corpus of ≥150 rule texts with expected compiled JSON. Sources: the N0 texts; for every keyword, two or three hand-written paraphrases following RL §1.7; and grouping variants (both/either/all of these/any one of these/N things/it is not the case that/empty lists/nested to depth 5). Paraphrases can be produced offline with an assistant during the build; they are only test data. The pass criterion is **semantic equality** of the compiled tree (order-insensitive inside all/any).
5. **Rule evaluation**: priority and id tie-break (codepoint: `"R-10" < "R-9"`), disabled rules skipped and their facts not emitted, stop on match only, default when nothing matches, multi-match combination, facts set = union over enabled rules minus `event.*` and unknown names.
6. **Ledger consistency**: invariant that sum(balances) + open holds + external outflows = opening + inflows; HOLD → FRAUD/LEGIT; double verdicts; verdict on a non-HOLD, a future seq, a given-up seq; INTERNAL approve/hold/legit credit; frozen account still receives credits; capacity per hour, conversion does not consume, resolution does not return capacity.
7. **Concurrency**: 30 concurrent `httpx.AsyncClient` posts to one account with shuffled arrival and 0–100 ms stagger → balances and decisions identical to sequential processing; several nights in parallel.
8. **Out-of-order / gaps**: wave [4,3]; missing seq given up after 1.5 s; consecutive missing seqs; late copy after give-up → STALE_SEQ; duplicates of a pending seq share one result; every request answered in < 8 s even with 3 separate gaps.
9. **Idempotency**: duplicate after a RULES_UPDATE returns the old body; mismatch → 409; duplicate of a 422 → 422; duplicate of a 400 is re-validated, not replayed.
10. **Validation**: one test per error code per event type: missing nested field, null required field, bool amount, float amount, zero/negative amount, bad enum, bad timestamp, unknown type, unknown session, unknown account, INTERNAL unknown counterparty, non-object JSON. Also check that a 400 takes no turn.
11. **Isolation**: two nights with the same account IDs and different balances, run interleaved.
12. **End-to-end**: `tools/replay.py` replays N0 exactly, honouring its wave order, and diffs every graded field. It runs locally and against the deployed URL.
13. **Three hand-worked nights** in the N0 format (`tests/nights/build_nights.py` → `night_t0*.json`), every expected answer explained in a comment:
    - T-01 card testing: `f.card_cnt_5m`, `f.small_card_10m`, HOLD → DECLINE + FREEZE → ACCOUNT_FROZEN, FRAUD release, window boundary, INSUFFICIENT_FUNDS.
    - T-02 mule chain: `f.senders_15m`, `f.cp_senders_30m`, an INTERNAL credit, HOLD → FRAUD verdict → `counterparty.confirmed_fraud`.
    - T-03 mixed: duplicate, lost seq with gap timeout, late STALE_SEQ, RULES_UPDATE changing an answer, freeze, insufficient funds, capacity exceeded, PAYLOAD_MISMATCH and every 400 code.
14. **Synthetic nights**: a small generator (scripted scenarios, not random) for ATO, mule fan-in, card testing, dormant, holds over capacity, freezes, INTERNAL chains. Each scenario's expected answers are derived by hand from the spec.

---

## 9. Ambiguities in the official specification (and proposed resolution)

| # | Ambiguity | Our default | Risk |
|---|---|---|---|
| A1 | **How several matched non-stop rules combine** into one decision. The spec only says `matched_rules` are listed in evaluation order, that "reason codes … order matters", and that step 6 checks "*any* matched DECLINE rule". | Final decision = most severe among the matched rules (DECLINE > HOLD > APPROVE). `reason_codes` = reasons of the matched rules in evaluation order, deduplicated, with NONE dropped if any other reason is present. The policy is isolated in one function so it can be flipped quickly. | **High** |
| A2 | When the gap timer starts, and whether consecutive missing seqs each wait 1500 ms | The timer starts when the frontier becomes blocked with ≥1 buffered event. On expiry, give up every missing seq below the lowest buffered seq, then re-arm for the next gap. | Medium |
| A3 | Whether duplicates may differ in `received_at` (it "has no order") or in ignored unknown fields | Compare a canonical payload **excluding `received_at`**. Unknown fields are included. | Medium |
| A4 | Timestamp strictness (other offsets, `Z`, fractional seconds) | Accept only `YYYY-MM-DDTHH:MM:SS±HH:MM` with a valid calendar date; anything else → INVALID_FIELD. | Low–Med |
| A5 | Integer-valued floats (`15000.0`) for amount/seq | INVALID_FIELD (strict "integer"). | Low |
| A6 | `account_id` that exists but belongs to another customer | Not an error code in the spec; accept. | Low |
| A7 | FRAUD verdict on a transfer whose hold was already resolved by LEGIT | Still mark the payee ("whatever you decided"). No money effect. | Low |
| A8 | Verdict whose ref_seq is not processed yet (future or pending) | No effect, including no payee marking. The verdict is processed at its own turn, so "future" means ref_seq > verdict seq. | Low |
| A9 | Duplicate SESSION_START or a SESSION_START with seq ≠ 1 | Duplicate → replay or 409. seq ≠ 1 → INVALID_FIELD. | Low |
| A10 | Phrase "it's a transfer to a payee never paid before" | N0 compiles this to `counterparty.is_new eq true` only. An extra `event.type eq TRANSFER` leaf would be harmless because is_new is transfer-only and `event.*` facts are not echoed. | Low |
| A11 | `facts` on money-in and step-2/3 responses | Send `{}`. | None |
| A12 | Events after SESSION_END, and memory retention | Keep finished nights (LRU, e.g. 50k nights) so late duplicates still replay. | Low |
| A13 | When to answer 422 | Never deliberately. Unparseable rules are compiled best-effort, and a rule that cannot be understood at all becomes a never-matching rule. A 422 always loses the ACK check and gains nothing. | Medium |
| A14 | Hold-capacity bucket | (Dhaka date, hour) of the held event's `ts`, not of processing time. | Low |
| A15 | Default ruleset decision HOLD/DECLINE | Default HOLD goes through capacity (step 5). Default DECLINE never freezes, because there is no matched rule. | Low |
| A16 | The *Participant Guidelines* document is missing from the bundle | Obtain it; it may constrain AI/API use or the repo. | Unknown |

---

## 10. Technical risks & mitigations

| Risk | Mitigation |
|---|---|
| **Rule compiler misreads paraphrases** (largest score risk) | Signature-based feature resolution: extract measure, event kinds, key, window, filter and include-current, then pick the unique matching keyword. This is robust to wording because RL §1.7 guarantees "exactly one keyword fits". Add a large paraphrase corpus, a compile CLI for debugging, an optional LLM fallback whose output is whitelisted, and a never-crash policy. |
| Unknown or undefined concepts ("risk score", "failed logins in 15 minutes") | The resolver returns an UNKNOWN fact, which evaluates as missing, is never computed and is omitted from `facts`. It must **not** trigger a 422. |
| Python `True == 1`, `isinstance(True, int)` | Use `type(v) is int` / `type(v) is bool` in both validator and evaluator, plus a typed-equality helper for eq/in. |
| FastAPI auto-422, Pydantic coercion | Raw body and hand validation. A catch-all exception handler returns a safe 200 or 400, never a 500 (a 500 fails every check on that event). |
| Multi-worker or restart loses in-memory state | Run exactly 1 worker. Use an **always-on host** (no sleep-on-idle): a cold start mid-evaluation exceeds 8 s and wipes live nights. Add an external uptime pinger every 5 min. Optional: append-only event log per night for crash replay (only if time allows). |
| Requests stuck waiting beyond 8 s | Gap timer plus a hard per-request safety cap of about 7 s that forces a give-up of blocking seqs. Compilation runs before waiting. |
| Window and rounding errors | A single helper module; `[t−W, t]` inclusive; floor division on integer seconds; boundary tests. |
| Rule update racing with in-flight transactions | Rulesets switch only when the RULES_UPDATE's seq is processed in order, so earlier seqs always see the old rules even if they arrive later. |
| Duplicate arrives while the original is still pending | The slot holds a shared future, so both requests return the same response. |
| Double-debit and inconsistent holds | One synchronous critical section per event. Holds are stored as records keyed by seq with status open/released/captured, and transitions are idempotent. |
| Session state leakage | All mutable state lives on the Night object. The compiler cache holds only immutable compiled trees keyed by text. |
| External LLM failure or latency | Fallback is optional with a hard 4 s timeout; on failure we keep the deterministic best-effort result. No API key in the repo; env vars only. |
| Time pressure | Deploy at T+0:25 and redeploy after each phase; the compiler gets the largest timebox; the explanation stays a simple template. |

---

## 11. Natural-language compiler design (detail)

The conventions in RL §1.7 make a deterministic parser feasible:
- numbers are always digits;
- open values are always in double quotes;
- boundaries use a closed phrase set (`or more` / `at least` / `or less` / `no more than` / `more than` / `less than`);
- negation is always "it is not the case that…" or "is not equal to" / "is something other than", and "unless" is never used;
- lists are always "is one of" / "is none of" / "contains any of these, ignoring case";
- grouping is always explicit: "both…and", "either…or", "all of these:", "any one of these:", "N things:";
- outcome words are fixed.

Pipeline:
1. **Normalise**: map curly quotes and apostrophes to straight ones, collapse whitespace, and replace every `"…"` literal with a placeholder `⟦Qn⟧` so commas and words inside literals cannot break parsing.
2. **Outcome extraction**:
   - Decision: `approve|hold|decline` as a verb on "it".
   - Reason: one of the 6 fixed phrases.
   - Freeze: "freeze the account".
   - Stop: "don't/do not check any further rules" → true; "keep checking the rest" → false.
   - Remove those clauses and the connective frames ("If …, then …", "… when …", "Once that matches, …") to isolate the condition text.
3. **Structure parsing** (recursive descent over clause text):
   - `both A and B`, `either A or B`;
   - `all of these: A, B, and C` and `any one of these: A, B, or C`;
   - `N things (come together)?: …` and `on top of both of those`;
   - `it is not the case that X`;
   - a top-level comma/"and" list → `all`.
   - "Either" binds the nearest following `or`-separated list.
   - Empty-group sentences ("all of an empty list of conditions…, which is always true") produce `{"all":[]}` and `{"any":[]}`.
4. **Leaf resolution**: split each leaf phrase into *subject* + *comparator* + *value*.
   - Comparator lexicon: gte, lte, gt, lt, eq ("is", "equals", "is exactly"), neq, in, not_in, contains_any, is_missing.
   - Value: int digits (signed), `⟦Qn⟧` string, `true/false/null`, "the number N", "the string ⟦Qn⟧", lists, and enum words. Examples: "sent by RTGS" → rail=RTGS; "elderly customers" → segment=ELDERLY; "aged 60 or more" → age_band="60+" (an enum, **not** gte); "online" / "at a point of sale" → entry_mode.
   - Subject → keyword: an **event-field lexicon** ("the amount", "the memo", "the payee's bank", "the merchant's country", …), a **built-in lexicon** ("the balance", "the hour", "made from their home city", "percent of their monthly average", "a payee they have never paid before", "first paid this payee N days ago", "confirmed as a fraudster", "minutes since they added this payee as a beneficiary"), and a **feature signature extractor** that reads measure, kinds, key, N, filter and current-counts, then looks the signature up in the table from §2.11.
   - Phrases that express the subject and comparator in one clause (e.g. "SIM was swapped 60 minutes ago or less", "has failed to log in 2 or more times in the 45 minutes before") are handled by verb-form patterns per feature family.
   - A signature with no table match (for example, an undefined window) → UNKNOWN fact.
5. **Validate** the compiled tree:
   - only known ops;
   - value types allowed for the op;
   - decision and reason enums;
   - freeze only on DECLINE;
   - depth ≤ 5.
6. **Fallback chain**: if the deterministic result has unresolved fragments and an LLM key is configured, call the LLM with the keyword table + RL §1.7 + few-shot examples. Require JSON output and validate it the same way. Otherwise keep the best-effort result, compiling an unresolved leaf as UNKNOWN.
7. **Cache** by `sha256(text)`. The compiler is pure, so caching is safe across sessions.

The LLM never sees transactions and never decides outcomes. It only translates rule text, and its output is whitelisted and then executed deterministically.

---

## 12. Open decisions for you

1. **Hosting** (needs to be always-on for 48 h, one instance, no sleep). Candidates: Railway, Fly.io with `min_machines_running=1`, Koyeb, a small VPS, or a partner host (Poridhi.io / GOTMYHOST, if they provide credits). Render's free tier sleeps and is **not** recommended.
2. **A1 combination policy**: accept the default (severity-max, deduped reasons, NONE dropped when others exist)?
3. **LLM fallback**: skip entirely (deterministic only), or wire the optional hook in case you obtain a key later?
4. Please locate the **Participant Guidelines** document.
