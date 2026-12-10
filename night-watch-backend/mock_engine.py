"""MOCK rule engine + feature engine, used ONLY for developing/testing the backend
when the real rule_engine.py / features.py are not available.

It cannot read English. A mock rule must carry an already-compiled form:
    {"id","priority","enabled","text","when":{...},"then":{...},"stop":bool}
A rule with only "text" compiles to a rule that never matches.
Ruleset version "FAIL" raises (to test 422 COMPILATION_FAILED).
"""
import unicodedata

OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
NEVER = {"fact": "__never__", "op": "eq", "value": True}


def compile_rules(ruleset: dict) -> dict:
    if not isinstance(ruleset, dict) or ruleset.get("version") == "FAIL":
        raise ValueError("mock compile failure")
    default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    rules = []
    for r in ruleset.get("rules", []):
        if not r.get("enabled", True):
            continue
        if "when" in r:
            rules.append({"id": r["id"], "priority": r.get("priority", 0), "when": r["when"],
                          "then": r.get("then", {}), "stop": bool(r.get("stop", False))})
        else:
            rules.append({"id": r["id"], "priority": r.get("priority", 0), "when": NEVER,
                          "then": dict(default), "stop": False})
    rules.sort(key=lambda r: (r["priority"], r["id"]))
    return {"default": default, "rules": rules}


# ------------------------------------------------------------------ facts
def _ep(e):
    if "_epoch" in e:
        return e["_epoch"]
    from datetime import datetime
    return int(datetime.fromisoformat(e["ts"]).timestamp())


def calculate_facts(event: dict, session_state: dict) -> dict:
    hist = session_state["history"]
    t = _ep(event)
    acct = event.get("account_id")
    cust = event["customer"]["id"]
    f = {"account.balance": session_state["balances"].get(acct)}
    sims = [h for h in hist if h["type"] == "SIM_SWAP" and h["customer"]["id"] == cust]
    f["f.mins_since_sim_swap"] = (t - _ep(sims[-1])) // 60 if sims else None
    if event["type"] == "TRANSFER":
        f["counterparty.is_new"] = event["counterparty"]["first_seen"] is None
        f["counterparty.confirmed_fraud"] = (
            event["counterparty"]["account_id"] in session_state["confirmed_fraud_payees"])
    f["f.out_count_10m"] = sum(
        1 for h in hist if h["type"] in OUT_TYPES and h.get("account_id") == acct
        and t - 600 <= _ep(h) <= t)
    f["f.failed_logins_45m"] = sum(
        1 for h in hist if h["type"] == "LOGIN" and h["customer"]["id"] == cust
        and h.get("success") is False and t - 2700 <= _ep(h) <= t)
    return f


# ----------------------------------------------------------------- evaluator
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _leaf(op, fact, value):
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    if op == "eq":
        return type(fact) is type(value) and fact == value
    if op == "neq":
        return type(fact) is type(value) and fact != value
    if op in ("gt", "gte", "lt", "lte"):
        if not _num(fact) or not _num(value):
            return False
        return {"gt": fact > value, "gte": fact >= value, "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(type(x) is type(fact) and x == fact for x in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        n = lambda s: unicodedata.normalize("NFC", s).lower()
        return any(n(x) in n(fact) for x in value if isinstance(x, str))
    return False


def _lookup(name, event, facts):
    if name.startswith("event."):
        cur = event
        for part in name[6:].split("."):
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        return cur
    return facts.get(name)


def _holds(c, event, facts):
    if "all" in c:
        return all(_holds(x, event, facts) for x in c["all"])
    if "any" in c:
        return any(_holds(x, event, facts) for x in c["any"])
    if "not" in c:
        return not _holds(c["not"], event, facts)
    return _leaf(c["op"], _lookup(c["fact"], event, facts), c.get("value"))


def _names(c, out):
    if "all" in c or "any" in c:
        for x in c.get("all", []) + c.get("any", []):
            _names(x, out)
    elif "not" in c:
        _names(c["not"], out)
    elif not c["fact"].startswith(("event.", "__")):
        out.add(c["fact"])


def evaluate_rules(event: dict, facts: dict, compiled_rules: dict) -> dict:
    default = compiled_rules["default"]
    decision, reason = default["decision"], default["reason"]
    matched, freeze, read = [], False, set()
    for r in compiled_rules["rules"]:
        _names(r["when"], read)
    for r in compiled_rules["rules"]:
        if _holds(r["when"], event, facts):
            matched.append(r["id"])
            decision, reason = r["then"]["decision"], r["then"]["reason"]
            if decision == "DECLINE" and r["then"].get("freeze"):
                freeze = True
            if r["stop"]:
                break
    return {
        "decision": decision,
        "reason_codes": [reason],
        "matched_rules": matched,
        "freeze": freeze,
        "facts": {k: facts.get(k) for k in sorted(read)},
    }
