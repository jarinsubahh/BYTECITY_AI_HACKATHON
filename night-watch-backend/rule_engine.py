"""English rule compiler and evaluator for the published Night Watch rule language."""

import re
import unicodedata


DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
}

# Ordered specifically so more specific phrases match before broader ones.
FACT_ALIASES = [
    # Built-in facts
    ("counterparty.mins_since_beneficiary_add", [
        r"since.*added.*beneficiar",
        r"beneficiary.*added.*minutes",
        r"minutes.*beneficiar",
        r"since.*beneficiar",
    ]),
    ("counterparty.confirmed_fraud", [
        r"confirmed.*fraud",
        r"analysts.*confirmed.*payee",
        r"payee.*fraudster",
    ]),
    ("counterparty.first_seen_days", [
        r"how many days.*first paid",
        r"days ago.*first paid",
        r"first paid.*days",
    ]),
    ("counterparty.is_new", [
        r"never paid before",
        r"has never paid",
        r"have never paid",
        r"payee.*never paid",
        r"payee is new",
        r"new payee",
    ]),
    ("account.balance", [
        r"available balance",
        r"could still spend",
        r"account(?:'s)? balance",
    ]),
    ("txn.hour", [
        r"hour.*(?:clock|dhaka)",
        r"clock in dhaka",
        r"txn\.hour",
    ]),
    ("txn.geo_is_home", [
        r"geo is.*home",
        r"location is.*(?:home|usual)",
        r"same as.*(?:home|usual)",
        r"customer's usual city",
    ]),
    ("txn.amount_pct_of_monthly_avg", [
        r"percent(?:age)? of.*monthly",
        r"monthly average",
        r"average monthly outgoing",
    ]),

    # Historical features (specific / inclusive variants first)
    ("f.mins_since_sim_swap", [
        r"latest sim swap",
        r"sim was swapped",
        r"sim swap.*minutes",
        r"since.*sim swap",
        r"sim swap",
    ]),
    ("f.mins_since_device_change", [
        r"since.*device change",
        r"latest.*device change.*minutes",
        r"device change.*minutes",
        r"device was changed.*minutes",
    ]),
    ("f.mins_since_fail", [
        r"since.*failed login",
        r"latest failed login.*minutes",
        r"last failed login.*minutes",
    ]),
    ("f.mins_since_login", [
        r"since.*successful login",
        r"latest successful login.*minutes",
        r"last successful login.*minutes",
    ]),
    ("f.mins_since_out", [
        r"since.*outgoing payment",
        r"latest outgoing payment.*minutes",
        r"last outgoing payment.*minutes",
    ]),
    ("f.mins_since_reset", [
        r"since.*password reset",
        r"latest password reset.*minutes",
        r"last password reset.*minutes",
    ]),
    ("f.new_device", [
        r"new device.*latest.*device change",
        r"latest.*device change.*new device",
        r"latest.*new device",
    ]),
    ("f.last_reset_method", [
        r"method of.*latest.*password reset",
        r"latest.*password reset.*method",
    ]),
    ("f.last_out_memo", [
        r"memo of.*latest.*(?:transfer|cash-out).*(?:transfer|cash-out)",
        r"latest.*memo.*(?:transfers or mfs|transfer or mfs)",
    ]),
    ("f.last_memo", [
        r"memo of.*latest.*transfer",
        r"latest.*memo.*transfer",
    ]),

    # Failed logins (only 20, 25, 30, 45, 60 exist in Keyword Table)
    ("f.failed_logins_20m", [r"failed.{0,60}log(?:ged)?\s*in.{0,80}\b20\s+minutes\b"]),
    ("f.failed_25m", [r"failed.{0,60}log(?:ged)?\s*in.{0,80}\b25\s+minutes\b"]),
    ("f.failed_logins_30m", [r"failed.{0,60}log(?:ged)?\s*in.{0,80}\b30\s+minutes\b"]),
    ("f.failed_logins_45m", [r"failed.{0,60}log(?:ged)?\s*in.{0,80}\b45\s+minutes\b"]),
    ("f.failed_logins_60m", [r"failed.{0,60}log(?:ged)?\s*in.{0,80}\b60\s+minutes\b"]),
    ("f.dev_fail_30m", [r"failed.{0,60}log(?:ged)?\s*in.{0,80}same device.{0,60}\b30\s+minutes\b"]),

    # Outgoing sums (inclusive & new-payee variants BEFORE standard sums)
    ("f.out_sum_30m_inc", [
        r"(?:sum|total).{0,80}outgoing.{0,120}\b30\s+minutes\b.{0,80}(?:including|current|also counts)",
        r"outgoing.{0,120}\b30\s+minutes\b.{0,80}(?:sum|total).{0,80}(?:including|current|also counts)",
    ]),
    ("f.out_new_sum_90m", [
        r"(?:sum|total).{0,100}transfers.{0,120}(?:never paid|first_seen|new payee).{0,80}\b90\s+minutes\b",
        r"transfers.{0,120}(?:never paid|first_seen|new payee).{0,80}\b90\s+minutes\b.{0,60}(?:sum|total)",
    ]),
    ("f.out_sum_15m", [r"(?:sum|total).{0,80}outgoing.{0,120}\b15\s+minutes\b"]),
    ("f.out_sum_30m", [r"(?:sum|total).{0,80}outgoing.{0,120}\b30\s+minutes\b"]),
    ("f.out_sum_60m", [r"(?:sum|total).{0,80}outgoing.{0,120}\b60\s+minutes\b"]),
    ("f.out_sum_90m", [r"(?:sum|total).{0,80}outgoing.{0,120}\b90\s+minutes\b"]),

    # Outgoing counts (only 10, 15, 20, 25, 30, 60 exist in Keyword Table)
    ("f.out_count_10m", [r"outgoing payments?.{0,140}\b10\s+minutes\b"]),
    ("f.out_count_15m", [r"outgoing payments?.{0,140}\b15\s+minutes\b"]),
    ("f.out_count_20m", [r"outgoing payments?.{0,140}\b20\s+minutes\b"]),
    ("f.out_count_25m", [r"outgoing payments?.{0,140}\b25\s+minutes\b"]),
    ("f.out_count_30m", [r"outgoing payments?.{0,140}\b30\s+minutes\b"]),
    ("f.out_cnt_60m", [r"outgoing payments?.{0,140}\b60\s+minutes\b"]),

    # Card features
    ("f.card_max_120m", [r"(?:largest|maximum|highest).{0,60}card.{0,80}\b120\s+minutes\b"]),
    ("f.card_max_30m", [r"(?:largest|maximum|highest).{0,60}card.{0,80}\b30\s+minutes\b"]),
    ("f.small_card_10m", [
        r"card payments?.{0,100}(?:at most 100|100 taka or less|no more than 100).{0,80}\b10\s+minutes\b",
        r"small.{0,40}card.{0,80}\b10\s+minutes\b",
    ]),
    ("f.card_cnt_5m", [r"card payments?.{0,80}\b5\s+minutes\b"]),
    ("f.card_count_10m", [r"card payments?.{0,80}\b10\s+minutes\b"]),
    ("f.card_txn_15m", [r"card payments?.{0,80}\b15\s+minutes\b"]),
    ("f.card_30m", [r"card payments?.{0,80}\b30\s+minutes\b"]),

    # Bills, MFS cashouts, transfers, devices, counterparties
    ("f.bills_20m", [r"bill payments?.{0,80}\b20\s+minutes\b"]),
    ("f.cash_max_45m", [r"(?:largest|maximum|highest).{0,60}cash-out.{0,80}\b45\s+minutes\b"]),
    ("f.cash_count_60m", [r"cash-outs?.{0,80}same customer.{0,80}\b60\s+minutes\b"]),
    ("f.cashouts_10m", [r"cash-outs?.{0,80}\b10\s+minutes\b"]),
    ("f.agents_90m", [r"different.{0,40}(?:mfs )?agents?.{0,80}\b90\s+minutes\b"]),
    ("f.cust_amt_60m", [r"(?:sum|total).{0,80}(?:transfers or logins|logins or transfers).{0,80}\b60\s+minutes\b"]),
    ("f.dev_big_60m", [r"same device.{0,100}10000.{0,80}\b60\s+minutes\b"]),
    ("f.dev_people_60m", [r"different.{0,40}(?:customers|people).{0,80}same device.{0,80}\b60\s+minutes\b"]),
    ("f.devices_60m", [r"different.{0,40}devices?.{0,80}\b60\s+minutes\b"]),
    ("f.tr_max_60m", [r"(?:largest|maximum|highest).{0,60}transfer.{0,80}\b60\s+minutes\b"]),
    ("f.senders_15m", [r"different.{0,60}(?:accounts|senders|payers).{0,80}payee.{0,80}\b15\s+minutes\b"]),
    ("f.cp_senders_30m", [r"different.{0,60}(?:accounts|senders|payers).{0,80}payee.{0,80}\b30\s+minutes\b"]),
    ("f.senders_to_cp_60m", [
        r"different.{0,60}(?:accounts|senders|payers).{0,80}payee.{0,80}\b60\s+minutes\b.{0,80}(?:including|current|also counts)",
    ]),
    ("f.payers_60m", [r"different.{0,60}(?:accounts|senders|payers).{0,80}payee.{0,80}\b60\s+minutes\b"]),
]

