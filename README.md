# Night Watch — Real-Time Banking Fraud Rule Engine

**BYTE CITY AI Hackathon · RUET CSE Fest 2K27 · Mission 01**

A stateful banking fraud-prevention backend that translates natural-language risk policies into executable rules and applies them to a stream of simulated banking events.

- **Live API:** https://ruet-hackathon-7w9j.onrender.com
- **Health check:** https://ruet-hackathon-7w9j.onrender.com/health
- **Interactive API documentation:** https://ruet-hackathon-7w9j.onrender.com/docs (if enabled)
- **Repository:** https://github.com/mrbruce778/ruet-hackathon

> **Verification note:** The service was reported live by Render. The architecture, behavior and expected test results below describe the intended solution and official contract. This README was prepared from the competition documents and development discussion, not an inspection of the final private source repository. Verify the actual database, entry point, compiler configuration, Puku integration and test results before making implementation-specific claims.

## Table of contents

- [Problem overview](#problem-overview)
- [Solution and architecture](#solution-and-architecture)
- [Natural-language rule compilation](#natural-language-rule-compilation)
- [Historical features and state](#historical-features-and-state)
- [Banking decision pipeline](#banking-decision-pipeline)
- [Reliability and concurrency](#reliability-and-concurrency)
- [API reference](#api-reference)
- [Getting started](#getting-started)
- [Testing and demonstration](#testing-and-demonstration)
- [Deployment on Render](#deployment-on-render)
- [Evaluation criteria](#evaluation-criteria)
- [Security and limitations](#security-and-limitations)
- [AI assistance and references](#ai-assistance-and-references)

## Problem overview

Byte City Bank faces simulated account takeovers, mule activity, social engineering scams, card testing and dormant-account reactivation. Its risk desk sends fraud-prevention rules in English and can replace them during a banking session. Events may arrive concurrently, repeatedly, late or out of order.

Night Watch is a backend service that receives these events, keeps independent state for each simulated night, interprets the live policies and returns synchronous decisions. The objective is to enforce the supplied rules precisely while preserving financial consistency. This is not a trained fraud classifier or a complete banking application. All banking data is synthetic and supplied by the competition grader; no external training dataset, real payment network or frontend is required.

## Solution and architecture

The central design is to separate language interpretation from transaction execution. Rules can change at runtime without modifying the Python code or redeploying the application.

```mermaid
flowchart TD
    A[Bank event stream / grader] --> B[FastAPI: POST /decide]
    B --> C[Validation and session routing]
    C --> D[Idempotency and sequence coordination]
    D --> E{Event type}
    E -->|SESSION_START or RULES_UPDATE| F[Rule compiler]
    F --> G[Validated structured rules]
    E -->|Money event| H[Banking decision pipeline]
    E -->|Other event| I[History and state updates]
    G --> J[(Session state and active ruleset)]
    J --> H
    H --> K[Feature extraction and deterministic rule evaluation]
    K --> L[Ledger, holds and freeze effects]
    L --> J
    I --> J
    J --> M[Store original response]
    M --> N[JSON response]
```

### Technology and components

| Component | Technology / design |
| --- | --- |
| HTTP API | Python, FastAPI |
| Application server | Uvicorn |
| Rules | English-to-structured-rule compiler and deterministic evaluator |
| State layer | Session-scoped accounts, event history, rules, holds and cached responses; storage implementation is code-dependent |
| Optional AI integration | Puku Agent SDK via a Node.js bridge, if present and configured in the deployed code |
| Tests | Official Night 0 replay, Postman and Python/Pytest where provided |
| Source control | Git and GitHub |
| Hosting | Render public HTTPS web service |

The component names above are logical responsibilities rather than verified filenames.

## Natural-language rule compilation

The grader supplies an initial ruleset in `SESSION_START` and complete replacements in `RULES_UPDATE`. Each rule includes an ID, priority, enabled flag and English text. Its condition, decision, reason, freeze behavior and stop behavior must be derived from the text, not from the rule ID.

For example, a rule requiring at least two failed logins in the preceding 45 minutes and a SIM swap no more than 60 minutes earlier can be represented as:

```json
{
  "id": "R-ATO-03",
  "when": {
    "all": [
      { "fact": "f.failed_logins_45m", "op": "gte", "value": 2 },
      { "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 }
    ]
  },
  "then": {
    "decision": "HOLD",
    "reason": "ACCOUNT_TAKEOVER",
    "freeze": false
  },
  "stop": false
}
```

The representation follows the official Rule Language §1. An equivalent internal representation is also acceptable. Priorities and enabled flags are retained from the incoming rule metadata.

### Rule compiler and execution

1. Receive a ruleset and preserve rule metadata.
2. Translate the natural-language condition and outcome into a structured representation using the official keyword table.
3. Check the compiled representation for valid operators, value types and condition structures.
4. Activate the new ruleset after successful compilation.
5. Evaluate enabled rules from lowest priority number to highest; break priority ties by ascending rule ID.
6. Apply the specified matched-rule precedence, stop behavior and default outcome. Return the matching IDs and reason codes in the required order.

Supported logical forms are `all`, `any` and `not`. Comparisons include `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any` and `is_missing`. The evaluator must preserve strict JSON types, handle missing facts without exceptions and apply Unicode NFC normalization plus lowercasing for `contains_any`.

Only the official features are available. Unknown feature names evaluate as missing. No additional risk score or inferred fraud policy should override the supplied rules.

### AI-assisted compilation (Puku integration)

The proposed Puku Agent SDK integration uses structured JSON generation to translate English rules. If enabled in the final application, the compiler should invoke Puku only when receiving rulesets, not on every banking transaction. Financial decisions, feature extraction and balance updates remain deterministic.

A deterministic parser and compilation cache can reduce latency and external service dependence. The exact compiler order, model identifier, SDK version, fallback strategy and timeout must match the checked-in code. Do not assume a model name or claim the integration is active until verified.

Reference SDK: https://github.com/BayajidAlam/puku-agent-sdk

The SDK authentication variable discussed for the integration is `PUKU_AI_API_KEY`. Configure it only if the implementation uses Puku. Never commit the key. Model selection, if implemented, should use the actual supported identifier configured by the project.

If compilation fails, return HTTP 422 with `{"error":"COMPILATION_FAILED"}`. That event consumes its sequence number. After an unsuccessful update, retain the last active ruleset. After an unsuccessful start, the session and accounts still exist and the supplied default decision applies to events reaching the engine.

## Historical features and state

A session represents one independent simulated banking night. State must not leak across sessions.

| Logical state | Purpose |
| --- | --- |
| Accounts | Opening and current available balances, customer ownership |
| Events | Valid, processed event history in sequence order |
| Rulesets | Current compiled policies and default decision |
| Holds | Reserved amounts, reference sequence and resolution status |
| Freezes | Accounts restricted from outgoing payments |
| Analyst information | Verdicts, known fraudulent payees and hourly hold usage |
| Response cache | Original responses and payloads keyed by session and sequence |
| Sequencing state | Next expected sequence, pending events and skipped positions |

These are logical records, not a verified database schema. The underlying implementation may use in-memory state or a database.

The official feature catalog includes customer, account, device, card and counterparty history. Examples:

| Fact | Meaning |
| --- | --- |
| `f.failed_logins_45m` | Earlier failed logins for this customer in the 45-minute window |
| `f.mins_since_sim_swap` | Whole minutes elapsed since the customer's most recent earlier SIM swap |
| `f.out_count_10m` | Earlier outgoing payment events for the account in the 10-minute window |
| `counterparty.is_new` | Whether the transfer's `first_seen` is null |
| `account.balance` | Available balance immediately before a money-out event |
| `txn.hour` | Dhaka-clock hour at event time |
| `counterparty.confirmed_fraud` | Whether analysts have identified this transfer's payee as fraudulent |
| `f.last_memo` | Memo from the account's latest earlier transfer, if present |

Historical calculations use `ts`, not `received_at` or server wall-clock time. Include both endpoints of the specified time windows; exclude the current event unless that particular feature explicitly includes it. Earlier valid events count regardless of their decisions, including declined transactions. Invalid, skipped and duplicate events must not be counted. History remains available after a ruleset change.

## Banking decision pipeline

For each new valid money event, the competition specifies the following order:

1. **Incoming money:** credit salary or remittance and return `APPROVE` without evaluating fraud rules.
2. **Freeze check:** decline outgoing payments from a frozen account.
3. **Funds check:** decline when the requested amount exceeds the available balance.
4. **Rule evaluation:** compute the necessary features and evaluate the active rules.
5. **Hold capacity:** if the hourly analyst limit has been reached, convert a HOLD decision into APPROVE with `HOLD_CAPACITY_EXCEEDED` while preserving matched rule IDs.
6. **Freeze action:** apply a freeze if the final decision is DECLINE and a matched DECLINE rule requests it.
7. **Ledger and response:** apply the financial effect, return the resulting balance and retain the response for duplicates.

| Outcome | Money-out effect |
| --- | --- |
| `APPROVE` | Debit the requested amount |
| `HOLD` | Reserve the amount for analyst review |
| `DECLINE` | Leave available funds unchanged |
| `ACK` | Acknowledge a non-money event; its specific state effects may still apply |

An approved internal transfer credits its receiving bank account. A held internal transfer is credited only after a LEGIT verdict. FRAUD releases an open reservation back to the sender; LEGIT captures it without a second debit. A FRAUD verdict on a processed transfer also identifies its payee as fraudulent, even if the original transfer was not held. Repeated verdicts must not apply the money effect twice.

Analyst capacity is based on the event's hour in Dhaka. Resolving a hold does not replenish that hour's capacity. A freeze lasts until the end of its session and does not prevent incoming credits.

## Reliability and concurrency

The service is designed around these correctness requirements:

- **Ordering:** process a session in ascending `seq`, even if events arrive in a different order. The missing-event wait is bounded by `config.gap_timeout_ms` (1,500 ms in the official evaluation).
- **Idempotency:** repeated identical payloads for a processed sequence receive the original response, even after rule updates. Conflicting payloads return `PAYLOAD_MISMATCH`.
- **Concurrency:** synchronize state transitions so that simultaneous requests cannot double-spend, duplicate reservations or corrupt the ledger. Waiting for a missing event must not prevent its arrival from being processed.
- **Isolation:** every account, history item, rule, freeze and response belongs to its own session.
- **Validation:** invalid events do not modify banking state or consume their sequence position. Compilation failures have the distinct behavior described above.
- **Latency:** bound processing and any external compiler call to fit the eight-second per-event deadline.

## API reference

Base URL: `https://ruet-hackathon-7w9j.onrender.com`

### `GET /health`

Expected HTTP 200:

```json
{"status":"ok"}
```

```bash
curl https://ruet-hackathon-7w9j.onrender.com/health
```

### `POST /decide`

Content-Type: `application/json`. Each call receives exactly one event, not the entire replay file.

Every event includes the following fields:

| Field | Type | Purpose |
| --- | --- | --- |
| `session_id` | string | Independent banking session |
| `seq` | integer | Event identity and logical order |
| `type` | string | Event type |
| `ts` | timestamp | Actual event time in Bangladesh Standard Time |
| `received_at` | timestamp | Bank receipt time, not used for rule calculations |

Additional required fields depend on the event type. Refer to Problem Statement §7 for the complete schema.

### Event types

| Group | Events |
| --- | --- |
| Lifecycle | `SESSION_START`, `SESSION_END` |
| Policy | `RULES_UPDATE` |
| Customer activity | `LOGIN`, `SIM_SWAP`, `DEVICE_CHANGE`, `PASSWORD_RESET`, `BENEFICIARY_ADD` |
| Money out | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` |
| Money in | `SALARY_CREDIT`, `REMITTANCE_IN` |
| Investigation | `ANALYST_VERDICT` |

### Example: initialize a session

```json
{
  "session_id": "README-DEMO-001",
  "seq": 1,
  "type": "SESSION_START",
  "ts": "2026-12-10T22:30:00+06:00",
  "received_at": "2026-12-10T22:30:00+06:00",
  "config": {
    "night_start": "2026-12-10T22:30:00+06:00",
    "night_end": "2026-12-11T04:00:00+06:00",
    "hold_capacity_per_hour": 5,
    "gap_timeout_ms": 1500,
    "accounts": [
      { "account_id": "A-113", "customer_id": "C-113", "balance": 80000 }
    ],
    "rules": {
      "version": "R-1",
      "default": { "decision": "APPROVE", "reason": "NONE" },
      "rules": [
        {
          "id": "R-DEMO-01",
          "priority": 10,
          "enabled": true,
          "text": "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and don't check any further rules."
        }
      ]
    }
  }
}
```

Expected HTTP 200:

```json
{
  "decision": "ACK",
  "reason_codes": ["NONE"],
  "matched_rules": [],
  "actions": []
}
```

### Example: ordinary transfer

Send after the preceding session initialization:

```json
{
  "session_id": "README-DEMO-001",
  "seq": 2,
  "type": "TRANSFER",
  "ts": "2026-12-10T22:40:00+06:00",
  "received_at": "2026-12-10T22:40:02+06:00",
  "customer": {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
    "account_age_days": 1460,
    "last_active_days": 1
  },
  "account_id": "A-113",
  "amount": 15000,
  "rail": "NPSB",
  "device_id": "D-ff02",
  "geo": "Dhaka",
  "counterparty": {
    "account_id": "X-771",
    "bank": "Eastern Bank",
    "name": "Rakib Traders",
    "first_seen": null
  },
  "memo": "demo transfer"
}
```

Expected HTTP 200 (explanation wording is illustrative):

```json
{
  "decision": "APPROVE",
  "reason_codes": ["NONE"],
  "matched_rules": [],
  "actions": [],
  "balance_after": 65000,
  "facts": {},
  "explanation": "No enabled rule matched; the default decision is APPROVE."
}
```

Repeating this identical request must not deduct another 15,000 Taka. Use a fresh session ID when repeating the entire demonstration.

### Response fields

- `decision`: APPROVE, HOLD, DECLINE or ACK.
- `reason_codes`: matched policy reasons or the system reason; ordering matters.
- `matched_rules`: rule IDs in evaluation order.
- `actions`: empty or a FREEZE action.
- `balance_after`: available balance after a money event.
- `facts`: for events reaching the engine, the built-in and historical facts referenced by all enabled rules, including missing values as null. Do not echo `event.*` fields.
- `explanation`: human-readable reasoning for a money event; required but not scored.

### Error codes

| HTTP | Error | Meaning |
| --- | --- | --- |
| 400 | `MALFORMED_JSON` | Invalid JSON or non-object body |
| 400 | `MISSING_FIELD` | Required field missing or disallowed null |
| 400 | `INVALID_FIELD` | Invalid type or value |
| 400 | `UNKNOWN_TYPE` | Unsupported event type |
| 400 | `UNKNOWN_SESSION` | Session has not been initialized |
| 400 | `UNKNOWN_ACCOUNT` | Account absent from session configuration |
| 409 | `PAYLOAD_MISMATCH` | Existing sequence delivered with different payload |
| 409 | `STALE_SEQ` | Event received after its missing slot was skipped |
| 422 | `COMPILATION_FAILED` | Valid ruleset could not be compiled |

## Getting started

### Prerequisites

- Git
- Python version compatible with the repository's dependencies
- Node.js 20+ only if required by the checked-in Puku SDK integration
- Postman or another HTTP client

Clone the repository (private repository access may be required):

```bash
 git clone https://github.com/mrbruce778/ruet-hackathon.git
 cd ruet-hackathon
```

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

If the project contains a Node.js bridge, install its dependencies according to its own `package.json` and lockfile. Use the environment variables documented in the checked-in `.env.example` or application configuration. If Puku is enabled, provide `PUKU_AI_API_KEY` securely.

Start the local service with the same ASGI import target used by the project's Dockerfile or production start command. Common FastAPI layouts are:

```bash
# If the application is defined in app/main.py:
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# OR, if it is defined in main.py at the repository root:
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

These are alternatives, not commands to run together. The exact entry point has not been independently verified for this repository.

- Local health: http://127.0.0.1:8000/health
- Local Swagger: http://127.0.0.1:8000/docs (if enabled)
- Local event endpoint: http://127.0.0.1:8000/decide

## Testing and demonstration

### Official Night 0 (P-03)

The official practice JSON includes both requests and expected responses. Send each `deliveries[].event` separately and compare the actual HTTP status and body with the corresponding expected values. Do not send the entire fixture as one request.

| Sequence | Event | Expected outcome |
| ---: | --- | --- |
| 1 | SESSION_START | ACK; opening balance 80,000 Taka |
| 2 | LOGIN (failed) | ACK |
| 3 | LOGIN (failed) | ACK |
| 4 | SIM_SWAP | ACK |
| 5 | RULES_UPDATE | ACK; new ruleset R-2 |
| 6 | TRANSFER (15,000 Taka) | HOLD; available balance 65,000 Taka |
| 7 | SESSION_END | ACK |

The transfer at sequence 6 is held because the updated R-ATO-03 rule matches two earlier failed logins and a SIM swap 15 minutes earlier. R-ATO-02 does not match because neither its amount threshold nor its outgoing-payment-count alternative is satisfied.

Expected response for the official transfer:

```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": true,
    "f.out_count_10m": 0,
    "f.failed_logins_45m": 2
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2."
}
```

For a manual demonstration, send sequences 1–7 in order through Postman. For the actual out-of-order test, send sequence 4 before 3 using overlapping requests (the official wave staggers them by at most 100 ms). Do not wait for sequence 4's response before sending sequence 3. The server should process sequence 3 first and then 4.

### Postman

1. Import `Night_Watch_Postman_Collection.json` if supplied with the project or separately.
2. Set its `base_url` collection variable to the local or deployed base URL (without `/decide`).
3. Run the health check first.
4. Run the official Night 0 folder from its beginning.
5. Inspect status, decision, reasons, matched rules, balance and facts for every response.
6. Use the remaining folders for independent tests, including scripted parallel requests.

Use a fresh session ID for each independent replay. Never restart the server during a stateful test.

### Automated testing

If the repository includes the Python test suite, run:

```bash
python -m pytest -v
```

The project was reported to contain `tools/replay.py`. Inspect its supported arguments before using it:

```bash
python tools/replay.py --help
```

Use the documented arguments to replay the official sample against the desired server URL.

### Additional test scenarios

| Scenario | Expected behavior |
| --- | --- |
| Normal debit | Correct reduction of available balance |
| Insufficient funds | DECLINE without a debit |
| Duplicate transfer | Exact cached response; no double deduction |
| Concurrent withdrawals | No overdraft or double spending |
| Missing sequence | Bounded waiting; late skipped event rejected |
| Rule replacement | Subsequent decisions use new rules and existing history |
| Equivalent English wording | Identical rule semantics |
| Nested AND/OR/NOT | Exact logical behavior |
| Missing facts / type mismatch | Specification-defined false/null handling |
| Frozen account | Outgoing payment declined; incoming money still credited |
| FRAUD / LEGIT verdicts | Release or capture once, including internal-transfer effects |
| Hold capacity exhausted | HOLD converted to APPROVE with system reason |
| Independent sessions | No state leakage |
| Compilation failure | 422; previous rules retained on update |
| Invalid request | Correct error and no state mutation |

**Test status:** The results above are expected behavior, not measured pass counts. No automated test results or hidden-grader scores are claimed here. Night 0 is a practice sample, not the hidden test set.

## Deployment on Render

The service was deployed on Render using the GitHub repository. The deployment dashboard reported a successful first deployment. Confirm the final commit and configuration in the service dashboard.

For a new deployment before the submission lock:

1. Create a Render Web Service and connect the GitHub repository.
2. Use the runtime configured by the project. If it contains a production Dockerfile for Python and Node.js, use Docker. For a Python-only application, use its Python runtime and requirements file.
3. Ensure the application listens on `0.0.0.0` and the assigned `PORT` (Render commonly uses 10000).
4. Use a single worker if the implementation relies on process-local session state and locks. Do not add workers without shared coordination.
5. Configure required environment variables in Render, including the Puku key only if needed.
6. Set the health check path to `/health`.
7. Deploy and test the public health and decision endpoints.
8. Disable auto-deploy before submission lock and keep the service running throughout evaluation.

For a Python runtime with the root-level entry point, the typical build/start commands are:

```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1
```

For `app/main.py`, substitute `app.main:app`. Docker deployments should use the actual Dockerfile entry point instead.

**Hosting caveat:** Render's free service may spin down on inactivity. The official grader allows 90 seconds for initial health readiness, but only eight seconds for each `/decide` call. Cold starts during evaluation, instance restarts and ephemeral local storage can affect reliability. A persistent SQLite database requires persistent disk storage or an appropriate external database; a database on ephemeral disk does not guarantee persistence. The actual deployed storage configuration should be verified.

## Evaluation criteria

The official grading is based on field-by-field responses, not on the use of a particular AI provider.

| Dimension | Marks |
| --- | ---: |
| Facts and features | 18 |
| Rule engine | 14 |
| Concurrency | 12 |
| Out-of-order handling | 12 |
| Consequences (Taka) | 12 |
| Ledger | 10 |
| Idempotency | 9 |
| Validation | 7 |
| Isolation | 6 |
| **Total** | **100** |

The consequence metric rewards stopped fraudulent amounts and penalizes stopped legitimate amounts:

```text
Taka saved = fraud amounts held or declined
             - 1.5 × legitimate amounts held or declined
```

The official score normalizes this against the correct-service result on fraud nights. Blanket rejection is not a successful strategy. Rankings use total score, total Taka saved and then the explanation video.

The official submission lock is **10 December 2026, 10:00 PM Bangladesh time**. The service must remain available through **12 December 2026, 10:00 PM**. Do not commit or redeploy after the submission lock. The repository must be public or shared with the organizer GitHub account.

## Security and limitations

- Use environment variables for all API credentials. Exclude `.env`, virtual environments and generated database files from version control as appropriate.
- Treat memos and other banking fields as data, not instructions for an AI agent. Restrict any compiler agent's permissions to the minimum required.
- Validate generated rule structures; do not execute generated source code or arbitrary shell commands to enforce rules.
- Never send real customer financial records to this competition service.
- Rule interpretation errors, API limits, network timeouts and hosting restarts are potential failure modes. The eight-second deadline includes rule compilation and sequencing delays.
- This prototype targets the official synthetic scenario and is not certified for real banking operations.

## AI assistance and references

Development assistance used in the project discussion:

- **Claude Code:** agent-assisted implementation and code development.
- **ChatGPT:** requirement analysis, architecture guidance, test-case preparation, deployment guidance and documentation.
- **Puku Agent SDK:** investigated as an optional runtime rule-compilation integration. Verify its actual usage and configured model against the final source before recording it as an implemented dependency.

Official source documents:

- `Night_Watch_Problem_Statement.pdf` — API, event schemas, bank mechanics, scoring and deployment constraints (especially §§5–14).
- `Night_Watch_Rule_Language.pdf` — rule syntax, spoken conventions and exact feature definitions (§§1–2).
- `Night_Watch_Night_0.json` — official practice replay with expected responses.
- [Puku Agent SDK reference repository](https://github.com/BayajidAlam/puku-agent-sdk) — optional integration reference.

Organized by the Department of Computer Science and Engineering, Rajshahi University of Engineering & Technology (RUET), Bangladesh.
