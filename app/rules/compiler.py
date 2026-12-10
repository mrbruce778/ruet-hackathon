"""Deterministic English -> rule compiler (RL §1.1, §1.7, §2).

Pipeline: normalise -> protect literals/lists -> extract outcome -> parse grouping -> resolve leaves.
A leaf that cannot be linked to a keyword compiles to an unknown fact (always missing), never an error.
"""
import re
from functools import lru_cache

from .engine import FEATURES, OUT4, Ruleset

REASONS = [
    ("account takeover", "ACCOUNT_TAKEOVER"), ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"), ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
]
DECISIONS = {"approv": "APPROVE", "hold": "HOLD", "held": "HOLD", "declin": "DECLINE"}

ENUM_WORDS = {
    "npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL",
    "student": "STUDENT", "students": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
    "elderly": "ELDERLY", "expat family": "EXPAT_FAMILY", "expat_family": "EXPAT_FAMILY",
    "expat-family": "EXPAT_FAMILY", "general": "GENERAL",
    "online": "ONLINE", "pos": "POS", "point of sale": "POS", "point-of-sale": "POS",
    "fraud": "FRAUD", "legit": "LEGIT", "legitimate": "LEGIT",
}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
KIND_NOUNS = [
    (r"mfs[ -]?cash[- ]?outs?|cash[- ]?outs?|cashouts?", "MFS_CASHOUT"),
    (r"card payments?|card transactions?|card txns?|card charges?|card purchases?", "CARD_TXN"),
    (r"bill payments?|bills?", "BILL_PAY"),
    (r"transfers?", "TRANSFER"),
    (r"log[- ]?ins?|logged in|log in|sign[- ]?ins?", "LOGIN"),
    (r"sim swaps?|sim (?:card )?(?:was |were |got |has been |had been )?swapped|sim (?:card )?(?:was )?replaced", "SIM_SWAP"),
    (r"password resets?|password (?:was |has been |had been |got )?reset", "PASSWORD_RESET"),
    (r"device changes?|changed (?:their |the |his |her )?device|moved (?:the|their) account to a new device|switched devices?", "DEVICE_CHANGE"),
    (r"salary credits?", "SALARY_CREDIT"),
    (r"incoming remittances?|remittances?", "REMITTANCE_IN"),
    (r"beneficiary adds?|added (?:a |as a )?(?:new )?beneficiar", "BENEFICIARY_ADD"),
    (r"analyst verdicts?", "ANALYST_VERDICT"),
]
KIND_TOKEN = (r"(?:an? )?(?:outgoing payments?|mfs[ -]?cash[- ]?outs?|cash[- ]?outs?|card payments?|bill payments?"
              r"|transfers?|logins?|log-ins?|sim swaps?|password resets?|device changes?)")
VAL = (r"(?:«\d+»|the number -?\d+|the string «\d+»|-?\d+|true|false|null|expat family|point of sale|"
       r"npsb|beftn|rtgs|internal|student|salaried|business|elderly|general|online|pos|fraud|legit|"
       r"18-25|26-35|36-45|46-59|60\+)")
LIST_SEP = r"(?:\s*,\s*(?:and |or )?|\s+and\s+|\s+or\s+)"


class Ctx:
    def __init__(self):
        self.strings = []
        self.lists = []
        self.parens = []


# ---------------------------------------------------------------- public API
def compile_ruleset(rs):
    """Returns (Ruleset, ok). Never raises."""
    try:
        default = rs.get("default") or {}
        default = {"decision": default.get("decision", "APPROVE"), "reason": default.get("reason", "NONE")}
        rules = []
        for r in rs.get("rules") or []:
            if not r.get("enabled", True):
                continue
            c = compile_text(r.get("text") or "")
            if c is None:
                continue
            rules.append(dict(c, id=r["id"], priority=r.get("priority", 0)))
        return Ruleset(default, rules, rs.get("version")), True
    except Exception:
        try:
            d = rs.get("default") or {}
            return Ruleset({"decision": d.get("decision", "APPROVE"), "reason": d.get("reason", "NONE")}, []), False
        except Exception:
            return Ruleset({"decision": "APPROVE", "reason": "NONE"}, []), False


def _has_unknown(c):
    if c[0] == "leaf":
        return c[1].startswith("unknown.")
    if c[0] in ("all", "any"):
        return any(_has_unknown(x) for x in c[1])
    return _has_unknown(c[1])