EVENT_FIELDS = [
    ("event.customer.account_age_days", [r"account.*(?:opened|age).*days", r"account_age_days"]),
    ("event.customer.last_active_days", [r"last active.*days", r"last_active_days"]),
    ("event.customer.avg_monthly_out", [r"average monthly.*outgoing", r"avg_monthly_out"]),
    ("event.customer.home_geo", [r"home geo", r"usual city", r"usual district"]),
    ("event.customer.segment", [r"customer(?:'s)? segment", r"segment is", r"elderly customer", r"student customer", r"salaried customer", r"business customer", r"expat family", r"general customer"]),
    ("event.customer.age_band", [r"age band", r"aged \d+"]),
    ("event.customer.id", [r"customer(?:'s)? id", r"customer\.id"]),
    ("event.counterparty.account_id", [r"payee(?:'s)? account", r"counterparty(?:'s)? account"]),
    ("event.counterparty.bank", [r"payee(?:'s)? bank", r"counterparty(?:'s)? bank"]),
    ("event.counterparty.name", [r"payee(?:'s)? name", r"counterparty(?:'s)? name"]),
    ("event.counterparty.first_seen", [r"first_seen", r"date.*first paid"]),
    ("event.beneficiary.account_id", [r"beneficiary(?:'s)? account", r"saved payee(?:'s)? account"]),
    ("event.beneficiary.bank", [r"beneficiary(?:'s)? bank"]),
    ("event.beneficiary.name", [r"beneficiary(?:'s)? name"]),
    ("event.merchant.category", [r"merchant(?:'s)? category", r"what the merchant sells"]),
    ("event.merchant.country", [r"merchant(?:'s)? country"]),
    ("event.merchant.id", [r"merchant(?:'s)? id"]),
    ("event.amount", [r"\bamount\b", r"\btaka\b"]),
    ("event.account_id", [r"own account", r"account_id"]),
    ("event.geo", [r"event(?:'s)? geo", r"where.*event was made", r"\bgeo\b"]),
    ("event.device_id", [r"device used", r"device_id", r"\bdevice\b"]),
    ("event.rail", [r"sent by", r"transfer rail", r"\brail\b"]),
    ("event.memo", [r"\bmemo\b"]),
    ("event.agent_id", [r"mfs agent", r"agent_id", r"\bagent\b"]),
    ("event.card_id", [r"card used", r"card_id", r"\bcard\b"]),
    ("event.entry_mode", [r"entry mode", r"point of sale", r"\bonline\b", r"\bpos\b"]),
    ("event.biller_category", [r"biller category", r"kind of bill"]),
    ("event.source_country", [r"remittance.*country", r"source country"]),
    ("event.source", [r"salary.*source", r"who paid the salary"]),
    ("event.success", [r"login.*(?:succeeded|worked|success|successful)"]),
    ("event.old_device_id", [r"old device", r"device before the change"]),
    ("event.new_device_id", [r"new device", r"device after the change"]),
    ("event.method", [r"reset method", r"password was reset"]),
    ("event.ref_seq", [r"reference seq", r"ref_seq"]),
    ("event.verdict", [r"analyst(?:'s)? verdict", r"\bverdict\b"]),
    ("event.type", [r"event type", r"it's a transfer", r"it is a transfer"]),
]


