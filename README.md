# Night Watch — BYTE CITY AI Hackathon (RUET CSE Fest 2K27)

Real-time rule engine for Byte City Bank: `GET /health`, `POST /decide`.

- **Python + FastAPI**, single process, in-memory state per `session_id`. **Run exactly one worker.**
- Events are reordered by `seq`; missing seqs are given up after `gap_timeout_ms`; duplicates replay the stored answer.
- Ledger with holds, freezes, INTERNAL credits, analyst verdicts and per-hour hold capacity (PS §10).
- Rules arrive as English and are compiled by a **deterministic parser** (`app/rules/compiler.py`) into the
  RL §1.1 rule language, then executed deterministically. No LLM or external API is used at runtime.

## Run

```
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Docker: `docker build -t nightwatch . && docker run -p 8000:8000 nightwatch`

## Test

```
pytest -q                                              # unit, compiler corpus, night replays, concurrency
python tools/replay.py tests/nights/night_t03_mixed.json https://YOUR-URL   # replay a night against a deployment
python tools/compile_cli.py "If the amount is 50000 Taka or more, decline it ..."  # see what a rule compiles to
```

`tests/nights/build_nights.py` holds three hand-worked nights (card testing, mule chain, mixed delivery issues);
every expected answer carries a comment citing the spec.

## Layout

```
app/main.py            HTTP layer (raw body, exact error codes)
app/validation.py      static request validation
app/night.py           per-night sequencer, ledger, decision pipeline, verdicts
app/rules/engine.py    facts, features (spec-table driven), operators, rule evaluation
app/rules/compiler.py  English -> compiled rule
```