async def compile_ruleset_async(rs):
    """Hybrid compile: deterministic parser first; Puku (if configured) for rules it could not fully resolve
    (or for every rule when NW_PUKU_MODE=llm_first). Returns (Ruleset, ok). Never raises."""
    import os
    from . import puku
    try:
        default = rs.get("default") or {}
        default = {"decision": default.get("decision", "APPROVE"), "reason": default.get("reason", "NONE")}
        enabled = [r for r in (rs.get("rules") or []) if r.get("enabled", True)]
        regex = {}
        for r in enabled:
            try:
                regex[r["id"]] = compile_text(r.get("text") or "")
            except Exception:
                regex[r["id"]] = None
        llm_first = os.environ.get("NW_PUKU_MODE", "hybrid") == "llm_first"
        need = [(r["id"], r.get("text") or "") for r in enabled
                if llm_first or regex[r["id"]] is None or _has_unknown(regex[r["id"]]["when"])]
        llm = await puku.compile_texts(need) if need and puku.enabled() else {}
        rules, failed = [], False
        for r in enabled:
            c = llm.get(r["id"]) or regex[r["id"]]
            if c is None:
                failed = True
                continue
            rules.append(dict(c, id=r["id"], priority=r.get("priority", 0)))
        if failed and not rules:
            # neither compiler could read any rule of this ruleset -> official COMPILATION_FAILED
            return Ruleset(default, [], rs.get("version")), False
        return Ruleset(default, rules, rs.get("version")), True
    except Exception:
        return compile_ruleset(rs)


@lru_cache(maxsize=4096)
def compile_text(text):
    ctx = Ctx()
    s = _normalise(text, ctx)
    s, outcome = _extract_outcome(s)
    if outcome is None:
        return None
    s = _clean_condition(s)
    when = _parse(_tokens(s), ctx) if s else ("all", [])
    decision, reason, freeze, stop = outcome
    return {"when": when, "decision": decision, "reason": reason, "freeze": freeze and decision == "DECLINE",
            "stop": stop}