def _find_fact(clause: str):
    lower = clause.lower()
    # Check if an unsupported window was requested for a windowed feature
    m_win = re.search(r"\b(\d+)\s+minutes\b", lower)
    if m_win:
        mins = int(m_win.group(1))
        if re.search(r"failed.{0,40}log", lower) and mins not in (20, 25, 30, 45, 60):
            return "__unknown__"
        if re.search(r"outgoing payments?", lower) and "last outgoing" not in lower and "since" not in lower:
            if re.search(r"\b(?:sum|total)\b", lower) and mins not in (15, 30, 60, 90):
                return "__unknown__"
            if not re.search(r"\b(?:sum|total)\b", lower) and mins not in (10, 15, 20, 25, 30, 60):
                return "__unknown__"

    for fact, patterns in FACT_ALIASES:
        if any(re.search(p, lower, re.I) for p in patterns):
            return fact

    for fact, patterns in EVENT_FIELDS:
        if any(re.search(p, lower, re.I) for p in patterns):
            return fact

    return "__unknown__"


def _extract_quoted(text: str) -> list[str]:
    return re.findall(r'"([^"]*)"', text)


def _extract_target_number(clause: str):
    """Extract the comparison threshold number, ignoring window durations like 'in the 45 minutes'."""
    cleaned = re.sub(r"\bin\s+the\s+\d+\s+minutes\b", " ", clause, flags=re.I)
    cleaned = re.sub(r"\b\d+\s+minutes\s+before\b", " ", cleaned, flags=re.I)
    nums = re.findall(r"(?<![\w-])(-?\d+)(?!\s*-\s*\d)", cleaned)
    if not nums:
        nums = re.findall(r"(?<![\w-])(-?\d+)", clause)
    if not nums:
        return None
    # For "swapped 60 minutes ago or less", the threshold is 60
    return int(nums[-1])


