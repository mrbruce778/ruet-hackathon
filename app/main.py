"""Night Watch HTTP service: GET /health, POST /decide."""
import asyncio
import json
import logging
from collections import OrderedDict

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .errors import ApiError
from .night import Night
from .rules.compiler import compile_ruleset
from .validation import validate_static

log = logging.getLogger("nightwatch")
app = FastAPI(title="Night Watch")

MAX_SESSIONS = 50000
SAFETY_WAIT_S = 6.5
sessions: "OrderedDict[str, Night]" = OrderedDict()


def _reply(status, body):
    return JSONResponse(status_code=status, content=body)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except Exception:
        return _reply(400, {"error": "MALFORMED_JSON"})
    if type(ev) is not dict:
        return _reply(400, {"error": "MALFORMED_JSON"})
    try:
        return await _handle(ev)
    except ApiError as e:
        return _reply(e.status, e.body())
    except Exception:  # last resort: never a 500
        log.exception("unexpected error")
        return _reply(200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})


async def _handle(ev):
    validate_static(ev)
    sid, typ = ev["session_id"], ev["type"]
    night = sessions.get(sid)
    compiled = None
    if night is None:
        if typ != "SESSION_START":
            raise ApiError(400, "UNKNOWN_SESSION")
        night = Night(sid, ev["config"])
        sessions[sid] = night
        while len(sessions) > MAX_SESSIONS:
            sessions.popitem(last=False)
    else:
        sessions.move_to_end(sid)
    night.check_accounts(ev)
    if typ == "SESSION_START":
        compiled = compile_ruleset(ev["config"]["rules"])
    elif typ == "RULES_UPDATE":
        compiled = compile_ruleset(ev["rules"])
    state, value = night.admit(ev, compiled)
    if state == "done":
        return _reply(*value)
    try:
        status, body = await asyncio.wait_for(asyncio.shield(value), SAFETY_WAIT_S)
    except asyncio.TimeoutError:
        night.give_up_until(ev["seq"])
        status, body = await value
    return _reply(status, body)