# ---------------------------------------------------------------- normalisation
def _normalise(text, ctx):
    t = text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")

    def q(m):
        ctx.strings.append(m.group(1))
        return f" «{len(ctx.strings) - 1}» "

    t = re.sub(r'"([^"]*)"', q, t)
    t = t.lower()
    t = re.sub(r"\s+", " ", t)
    # empty groups
    t = re.sub(r"(?:all|every one|each) of an empty list of conditions[^.;]*?(?:, which is always true|which is always true)",
               " «EALL» ", t)
    t = re.sub(r"(?:any|at least one|one|either) of an empty list of conditions[^.;]*?(?:, which is never true|which is never true)",
               " «EANY» ", t)
    # empty value lists
    def empty_list(m):
        ctx.lists.append([])
        return f" «L{len(ctx.lists) - 1}» "
    t = re.sub(r"an empty list(?: of values| of words| of strings)?(?:, which is (?:never|always) true)?", empty_list, t)
    # parentheses
    def par(m):
        ctx.parens.append(m.group(1))
        return f" ‹{len(ctx.parens) - 1}› "
    t = re.sub(r"\(([^()]*)\)", par, t)
    # boundary phrases
    t = re.sub(r"\bis missing or (?:is )?null\b|\bmissing or null\b|\bnull or missing\b", " ismissingornull ", t)
    t = re.sub(r"\bor more\b", " ormore ", t)
    t = re.sub(r"\bor less\b", " orless ", t)
    t = re.sub(r"\bor fewer\b", " orless ", t)
    # value lists
    def vlist(m):
        vals = [_value(v.strip()) for v in re.split(LIST_SEP, m.group(2).strip()) if v.strip()]
        ctx.lists.append([ctx.strings[v[1]] if v[0] == "str" else v[1] for v in vals if v is not None])
        return f"{m.group(1).rstrip(':').replace(',', '')} «L{len(ctx.lists) - 1}» "
    t = re.sub(rf"((?:one|none|any) of(?: these| the following)?(?: values| words| strings)?(?:,? ignoring case)?:?)\s+({VAL}(?:{LIST_SEP}{VAL})*)",
               vlist, t)
    # event-kind lists -> one token
    def klist(m):
        return " " + re.sub(r"\s*,\s*|\s+", "_", m.group(0).strip()) + " "
    t = re.sub(rf"{KIND_TOKEN}(?:(?:\s*,\s*(?:or |and )?|\s+or\s+|\s+and\s+){KIND_TOKEN})+", klist, t)
    t = re.sub(r"\b(?:and |but )?(?:on top of|in addition to|as well as) (?:both|all|each|either) of (?:those|these|them|that)\b,?", " ", t)
    # "..., including this one, ..." is part of a feature phrase, not a list separator
    t = re.sub(r",?\s*\b((?:including|counting|together with|along with|plus|as well as) (?:this|the current|the present) "
               r"(?:one|event|transfer|payment|cash-out|card payment|bill payment|txn|transaction)(?: too| as well| itself)?"
               r"|not counting (?:this|the current) (?:one|event|transfer|payment)"
               r"|(?:with )?this one (?:included|too|counted|as well))\b\s*,?",
               lambda m: " " + m.group(1).replace(" ", "_") + " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _value(v):
    """Parse a spoken value. Returns (kind, python_value) or None."""
    v = v.strip().strip(",.;:")
    m = re.fullmatch(r"(?:the string )?«(\d+)»", v)
    if m:
        return ("str", int(m.group(1)))  # index, resolved later
    m = re.fullmatch(r"(?:the number )?(-?\d+)", v)
    if m:
        return ("num", int(m.group(1)))
    if v in ("true", "false"):
        return ("bool", v == "true")
    if v == "null":
        return ("null", None)
    if v in AGE_BANDS:
        return ("enum", v.upper())
    if v in ENUM_WORDS:
        return ("enum", ENUM_WORDS[v])
    return None


# ---------------------------------------------------------------- outcome
def _extract_outcome(s):
    stop = None
    m = re.search(r"(?:do not|don't|dont|never)\s+(?:check|evaluate|look at)\s+any\s+(?:further|more|other|later)\s+rules?"
                  r"|(?:check|evaluate)\s+no\s+(?:further|more|other)\s+rules?", s)
    if m:
        stop = True
        s = s[:m.start()] + " " + s[m.end():]
    m = re.search(r"keep\s+checking\s+the\s+rest(?:\s+of\s+the\s+rules)?|keep\s+checking\s+(?:the\s+)?(?:other|remaining|later)\s+rules"
                  r"|continue\s+(?:checking|with)\s+the\s+rest", s)
    if m:
        stop = False if stop is None else stop
        s = s[:m.start()] + " " + s[m.end():]
    freeze = False
    m = re.search(r"freeze\s+(?:the|their|this|that|his|her)?\s*(?:customer's\s+)?account", s)
    if m:
        freeze = True
        s = s[:m.start()] + " " + s[m.end():]
    reason = None
    m = re.search(r"\bwith\s+no\s+fraud\s+reason\b|\bno\s+fraud\s+reason\b", s)
    if m:
        reason = "NONE"
        s = s[:m.start()] + " " + s[m.end():]
    else:
        for phrase, code in REASONS:
            m = re.search(rf"(?:\b(?:as|for|under|citing|flagged as|reason)\s+)?(?:an?\s+|the\s+)?(?:suspected\s+)?{phrase}\b(?:\s+(?:case|reason))?", s)
            if m:
                reason = code
                s = s[:m.start()] + " " + s[m.end():]
                break
    decision = None
    pats = [
        r"\b(?:then\s+)?(?:we\s+|you\s+|the\s+bank\s+)?(?:should\s+|must\s+|will\s+|shall\s+)?(approve|hold|decline)\b"
        r"(?:\s+(?:it|this|that|the\s+(?:payment|transaction|transfer|event|money\s+movement|request)|this\s+(?:payment|transaction|transfer|event|one)))?"
        r"(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+(?:review|look\s+at))?|\s+for\s+(?:analyst\s+)?review)?",
        r"\b(?:it|this|that|the\s+(?:payment|transaction|transfer|event))?\s*(?:should|must|will|shall|is\s+to|gets?)\s+(?:be\s+)?(approved|held|declined)\b"
        r"(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+review)?)?",
    ]
    for p in pats:
        m = re.search(p, s)
        if m:
            w = m.group(1)
            decision = next(v for k, v in DECISIONS.items() if w.startswith(k))
            s = s[:m.start()] + " " + s[m.end():]
            break
    if decision is None:
        return s, None
    if reason is None:
        reason = "NONE"
    if stop is None:
        stop = False
    return s, (decision, reason, freeze, stop)


def _clean_condition(s):
    s = re.sub(r"\b(?:once|when|if|after|whenever)\s+(?:that|this|it|all of that|those|these|the rule|everything)\s+"
               r"(?:matches|match|happens|applies|is true|hold|holds|are true|is met|are met)\b,?", " ", s)
    s = re.sub(r"\b(?:in that case|if so|in which case)\b,?", " ", s)
    s = s.replace(".", " ")
    s = re.sub(r"\s+", " ", s).strip()
    junk = r"(?:,|;|:|and|then|also|so|but|plus|-|—)"
    prev = None
    while prev != s:
        prev = s
        s = re.sub(rf"^(?:{junk}\s*)+", "", s).strip()
        s = re.sub(rf"(?:\s*{junk})+$", "", s).strip()
        s = re.sub(r"^(?:if|when|whenever|where|in case|provided that|as soon as|should)\b\s*,?\s*", "", s).strip()
        s = re.sub(r"\s*,?\s*(?:,\s*)+", ", ", s)
    return s


# ---------------------------------------------------------------- grouping
def _tokens(s):
    return re.findall(r"«[^»]*»|‹[^›]*›|[^\s,:;]+|[,:;]", s)


SEPS = {",", ";", "and", "or"}
NOT_PREFIXES = [
    ["it", "is", "not", "the", "case", "that"], ["it's", "not", "the", "case", "that"],
    ["it", "is", "not", "true", "that"], ["it's", "not", "true", "that"],
    ["it", "isn't", "the", "case", "that"], ["not", "the", "case", "that"],
]


def _strip_junk(toks):
    junk = {",", ";", ":", "and", "then", "also", "both", "either"} - {"both", "either"}
    while toks and toks[0] in junk:
        toks = toks[1:]
    while toks and toks[-1] in junk | {"or"}:
        toks = toks[:-1]
    return toks


def _split_top(toks):
    parts, cur, seps, stack = [], [], [], []
    for i, tok in enumerate(toks):
        if tok == "both" and not (i + 1 < len(toks) and toks[i + 1] in ("of",)):
            stack.append("both")
            cur.append(tok)
            continue
        if tok == "either" and not (i + 1 < len(toks) and toks[i + 1] in ("of",)):
            stack.append("either")
            cur.append(tok)
            continue
        if tok == ":":
            stack.append("list")
            cur.append(tok)
            continue
        if tok in SEPS:
            if stack and stack[-1] == "list":
                cur.append(tok)
                continue
            if stack and stack[-1] == "both" and tok == "and":
                stack.pop()
                cur.append(tok)
                continue
            if stack and stack[-1] == "either" and tok == "or":
                stack.pop()
                cur.append(tok)
                continue
            if stack:
                cur.append(tok)
                continue
            if tok in ("and", "or"):
                seps.append(tok)
            if cur:
                parts.append(cur)
            cur = []
            continue
        cur.append(tok)
    if cur:
        parts.append(cur)
    # glue dangling fragments ("is 3 or more", "including this one") back onto the previous part
    merged = []
    for p in parts:
        if merged and p and (p[0] in FRAGMENT_STARTS or all(not re.search(r"[a-z]", x) or x in ("ormore", "orless") for x in p)):
            merged[-1] = merged[-1] + [","] + p
            if seps:
                seps.pop()
        else:
            merged.append(p)
    return merged, seps


FRAGMENT_STARTS = {"is", "are", "was", "were", "equals", "which", "ormore", "orless", "including", "counting",
                   "not_counting", "comes", "came", "reaches", "reached", "totals", "totalled", "totaled"}


def _combine(seps):
    return "any" if ("or" in seps and "and" not in seps) else "all"


def _parse(toks, ctx, depth=0):
    toks = _strip_junk(list(toks))
    if not toks:
        return ("all", [])
    if depth > 12:
        return _leaf(toks, ctx)
    parts, seps = _split_top(toks)
    if len(parts) > 1:
        return (_combine(seps), [_parse(p, ctx, depth + 1) for p in parts])
    for pre in NOT_PREFIXES:
        if toks[:len(pre)] == pre:
            return ("not", _parse(toks[len(pre):], ctx, depth + 1))
    if ":" in toks:
        k = toks.index(":")
        head = " ".join(toks[:k])
        body = toks[k + 1:]
        items, _ = _split_list(body)
        children = [_parse(p, ctx, depth + 1) for p in items]
        if re.search(r"\bnone\b|\bneither\b", head):
            return ("not", ("any", children))
        if re.search(r"\bany\b|\beither\b|\bat least one\b|\bone of\b", head) and not re.search(r"\ball\b", head):
            return ("any", children)
        return ("all", children)
    if toks[0] == "both":
        items, _ = _split_on(toks[1:], "and")
        return ("all", [_parse(p, ctx, depth + 1) for p in items])
    if toks[0] == "either":
        items, _ = _split_on(toks[1:], "or")
        return ("any", [_parse(p, ctx, depth + 1) for p in items])
    return _leaf(toks, ctx)


def _split_list(toks):
    """Split the items of a colon list at depth 0 (nested both/either respected)."""
    return _split_top(toks)


def _split_on(toks, word):
    """Split a both/either body into its items: first item ends at the matching connective."""
    stack, cur, parts = [], [], []
    for i, tok in enumerate(toks):
        if tok in ("both", "either") and not (i + 1 < len(toks) and toks[i + 1] == "of"):
            stack.append(tok)
        if tok == word and not stack and not parts:
            parts.append(cur)
            cur = []
            continue
        if stack and ((stack[-1] == "both" and tok == "and") or (stack[-1] == "either" and tok == "or")):
            stack.pop()
        cur.append(tok)
    parts.append(cur)
    if len(parts) == 2 and word == "or":
        # either A, B, or C  -> more than two options
        sub, seps = _split_top(parts[0])
        if len(sub) > 1:
            return sub + [parts[1]], seps
    return parts, []


# ---------------------------------------------------------------- leaves
def _expand(toks, ctx):
    out = []
    for t in toks:
        m = re.fullmatch(r"‹(\d+)›", t)
        if m:
            out.append("(" + ctx.parens[int(m.group(1))] + ")")
        else:
            out.append(t.replace("_", " "))
    s = " ".join(out)
    s = re.sub(r"\s+([,:;])", r"\1", s)
    return s


def _resolve_value(kind_val, ctx):
    kind, v = kind_val
    if kind == "str":
        return ctx.strings[v]
    return v


def _leaf(toks, ctx):
    if toks == ["«EALL»"]:
        return ("all", [])
    if toks == ["«EANY»"]:
        return ("any", [])
    s = _expand(toks, ctx)
    s_norm = s.replace("ormore", "or more").replace("orless", "or less")

    # ---- comparator + value
    op, value, subj = None, None, s

    # age band ("aged 60 or more" means the band "60+")
    m = re.search(r"\b(?:aged?|age band|age group)\b[^«]*?(\d+)\s*(?:years?(?: old)?\s*)?ormore", s)
    if m and f"{m.group(1)}+" in AGE_BANDS:
        neg = bool(re.search(r"\bnot\b|something other than", s))
        return ("leaf", "event.customer.age_band", "neq" if neg else "eq", f"{m.group(1)}+")
    m = re.search(r"\b(?:aged?|age band|age group)\b[^«]*?(\d+)\s*(?:-|to|through)\s*(\d+)", s)
    if m and f"{m.group(1)}-{m.group(2)}" in AGE_BANDS and "«" not in s:
        neg = bool(re.search(r"\bnot\b|something other than", s))
        return ("leaf", "event.customer.age_band", "neq" if neg else "eq", f"{m.group(1)}-{m.group(2)}")

    m = re.search(r"\bismissingornull\b", s)
    if m:
        op, value, subj = "is_missing", None, s[:m.start()]
    if op is None:
        m = re.search(r"«L(\d+)»", s)
        if m:
            before = s[:m.start()]
            lst = ctx.lists[int(m.group(1))]
            lst = [ctx.strings[x] if isinstance(x, int) and _list_is_str(before, x) else x for x in lst]
            lst = _resolve_list(m.group(1), ctx)
            if re.search(r"contains? any of|includes? any of|contain any of|mentions? any of", before):
                op = "contains_any"
            elif re.search(r"\bnone of\b|not one of|isn't one of|is not one of", before):
                op = "not_in"
            else:
                op = "in"
            value = lst
            subj = re.sub(r"(?:is|are|was|were|does|do)?\s*(?:not\s+)?(?:contains?|includes?|mentions?)?\s*(?:any|one|none)\s+of(?: these| the following)?.*$", "", before)
    if op is None:
        nums = []
        for pat, o in [(r"\b(?:at least|no less than|not less than|a minimum of) (-?\d+)", "gte"),
                       (r"\b(?:no more than|not more than|at most|a maximum of|no greater than) (-?\d+)", "lte"),
                       (r"(-?\d+)((?:\s+(?:taka|tk|bdt|minutes?|mins?|days?|hours?|times?|percent|ago|%|full|whole))*)\s+ormore\b", "gte"),
                       (r"(-?\d+)((?:\s+(?:taka|tk|bdt|minutes?|mins?|days?|hours?|times?|percent|ago|%|full|whole))*)\s+orless\b", "lte"),
                       (r"(?<!no )(?<!not )\b(?:more|greater|higher|larger|bigger) than (-?\d+)", "gt"),
                       (r"(?<!no )(?<!not )\b(?:less|fewer|lower|smaller) than (-?\d+)", "lt")]:
            for mm in re.finditer(pat, s):
                tail = s[mm.end(1):mm.end(1) + 8]
                nums.append((mm.start(), mm.end(), o, int(mm.group(1)), "taka" in (mm.group(0) + tail)))
        if nums:
            nums.sort()
            # dedupe overlapping
            chosen = [n for n in nums if not n[4]] or nums
            pick = chosen[-1]
            op, value = pick[2], pick[3]
            subj = s[:pick[0]] + " " + s[pick[1]:]
            filt_nums = [n for n in nums if n is not pick]
            s_filters = filt_nums
        else:
            s_filters = []
    else:
        s_filters = []
    if op is None:
        m = re.search(rf"(?:is not equal to|is something other than|does not equal|is not|isn't|is different from|differs from|other than)\s+({VAL})\s*$", s)
        if m:
            kv = _value(m.group(1))
            if kv is not None:
                op, value, subj = "neq", _resolve_value(kv, ctx), s[:m.start()]
    if op is None:
        m = re.search(rf"(?:\bis exactly|\bis equal to|\bequals|\bis|\bare|\bwas|\bwere|\bbe|=|\bof|\bto|\bfrom|\bby|\bvia|\bover|\bin|\bat|\bnamed|\bcalled|\bwith)?\s*({VAL})\s*$", s)
        if m and _value(m.group(1)) is not None:
            kv = _value(m.group(1))
            op, value, subj = "eq", _resolve_value(kv, ctx), s[:m.start()] if m.group(0).strip() != s.strip() else s
            if kv[0] == "enum":
                subj = s  # keep enum word for subject resolution

    fact = _resolve_subject(subj, s, value, op, s_filters)
    if fact is None:
        return ("leaf", "unknown." + re.sub(r"\W+", "_", s)[:60], op or "eq", value)
    if isinstance(fact, tuple):  # implied value (enum / event type / boolean)
        f, implied = fact
        neg = bool(re.search(r"\bnot\b|\bisn't\b|something other than|\bnever\b", s)) and f not in ("counterparty.is_new",)
        if op is None or (op == "eq" and value == implied):
            return ("leaf", f, "neq" if neg and op is None else "eq", implied)
        return ("leaf", f, op, value)
    if op is None:
        return ("leaf", fact, "eq", True)
    return ("leaf", fact, op, value)


def _list_is_str(before, x):
    return False


def _resolve_list(idx, ctx):
    return ctx.lists[int(idx)]


# ---------------------------------------------------------------- subject -> keyword
def _kinds(t):
    found = set()
    if re.search(r"outgoing payments?", t):
        found |= set(OUT4)
    for pat, k in KIND_NOUNS:
        if re.search(rf"\b(?:{pat})", t):
            found.add(k)
    return found


def _feature(t, filters):
    w = None
    m = (re.search(r"\b(?:in|within|during|over|for)\s+the\s+(?:last\s+|past\s+|previous\s+|preceding\s+)?(\d+)\s+minutes?", t)
         or re.search(r"\b(?:last|past|previous|preceding)\s+(\d+)\s+minutes?", t)
         or re.search(r"\b(\d+)[- ]minutes?\s+(?:before|window|period|prior)", t))
    if m:
        w = int(m.group(1))
    inc = bool(re.search(r"including (?:this|the current|the present)|count(?:ing)? this one|this one (?:included|too|as well|counts|itself)"
                         r"|(?:together|along) with this one|plus this one|as well as this one|this (?:one|event|transfer|payment|cash-out) included"
                         r"|includ\w* the current|counting the current|current one (?:included|too|counts)|including it", t))
    kinds = _kinds(t)
    if re.search(r"minutes? (?:ago|since|have passed|had passed|has passed|elapsed)|how many (?:full |whole )?minutes|minutes (?:after|from)\b|since (?:the|their|this) (?:latest|last|most recent)", t):
        measure = "mins_since"
    elif re.search(r"\b(?:different|distinct|unique|separate)\b", t):
        measure = "distinct"
    elif re.search(r"\b(?:total|sum|add(?:s|ed)? up|combined|altogether|summed)\b", t):
        measure = "sum"
    elif re.search(r"\b(?:largest|biggest|highest|maximum|max|single largest)\b", t):
        measure = "max"
    elif re.search(r"\b(?:latest|last|most recent|previous|prior)\b", t) and re.search(r"memo|note|method|how .*reset|reset (?:was )?(?:done|made|performed|carried out) (?:by|via|through|using)|new device|device (?:id|they|it)|which device|device .*(?:moved|changed) to", t) and w is None:
        measure = "last"
    else:
        measure = "count"

    key = None
    m = re.search(r"\b(?:same|this|that|the same|their|its|the)\s+(account|customer|card|device|payee|recipient|counterparty)\b", t)
    order = re.findall(r"\b(?:same|this|that)\s+(account|customer|card|device|payee|recipient|counterparty|phone)\b", t)
    if order:
        key = order[0]
    elif m:
        key = m.group(1)
    key = {"recipient": "payee", "counterparty": "payee", "phone": "device"}.get(key, key)
    if key is None:
        if re.search(r"\bpayee\b|\brecipient\b", t) and measure == "distinct":
            key = "payee"
        elif re.search(r"\bcard\b", t) and kinds == {"CARD_TXN"}:
            key = "card"
        elif re.search(r"\bdevice\b|\bphone\b", t) and measure != "last":
            key = "device"
        elif re.search(r"\baccount\b", t):
            key = "account"
        elif re.search(r"\bcustomer\b|\bthey\b|\btheir\b|\bhe\b|\bshe\b", t):
            key = "customer"

    filt = None
    if re.search(r"\bfail|unsuccessful|did not (?:work|succeed)|didn't (?:work|succeed)|wrong password", t):
        filt = "failed"
    elif re.search(r"\bsuccessful|succeeded|worked\b", t) and "LOGIN" in kinds:
        filt = "success"
    elif re.search(r"never (?:paid|sent)|new payees?|not (?:paid|sent) .*before|first[- ]time payees?|they have not paid|haven't paid", t):
        filt = "new_payee"
    for n in filters:
        if n[3] == 10000 and n[2] in ("gte",):
            filt = "amt_ge_10000"
        if n[3] == 100 and n[2] in ("lte",):
            filt = "amt_le_100"

    field = None
    if measure == "distinct":
        if re.search(r"\bagents?\b", t):
            field = "agent_id"
        elif re.search(r"\bdevices?\b|\bphones?\b", t) and key != "device":
            field = "device_id"
        elif re.search(r"\bcustomers?\b|\bpeople\b|\bpersons?\b|\busers?\b", t) and key == "device":
            field = "customer.id"
        elif re.search(r"\baccounts?\b|\bsenders?\b|\bpayers?\b", t):
            field = "account_id"
    elif measure == "last":
        if re.search(r"memo|note", t):
            field = "memo"
        elif re.search(r"method|how .*reset|reset (?:was )?(?:done|made|performed|carried out)", t):
            field = "method"
        else:
            field = "new_device_id"
    if measure == "distinct" and field == "account_id" and key is None:
        key = "payee"

    best, best_score = None, -10**9
    for name, spec in FEATURES.items():
        if spec["measure"] != measure:
            continue
        if measure in ("last", "mins_since"):
            if w is not None and measure == "mins_since":
                pass
        else:
            if w is None or spec["window"] != w:
                continue
        score = 0
        if kinds:
            score += 6 if kinds == set(spec["types"]) else (-2 if kinds & set(spec["types"]) else -20)
        if key is not None:
            score += 4 if key == spec["key"] else -6
        score += 4 if filt == spec["filt"] else (-8 if (filt or spec["filt"]) else 0)
        score += 3 if inc == spec["inc"] else -5
        if field is not None and spec["field"] is not None:
            score += 4 if field == spec["field"] else -10
        if score > best_score:
            best, best_score = name, score
    if best is None or best_score < -4:
        return None
    return best


FEATURE_CUES = (r"\bnumber of\b|\bhow many\b|\btimes\b|\bdifferent\b|\bdistinct\b|\btotal\b|\bsum\b|\blargest\b|\bbiggest\b"
                r"|\bhighest\b|\bmaximum\b|minutes? ago|minutes? since|minutes? (?:have|has|had) passed|\blatest\b|\bmost recent\b"
                r"|\bprevious\b|\blast\b|\bminutes before\b|\bin the \d+ minutes\b|\bwithin the\b|\bcount\b|\balready (?:sent|made)\b"
                r"|\bswapped\b|\bfailed\b|\bpassword (?:was )?reset\b")


def _resolve_subject(subj, full, value, op, filters):
    t = subj.strip()
    f = full
    # built-ins tied to the payee
    if re.search(r"beneficiar", f) and re.search(r"minutes?", f) and re.search(r"payee|recipient|this account|counterparty", f):
        return "counterparty.mins_since_beneficiary_add"
    if re.search(r"first (?:paid|sent|paying)|first time (?:they|the customer) paid|since (?:they|the customer) first", f) and re.search(r"\bdays?\b", f):
        return "counterparty.first_seen_days"
    if re.search(r"confirmed|fraudster|known fraud", f) and not re.search(r"\bnumber of\b|\bhow many\b", f):
        return "counterparty.confirmed_fraud"
    if (re.search(r"never (?:paid|sent)|new payee|not (?:paid|sent) (?:them |this payee |that payee )?before|haven't paid|has not paid|first[- ]time payee|payee is new|never been paid", f)
            and not re.search(r"\btotal\b|\bsum\b|\bnumber of\b|\bhow many\b|\bminutes\b", f)):
        return "counterparty.is_new"
    # customer profile fields
    if re.search(r"last active|inactive|since (?:they were |the customer was )?last active|dormant|last activity", t):
        return "event.customer.last_active_days"
    if re.search(r"account (?:was |has been |had been )?(?:opened|open)|account age|age of (?:the|their) account|account is \S* ?days old|opened (?:their|the) account", t):
        return "event.customer.account_age_days"
    if re.search(r"percent|percentage|%|per ?cent", t) and re.search(r"monthly|month", t):
        return "txn.amount_pct_of_monthly_avg"
    if re.search(r"average monthly|monthly average|typical monthly|usual monthly|average (?:outgoing )?(?:amount )?(?:per|a|each) month", t):
        return "event.customer.avg_monthly_out"
    # features
    if re.search(FEATURE_CUES, f) and not re.search(r"\bhour\b", t):
        feat = _feature(f.replace("ormore", "or more").replace("orless", "or less"), filters)
        if feat is not None:
            return feat
        if re.search(r"\bminutes\b|\bnumber of\b|\bhow many\b|\btotal\b|\bdifferent\b|\blargest\b|\btimes\b", f):
            return None  # a feature the table does not define -> missing
    # built-ins
    if re.search(r"\bbalance\b|could still spend|available (?:money|funds|balance)|left in (?:the|their) account|can still spend", t):
        return "account.balance"
    if re.search(r"\bhour\b|o'?clock|clock", t):
        return "txn.hour"
    if re.search(r"\bhome\b|\busual (?:city|district|place|location)", t):
        if type(value) is str:
            return "event.customer.home_geo"
        return "txn.geo_is_home"
    # event fields
    for pat, kw in EVENT_FIELD_PATTERNS:
        if re.search(pat, t):
            if kw == "event.type":
                k = _kinds(t)
                if type(value) is str and op in ("eq", "neq"):
                    return kw
                if len(k) == 1:
                    return (kw, next(iter(k)))
                continue
            if kw in ENUM_FACTS and op is None:
                ev = _enum_in(t, kw)
                if ev is not None:
                    return (kw, ev)
            return kw
    k = _kinds(t)
    if len(k) == 1 and re.search(r"\bit(?:'s| is)\b|\bthis is\b|\bevent is\b", t):
        return ("event.type", next(iter(k)))
    return None


ENUM_FACTS = {"event.rail", "event.customer.segment", "event.entry_mode", "event.verdict"}


def _enum_in(t, kw):
    opts = {
        "event.rail": ["npsb", "beftn", "rtgs", "internal"],
        "event.customer.segment": ["student", "salaried", "business", "elderly", "expat family", "general"],
        "event.entry_mode": ["online", "point of sale", "pos", "in person", "in-store"],
        "event.verdict": ["fraud", "legit"],
    }[kw]
    for o in opts:
        if re.search(rf"\b{re.escape(o)}\b", t):
            if o in ("in person", "in-store"):
                return "POS"
            return ENUM_WORDS.get(o, o.upper())
    return None


EVENT_FIELD_PATTERNS = [
    (r"payee'?s? bank|bank of the payee|payee banks? with|receiving bank|counterparty'?s? bank|bank (?:the|of the) (?:payee|recipient)", "event.counterparty.bank"),
    (r"payee'?s? name|name of the payee|payee is named|payee called|counterparty'?s? name|recipient'?s? name", "event.counterparty.name"),
    (r"payee'?s? account|account of the payee|payee account|receiving account|counterparty'?s? account|recipient'?s? account|sent to (?:the )?account", "event.counterparty.account_id"),
    (r"first[_ ]seen|date (?:they|the customer) first paid", "event.counterparty.first_seen"),
    (r"beneficiary'?s? bank", "event.beneficiary.bank"),
    (r"beneficiary'?s? name", "event.beneficiary.name"),
    (r"beneficiary'?s? account|account (?:saved|added) as (?:a )?(?:payee|beneficiary)", "event.beneficiary.account_id"),
    (r"merchant'?s? country|country of the merchant|merchant (?:is )?(?:located|based|registered) in|merchant country", "event.merchant.country"),
    (r"merchant'?s? category|merchant category|what the merchant sells|kind of merchant|type of merchant|merchant sells", "event.merchant.category"),
    (r"\bmerchant\b", "event.merchant.id"),
    (r"biller|kind of bill|bill category|type of bill|bill is for|what kind of bill", "event.biller_category"),
    (r"entry mode|\bonline\b|point of sale|\bpos\b|in person|in-store|how the card was used", "event.entry_mode"),
    (r"\brail\b|sent (?:by|over|via|through|on|using)|\bnpsb\b|\bbeftn\b|\brtgs\b|\binternal\b|goes (?:by|over|via)|made (?:by|over|via)", "event.rail"),
    (r"\bmemo\b|\bnote\b|\bmessage\b|reference text|description", "event.memo"),
    (r"\bagent\b", "event.agent_id"),
    (r"card (?:id|used|number)|the card is|which card", "event.card_id"),
    (r"source country|country (?:the |it |money |remittance )?came from|remittance (?:came|comes|was sent) from|sent from abroad|from which country", "event.source_country"),
    (r"salary (?:was |is )?paid by|who paid the salary|\bemployer\b|\bsource\b|paid the salary", "event.source"),
    (r"reset method|how the password was reset|\bmethod\b", "event.method"),
    (r"old device|previous device|device before", "event.old_device_id"),
    (r"new device|device after", "event.new_device_id"),
    (r"\bdevice\b|\bphone\b", "event.device_id"),
    (r"\bsegment\b|\belderly\b|\bstudents?\b|\bsalaried\b|\bbusiness customers?\b|\bexpat\b|\bgeneral customers?\b|customer is an? (?:student|salaried|business|elderly|general)", "event.customer.segment"),
    (r"age band|age group|\baged?\b|years old", "event.customer.age_band"),
    (r"customer'?s? id\b|customer id|customer identifier|the customer is «|customer «", "event.customer.id"),
    (r"\bcity\b|\bdistrict\b|\blocation\b|\bplace\b|where (?:the|this|it) .*(?:made|happened|done)|\bgeo\b|made (?:from|in)|happened in|\bfrom «|\bin «", "event.geo"),
    (r"\bverdict\b", "event.verdict"),
    (r"event type|type of (?:the )?event|kind of event|\bit(?:'s| is) an? |\bthis is an? |event is an? ", "event.type"),
    (r"\bamount\b|how much|\bvalue\b|\bsize\b|\btaka\b", "event.amount"),
    (r"account id|own account|their account is|the account is|from account|account «", "event.account_id"),
    (r"login (?:worked|succeeded|was successful)|\bsuccess", "event.success"),
    (r"ref(?:erenced)? seq|refers to", "event.ref_seq"),
]


def compiled_to_json(c):
    """Debug helper: compiled condition tuple -> RL §1.1 JSON shape."""
    kind = c[0]
    if kind == "leaf":
        return {"fact": c[1], "op": c[2], "value": c[3]}
    if kind in ("all", "any"):
        return {kind: [compiled_to_json(x) for x in c[1]]}
    return {"not": compiled_to_json(c[1])}