def _extract_typed_value(clause: str):
    lower = clause.lower()
    m_num = re.search(r"\bthe number\s+(-?\d+)\b", lower)
    if m_num:
        return int(m_num.group(1))
    m_str = re.search(r'\bthe string\s+"([^"]*)"', clause)
    if m_str:
        return m_str.group(1)

    quoted = _extract_quoted(clause)
    if quoted:
        return quoted[0]

    if re.search(r"\btrue\b", lower):
        return True
    if re.search(r"\bfalse\b", lower):
        return False
    if re.search(r"\bnull\b", lower):
        return None

    enum_map = [
        ("NPSB", [r"\bnpsb\b"]),
        ("BEFTN", [r"\bbeftn\b"]),
        ("RTGS", [r"\brtgs\b"]),
        ("INTERNAL", [r"\binternal\b"]),
        ("ONLINE", [r"\bonline\b"]),
        ("POS", [r"\bpos\b", r"point of sale"]),
        ("STUDENT", [r"\bstudent\b"]),
        ("SALARIED", [r"\bsalaried\b"]),
        ("BUSINESS", [r"\bbusiness\b"]),
        ("ELDERLY", [r"\belderly\b"]),
        ("EXPAT_FAMILY", [r"expat family", r"\bexpat_family\b"]),
        ("GENERAL", [r"\bgeneral\b"]),
        ("18-25", [r"18-25", r"aged 18 to 25"]),
        ("26-35", [r"26-35", r"aged 26 to 35"]),
        ("36-45", [r"36-45", r"aged 36 to 45"]),
        ("46-59", [r"46-59", r"aged 46 to 59"]),
        ("60+", [r"60\+", r"aged 60 or more"]),
        ("FRAUD", [r"\bfraud\b"]),
        ("LEGIT", [r"\blegit\b"]),
    ]
    for val, pats in enum_map:
        if any(re.search(p, lower, re.I) for p in pats):
            return val

    return _extract_target_number(clause)


def _extract_list_values(clause: str) -> list:
    quoted = _extract_quoted(clause)
    if quoted:
        return quoted
    enums = re.findall(
        r"\b(NPSB|BEFTN|RTGS|INTERNAL|ONLINE|POS|STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL|18-25|26-35|36-45|46-59|60\+|FRAUD|LEGIT)\b",
        clause,
    )
    if enums:
        return enums
    nums = [int(x) for x in re.findall(r"(?<![\w-])(-?\d+)", clause)]
    return nums


