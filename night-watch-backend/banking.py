"""Banking ledger: decision pipeline (Problem Statement 10.2), holds, verdicts, freezes.
All functions are synchronous and are only called while the session lock is held."""
import logging

import integration
from models import MONEY_IN

log = logging.getLogger("nightwatch.banking")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ack() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def hour_key(ts: str) -> str:
    """Dhaka-clock hour of an event. Timestamps are always +06:00, so slice."""
    return ts[:13]


def _fmt(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _explain(decision, matched, reasons, facts, note=None):
    if note:
        return note
    head = f"{decision} by {', '.join(matched)} ({', '.join(reasons)})" if matched \
        else f"{decision} by default ({', '.join(reasons)})"
    fs = ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())
    return f"{head}; facts: {fs}." if fs else head + "."


def _money_body(decision, reasons, matched, actions, balance, explanation, facts=None):
    body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions, "balance_after": balance, "explanation": explanation}
    if facts is not None:
        body["facts"] = facts
    return body


def process_money(session, ev: dict) -> dict:
    acct, amount, seq = ev["account_id"], ev["amount"], ev["seq"]
    bal = session.balances

    # 1. money coming in
    if ev["type"] in MONEY_IN:
        bal[acct] += amount
        return _money_body("APPROVE", ["NONE"], [], [], bal[acct],
                           f"APPROVE: {ev['type']} of {amount} credited to {acct}; no rules apply to incoming money.")

    # 2. frozen account
    if acct in session.frozen:
        return _money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], bal[acct],
                           f"DECLINE: account {acct} is frozen.")

    # 3. funds
    if bal[acct] < amount:
        return _money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], bal[acct],
                           f"DECLINE: available balance {bal[acct]} is lower than amount {amount}.")

    # 4. rule engine
    if session.compiled is None:   # failed SESSION_START compile: rules default only
        d = session.fallback_default
        result = {"decision": d["decision"], "reason_codes": [d["reason"]], "matched_rules": [],
                  "freeze": False, "explanation": None, "facts": {}}
    else:
        try:
            facts = integration.calculate_facts(ev, session.state)
            result = integration.evaluate_rules(ev, facts, session.compiled)
        except Exception:
            log.exception("rule engine failed on %s seq %s; using default", session.session_id, seq)
            d = session.compiled.get("default") if isinstance(session.compiled, dict) else None
            d = d if isinstance(d, dict) and "decision" in d else session.fallback_default
            result = {"decision": d["decision"], "reason_codes": [d.get("reason", "NONE")],
                      "matched_rules": [], "freeze": False, "explanation": None, "facts": {}}
    decision = result["decision"]
    reasons = result["reason_codes"]
    matched = result["matched_rules"]
    facts_out = result["facts"]
    note = result["explanation"]

    # 5. hold capacity
    hk = hour_key(ev["ts"])
    if decision == "HOLD" and session.hold_counts.get(hk, 0) >= session.hold_capacity:
        decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        note = None
        extra = " (HOLD turned into APPROVE: this hour's analyst capacity was used up)"
    else:
        extra = ""

    # 6. freeze
    actions = []
    if decision == "DECLINE" and result["freeze"]:
        actions = [{"type": "FREEZE", "account_id": acct}]
        session.frozen.add(acct)

    # 7. apply and store
    if decision == "APPROVE":
        bal[acct] -= amount
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
            _credit_internal(session, ev["counterparty"]["account_id"], amount)
    elif decision == "HOLD":
        bal[acct] -= amount
        session.hold_counts[hk] = session.hold_counts.get(hk, 0) + 1
        internal = ev["counterparty"]["account_id"] if (
            ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL") else None
        session.holds[seq] = {"account_id": acct, "amount": amount, "internal_to": internal,
                              "status": "open"}
    explanation = _explain(decision, matched, reasons, facts_out, note)
    if extra:
        explanation = explanation.rstrip(".") + extra + "."
    return _money_body(decision, reasons, matched, actions, bal[acct], explanation, facts_out)


def _credit_internal(session, target: str, amount: int):
    if target in session.balances:
        session.balances[target] += amount


def process_verdict(session, ev: dict) -> dict:
    ref = ev["ref_seq"]
    rec = session.processed.get(ref)
    orig = session.events.get(ref)
    if rec is not None and orig is not None and rec.status == 200:
        if ev["verdict"] == "FRAUD" and orig["type"] == "TRANSFER":
            session.confirmed_fraud.add(orig["counterparty"]["account_id"])
        hold = session.holds.get(ref)
        if hold and hold["status"] == "open" and rec.body.get("decision") == "HOLD":
            if ev["verdict"] == "FRAUD":
                session.balances[hold["account_id"]] += hold["amount"]   # released
                hold["status"] = "released"
            else:                                                      # LEGIT: captured
                hold["status"] = "captured"
                if hold["internal_to"]:
                    _credit_internal(session, hold["internal_to"], hold["amount"])
    return ack()
