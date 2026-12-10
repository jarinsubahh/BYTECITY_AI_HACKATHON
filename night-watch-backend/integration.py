"""The ONE place where the backend talks to the rule/feature engine.

Expected modules from the second developer (project root):
    rule_engine.py : compile_rules(ruleset: dict) -> dict
                     evaluate_rules(event: dict, facts: dict, compiled_rules: dict) -> dict
    features.py    : calculate_facts(event: dict, session_state: dict) -> dict

If they are missing (ImportError) we fall back to mock_engine.py.
Everything the engine returns is passed through normalize_result() so small
shape differences are absorbed here and nowhere else.
"""
import logging
import os

log = logging.getLogger("nightwatch.integration")

_impl = {}
USING_MOCK = True


def _load_mock():
    import mock_engine as m
    _impl.update(compile=m.compile_rules, facts=m.calculate_facts, evaluate=m.evaluate_rules)


def real_available() -> bool:
    try:
        import rule_engine, features  # noqa: F401
        return hasattr(rule_engine, "compile_rules") and hasattr(rule_engine, "evaluate_rules") \
            and hasattr(features, "calculate_facts")
    except ImportError:
        return False


def use_mock():
    global USING_MOCK
    _load_mock()
    USING_MOCK = True


def use_real() -> bool:
    """Switch to the real engine if importable. Returns True on success."""
    global USING_MOCK
    if not real_available():
        return False
    from rule_engine import compile_rules, evaluate_rules
    from features import calculate_facts
    _impl.update(compile=compile_rules, facts=calculate_facts, evaluate=evaluate_rules)
    USING_MOCK = False
    return True


if os.environ.get("NIGHT_WATCH_FORCE_MOCK") == "1" or not use_real():
    use_mock()
log.info("rule engine: %s", "MOCK" if USING_MOCK else "REAL")


# ------------------------------------------------------------ public wrappers
def compile_rules(ruleset: dict) -> dict:
    out = _impl["compile"](ruleset)
    if out is None:
        raise ValueError("compile_rules returned None")
    return out


def calculate_facts(event: dict, session_state: dict) -> dict:
    return _impl["facts"](event, session_state) or {}


def evaluate_rules(event: dict, facts: dict, compiled: dict) -> dict:
    return normalize_result(_impl["evaluate"](event, facts, compiled), facts)


def normalize_result(raw: dict, all_facts: dict) -> dict:
    """Turn whatever the evaluator returned into the backend's canonical shape:
    {decision, reason_codes, matched_rules, freeze, explanation|None, facts}"""
    decision = str(raw.get("decision", "APPROVE")).upper()
    reasons = raw.get("reason_codes")
    if not reasons:
        r = raw.get("reason")
        reasons = [r] if r else ["NONE"]
    freeze = bool(raw.get("freeze") or raw.get("freeze_instructions"))
    for a in raw.get("actions") or []:
        if isinstance(a, dict) and a.get("type") == "FREEZE":
            freeze = True
    if "facts" in raw and isinstance(raw["facts"], dict):
        facts = raw["facts"]
    else:  # evaluator did not filter: never echo event.* fields
        facts = {k: v for k, v in all_facts.items() if not k.startswith("event.")}
    return {
        "decision": decision,
        "reason_codes": list(reasons),
        "matched_rules": list(raw.get("matched_rules") or raw.get("matched") or []),
        "freeze": freeze,
        "explanation": raw.get("explanation"),
        "facts": facts,
    }