def _parse_leaf(clause: str) -> dict:
    lower = clause.lower().strip()
    if "empty list of conditions" in lower:
        return {"any": []} if "never true" in lower or "any" in lower else {"all": []}

    fact = _find_fact(clause)

    if re.search(r"\bis missing or null\b|\bmissing or null\b", lower):
        return {"fact": fact, "op": "is_missing"}

    if "empty list of values" in lower:
        op = "not_in" if ("none of" in lower or "not in" in lower) else "in"
        return {"fact": fact, "op": op, "value": []}

    if re.search(r"\bcontains any of\b|\bcontains any\b", lower):
        return {"fact": fact, "op": "contains_any", "value": _extract_quoted(clause)}

    if re.search(r"\bis none of\b|\bnone of these\b", lower):
        return {"fact": fact, "op": "not_in", "value": _extract_list_values(clause)}

    if re.search(r"\bis one of\b|\bone of these\b", lower):
        return {"fact": fact, "op": "in", "value": _extract_list_values(clause)}

    if re.search(r"\bis not equal to\b|\bis something other than\b|\bnot equal to\b", lower):
        return {"fact": fact, "op": "neq", "value": _extract_typed_value(clause)}

    # "aged 60 or more" is an enum value "60+", not numeric gte 60.
    if fact == "event.customer.age_band" and re.search(r"aged 60 or more|60\+", lower):
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}

    n = _extract_target_number(clause)
    if re.search(r"\bat least\b|\bor more\b|\bno fewer than\b", lower):
        return {"fact": fact, "op": "gte", "value": n}
    if re.search(r"\bno more than\b|\bor less\b|\bat most\b", lower):
        return {"fact": fact, "op": "lte", "value": n}
    if re.search(r"\bmore than\b|\bgreater than\b", lower):
        return {"fact": fact, "op": "gt", "value": n}
    if re.search(r"\bless than\b|\blower than\b", lower):
        return {"fact": fact, "op": "lt", "value": n}

    if fact == "counterparty.is_new" and re.search(r"never paid|payee is new|new payee", lower):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}

    if fact == "event.type" and re.search(r"\btransfer\b", lower):
        return {"fact": "event.type", "op": "eq", "value": "TRANSFER"}

    val = _extract_typed_value(clause)
    if val is not None:
        return {"fact": fact, "op": "eq", "value": val}
    return {"fact": fact, "op": "eq", "value": True}


def _mask_non_logical(text: str):
    """Protect quoted strings, parenthetical lists, and phrases like 'or more' before boolean splitting."""
    placeholders = []

    def stash(m):
        idx = len(placeholders)
        placeholders.append(m.group(0))
        return f"__PH{idx}__"

    s = re.sub(r'"[^"]*"', stash, text)
    s = re.sub(r"\([^()]*\)", stash, s)
    non_bool_phrases = [
        r"\bor more\b",
        r"\bor less\b",
        r"\bmissing or null\b",
        r"\btransfers or MFS cash-outs\b",
        r"\btransfers or logins\b",
        r"\blogins or transfers\b",
        r"\bcard payments or bill payments\b",
        r"\btransfers,\s*MFS cash-outs,\s*card payments or bill payments\b",
        r"\ba transfer,\s*MFS cash-out,\s*card payment or bill payment\b",
    ]
    for pat in non_bool_phrases:
        s = re.sub(pat, stash, s, flags=re.I)
    return s, placeholders


def _unmask(text: str, placeholders: list[str]) -> str:
    for _ in range(3):
        text = re.sub(r"__PH(\d+)__", lambda m: placeholders[int(m.group(1))], text)
    return text


def _parse_expr(masked: str, placeholders: list[str]) -> dict:
    s = masked.strip(" ,.:;")
    if not s:
        return {"all": []}

    # Strip leading "if " or "when "
    s = re.sub(r"^(?:if|when)\s+", "", s, flags=re.I).strip(" ,.:;")

    # Handle "it is not the case that <rest>" when it wraps the whole expression
    m_not_whole = re.match(r"^(?:it is )?not the case that\s+(.+)$", s, flags=re.I)
    if m_not_whole:
        return {"not": _parse_expr(m_not_whole.group(1), placeholders)}

    # Handle explicit group headers: "all of these: ..." / "three things come together: ..."
    m_all_hdr = re.match(
        r"^(?:all of these|three things(?: come together)?|two things(?: come together)?|four things(?: come together)?)\s*:\s*(.+)$",
        s,
        flags=re.I,
    )
    if m_all_hdr:
        parts = re.split(r",\s*(?:and\s+)?|\band\b", m_all_hdr.group(1), flags=re.I)
        children = [_parse_expr(p, placeholders) for p in parts if p.strip(" ,.:;")]
        return {"all": children}

    m_any_hdr = re.match(r"^(?:any one of these|any of these)\s*:\s*(.+)$", s, flags=re.I)
    if m_any_hdr:
        parts = re.split(r",\s*(?:or\s+)?|\bor\b", m_any_hdr.group(1), flags=re.I)
        children = [_parse_expr(p, placeholders) for p in parts if p.strip(" ,.:;")]
        return {"any": children}

    # Split top-level ANDs when "either ... or ..." is embedded inside one of the AND branches
    if re.search(r"\beither\b", s, flags=re.I):
        idx = re.search(r"\beither\b", s, flags=re.I).start()
        before = s[:idx].strip(" ,.:;")
        after = s[idx + len("either"):].strip(" ,.:;")
        # Strip trailing conjunction from `before` (e.g., "... and on top of both of those")
        before = re.sub(r"(?:,?\s*\band\b(?:\s+on top of both of those)?)\s*$", "", before, flags=re.I).strip(" ,.:;")
        or_parts = re.split(r"\bor\b", after, flags=re.I)
        or_children = [_parse_expr(p, placeholders) for p in or_parts if p.strip(" ,.:;")]
        or_node = or_children[0] if len(or_children) == 1 else {"any": or_children}
        if before:
            left_node = _parse_expr(before, placeholders)
            if "all" in left_node:
                return {"all": left_node["all"] + [or_node]}
            return {"all": [left_node, or_node]}
        return or_node

    # Split by top-level OR
    or_parts = re.split(r"\bor\b", s, flags=re.I)
    if len(or_parts) > 1:
        children = [_parse_expr(p, placeholders) for p in or_parts if p.strip(" ,.:;")]
        return children[0] if len(children) == 1 else {"any": children}

    # Strip "both " prefix before splitting on "and"
    s = re.sub(r"^both\s+", "", s, flags=re.I)
    and_parts = re.split(r"\band\b", s, flags=re.I)
    if len(and_parts) > 1:
        children = [_parse_expr(p, placeholders) for p in and_parts if p.strip(" ,.:;")]
        return children[0] if len(children) == 1 else {"all": children}

    # Single leaf clause
    raw_clause = _unmask(s, placeholders)
    return _parse_leaf(raw_clause)


def _condition_from_text(text: str) -> dict:
    masked, placeholders = _mask_non_logical(text)
    return _parse_expr(masked, placeholders)


def compile_rules(ruleset):
    if not isinstance(ruleset, dict) or ruleset.get("version") == "FAIL":
        raise ValueError("cannot compile ruleset")
    default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    compiled = []
    for rule in ruleset.get("rules", []):
        if not rule.get("enabled", True):
            continue
        text = rule["text"]
        lower = text.lower()

        decision = "APPROVE"
        for word in ("decline", "hold", "approve"):
            if re.search(rf"\b{word}\b", lower):
                decision = word.upper()
                break

        reason = "NONE"
        reason_words = [
            ("ACCOUNT_TAKEOVER", "account takeover"),
            ("MULE_ACTIVITY", "mule activity"),
            ("SOCIAL_ENGINEERING_SCAM", "social engineering scam"),
            ("CARD_TESTING", "card testing"),
            ("DORMANT_REACTIVATION", "dormant reactivation"),
        ]
        for code, words in reason_words:
            if words in lower:
                reason = code
                break

        freeze = bool(re.search(r"freeze the account", lower))
        stop = bool(re.search(r"don.?t check any further rules", lower))

        # Isolate condition clause from outcome clause (outcome can be at start or end)
        cond_text = text
        # Case 1: "If/When <cond>, then <outcome>." or "<cond>, <approve|hold|decline> it ..."
        m_if_when = re.search(r"\b(?:if|when)\b\s+(.+)$", cond_text, flags=re.I)
        if m_if_when:
            cond_text = m_if_when.group(1)
        # Strip trailing outcome starting from ", then approve/hold/decline" or ", approve/hold/decline it"
        cond_text = re.split(
            r",?\s*(?:then\s+)?\b(?:approve|hold|decline)\s+it\b",
            cond_text,
            maxsplit=1,
            flags=re.I,
        )[0]
        # Strip trailing stop sentence if any
        cond_text = re.split(
            r"\.\s*(?:once that matches|if it matches|when it matches)?\s*,?\s*(?:don.?t check any further rules|keep checking the rest)",
            cond_text,
            maxsplit=1,
            flags=re.I,
        )[0]

        condition = _condition_from_text(cond_text)
        compiled.append({
            "id": rule["id"],
            "priority": rule.get("priority", 0),
            "when": condition,
            "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop,
        })
    compiled.sort(key=lambda r: (r["priority"], r["id"]))
    return {"default": default, "rules": compiled}


def _get_event(event, path):
    cur = event
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _is_number(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _leaf_matches(leaf, event, facts):
    op = leaf.get("op")
    name = leaf["fact"]
    if name == "__unknown__":
        fact = None
    elif name.startswith("event."):
        fact = _get_event(event, name[6:])
    else:
        fact = facts.get(name)

    if op == "is_missing":
        return fact is None

    value = leaf.get("value")
    if fact is None:
        return False

    if op == "eq":
        return type(fact) is type(value) and fact == value
    if op == "neq":
        return type(fact) is type(value) and fact != value
    if op in ("gt", "gte", "lt", "lte"):
        if not _is_number(fact) or not _is_number(value):
            return False
        return {
            "gt": fact > value,
            "gte": fact >= value,
            "lt": fact < value,
            "lte": fact <= value,
        }[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(type(v) is type(fact) and v == fact for v in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False

        def norm(s):
            return unicodedata.normalize("NFC", s).lower()

        haystack = norm(fact)
        return any(norm(x) in haystack for x in value if isinstance(x, str))
    return False


def _condition_matches(condition, event, facts):
    if "all" in condition:
        return all(_condition_matches(c, event, facts) for c in condition["all"])
    if "any" in condition:
        return any(_condition_matches(c, event, facts) for c in condition["any"])
    if "not" in condition:
        return not _condition_matches(condition["not"], event, facts)
    return _leaf_matches(condition, event, facts)


def _facts_read(condition, out):
    if "all" in condition:
        for c in condition["all"]:
            _facts_read(c, out)
    elif "any" in condition:
        for c in condition["any"]:
            _facts_read(c, out)
    elif "not" in condition:
        _facts_read(condition["not"], out)
    elif "fact" in condition:
        name = condition["fact"]
        if not name.startswith("event.") and not name.startswith("__"):
            out.add(name)


def evaluate_rules(event, facts, compiled):
    default = compiled["default"]
    DECISION_RANK = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
    matched_decisions = []
    reasons = []
    matched = []
    freeze = False
    read = set()

    rules = sorted(compiled["rules"], key=lambda r: (r["priority"], r["id"]))
    for rule in rules:
        _facts_read(rule["when"], read)

    for rule in rules:
        if _condition_matches(rule["when"], event, facts):
            matched.append(rule["id"])
            matched_decisions.append(rule["then"]["decision"])
            r_code = rule["then"]["reason"]
            if r_code != "NONE" and r_code not in reasons:
                reasons.append(r_code)
            if rule["then"].get("freeze") and rule["then"]["decision"] == "DECLINE":
                freeze = True
            if rule["stop"]:
                break

    if not matched:
        decision = default["decision"]
        reasons = [default.get("reason", "NONE")]
    else:
        decision = max(matched_decisions, key=lambda d: DECISION_RANK[d])
        if not reasons:
            reasons = ["NONE"]

    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched,
        "freeze": freeze,
        "facts": {name: facts.get(name) for name in sorted(read)},
    }