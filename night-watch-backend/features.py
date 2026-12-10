"""Feature and built-in fact calculation for Night Watch."""

from datetime import datetime


OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_OUT_TYPES = OUT_TYPES


def _epoch(ts: str) -> int:
    return int(datetime.fromisoformat(ts).timestamp())


def _ep(h: dict) -> int:
    return h.get("_epoch", _epoch(h["ts"]))


def _in_window(h: dict, current_ts: int, minutes: int) -> bool:
    return current_ts - minutes * 60 <= _ep(h) <= current_ts


def _same_val(a, b) -> bool:
    return a is not None and b is not None and type(a) is type(b) and a == b


def _same_customer(h: dict, event: dict) -> bool:
    hc = h.get("customer") or {}
    ec = event.get("customer") or {}
    return _same_val(hc.get("id"), ec.get("id"))


def _same_account(h: dict, event: dict) -> bool:
    return _same_val(h.get("account_id"), event.get("account_id"))


def _same_card(h: dict, event: dict) -> bool:
    return _same_val(h.get("card_id"), event.get("card_id"))


def _same_device(h: dict, event: dict) -> bool:
    return _same_val(h.get("device_id"), event.get("device_id"))


def _same_counterparty(h: dict, event: dict) -> bool:
    hc = h.get("counterparty") or {}
    ec = event.get("counterparty") or {}
    return _same_val(hc.get("account_id"), ec.get("account_id"))


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def calculate_facts(event: dict, session_state: dict) -> dict:
    """Compute every contest built-in fact and feature.
    The evaluator filters to return only facts read by enabled rules."""
    history = session_state["history"]
    t = _ep(event)
    typ = event["type"]
    customer = event.get("customer") or {}
    customer_id = customer.get("id")
    account_id = event.get("account_id")
    card_id = event.get("card_id")
    device_id = event.get("device_id")
    cp = event.get("counterparty") or {}
    cp_acct = cp.get("account_id") if typ == "TRANSFER" else None
    f = {}

    # ------------------------------------------------------------------
    # 1. Built-in facts (Rule Language §1.5 & §2)
    # ------------------------------------------------------------------
    if typ in MONEY_OUT_TYPES:
        f["account.balance"] = session_state["balances"].get(account_id)
        dt = datetime.fromisoformat(event["ts"])
        f["txn.hour"] = dt.hour

        geo = event.get("geo")
        home = customer.get("home_geo")
        f["txn.geo_is_home"] = (geo == home) if (geo is not None and home is not None) else None

        amount = event.get("amount")
        avg = customer.get("avg_monthly_out")
        if _is_int(amount) and _is_int(avg):
            f["txn.amount_pct_of_monthly_avg"] = (amount * 100) // max(1, avg)
        else:
            f["txn.amount_pct_of_monthly_avg"] = None

    if typ == "TRANSFER":
        first_seen = cp.get("first_seen")
        f["counterparty.is_new"] = first_seen is None
        if first_seen is not None:
            try:
                current_day = datetime.fromisoformat(event["ts"][:10]).date()
                seen_day = datetime.strptime(first_seen, "%Y-%m-%d").date()
                f["counterparty.first_seen_days"] = (current_day - seen_day).days
            except (ValueError, TypeError):
                f["counterparty.first_seen_days"] = None
        else:
            f["counterparty.first_seen_days"] = None

        f["counterparty.confirmed_fraud"] = (
            cp_acct in session_state["confirmed_fraud_payees"] if cp_acct is not None else False
        )

        mins = None
        if customer_id is not None and cp_acct is not None:
            for h in reversed(history):
                if h["type"] == "BENEFICIARY_ADD" and _same_customer(h, event):
                    beneficiary = h.get("beneficiary") or {}
                    if _same_val(beneficiary.get("account_id"), cp_acct):
                        mins = (t - _ep(h)) // 60
                        break
        f["counterparty.mins_since_beneficiary_add"] = mins

    # ------------------------------------------------------------------
    # 2. Account-keyed features
    # ------------------------------------------------------------------
    if account_id is not None:
        # f.agents_90m (current event ALSO counts if it qualifies)
        agent_vals = {
            (type(h.get("agent_id")), h.get("agent_id"))
            for h in history
            if h["type"] == "MFS_CASHOUT"
            and h.get("agent_id") is not None
            and _same_account(h, event)
            and _in_window(h, t, 90)
        }
        if typ == "MFS_CASHOUT" and event.get("agent_id") is not None:
            agent_vals.add((type(event["agent_id"]), event["agent_id"]))
        f["f.agents_90m"] = len(agent_vals)

        f["f.bills_20m"] = sum(
            1 for h in history
            if h["type"] == "BILL_PAY" and _same_account(h, event) and _in_window(h, t, 20)
        )
        f["f.cashouts_10m"] = sum(
            1 for h in history
            if h["type"] == "MFS_CASHOUT" and _same_account(h, event) and _in_window(h, t, 10)
        )
        cash45 = [
            h["amount"] for h in history
            if h["type"] == "MFS_CASHOUT"
            and _same_account(h, event)
            and _is_int(h.get("amount"))
            and _in_window(h, t, 45)
        ]
        f["f.cash_max_45m"] = max(cash45) if cash45 else None

        latest_tr = next(
            (h for h in reversed(history) if h["type"] == "TRANSFER" and _same_account(h, event)),
            None,
        )
        f["f.last_memo"] = latest_tr.get("memo") if latest_tr else None

        latest_out_memo_ev = next(
            (
                h for h in reversed(history)
                if h["type"] in {"TRANSFER", "MFS_CASHOUT"} and _same_account(h, event)
            ),
            None,
        )
        f["f.last_out_memo"] = latest_out_memo_ev.get("memo") if latest_out_memo_ev else None

        latest_out = next(
            (h for h in reversed(history) if h["type"] in OUT_TYPES and _same_account(h, event)),
            None,
        )
        f["f.mins_since_out"] = ((t - _ep(latest_out)) // 60) if latest_out is not None else None

        f["f.out_cnt_60m"] = sum(
            1 for h in history
            if h["type"] in OUT_TYPES and _same_account(h, event) and _in_window(h, t, 60)
        )
        for n in (10, 15, 20, 25, 30):
            f[f"f.out_count_{n}m"] = sum(
                1 for h in history
                if h["type"] in OUT_TYPES and _same_account(h, event) and _in_window(h, t, n)
            )
        for n in (15, 30, 60, 90):
            f[f"f.out_sum_{n}m"] = sum(
                h["amount"] for h in history
                if h["type"] in OUT_TYPES
                and _same_account(h, event)
                and _is_int(h.get("amount"))
                and _in_window(h, t, n)
            )

        # f.out_sum_30m_inc (current event ALSO counts if it qualifies)
        out_sum_30_inc = sum(
            h["amount"] for h in history
            if h["type"] in OUT_TYPES
            and _same_account(h, event)
            and _is_int(h.get("amount"))
            and _in_window(h, t, 30)
        )
        if typ in OUT_TYPES and _is_int(event.get("amount")):
            out_sum_30_inc += event["amount"]
        f["f.out_sum_30m_inc"] = out_sum_30_inc

        f["f.out_new_sum_90m"] = sum(
            h["amount"] for h in history
            if h["type"] == "TRANSFER"
            and _same_account(h, event)
            and (h.get("counterparty") or {}).get("first_seen") is None
            and _is_int(h.get("amount"))
            and _in_window(h, t, 90)
        )

        tr60 = [
            h["amount"] for h in history
            if h["type"] == "TRANSFER"
            and _same_account(h, event)
            and _is_int(h.get("amount"))
            and _in_window(h, t, 60)
        ]
        f["f.tr_max_60m"] = max(tr60) if tr60 else None
    else:
        for k in (
            "f.agents_90m", "f.bills_20m", "f.cashouts_10m", "f.cash_max_45m",
            "f.last_memo", "f.last_out_memo", "f.mins_since_out", "f.out_cnt_60m",
            "f.out_count_10m", "f.out_count_15m", "f.out_count_20m", "f.out_count_25m",
            "f.out_count_30m", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m",
            "f.out_sum_90m", "f.out_sum_30m_inc", "f.out_new_sum_90m", "f.tr_max_60m",
        ):
            f[k] = None

    # ------------------------------------------------------------------
    # 3. Card-keyed features
    # ------------------------------------------------------------------
    if card_id is not None:
        f["f.card_30m"] = sum(
            1 for h in history
            if h["type"] == "CARD_TXN" and _same_card(h, event) and _in_window(h, t, 30)
        )
        f["f.card_cnt_5m"] = sum(
            1 for h in history
            if h["type"] == "CARD_TXN" and _same_card(h, event) and _in_window(h, t, 5)
        )
        f["f.card_count_10m"] = sum(
            1 for h in history
            if h["type"] == "CARD_TXN" and _same_card(h, event) and _in_window(h, t, 10)
        )
        f["f.card_txn_15m"] = sum(
            1 for h in history
            if h["type"] == "CARD_TXN" and _same_card(h, event) and _in_window(h, t, 15)
        )
        f["f.small_card_10m"] = sum(
            1 for h in history
            if h["type"] == "CARD_TXN"
            and _same_card(h, event)
            and _is_int(h.get("amount"))
            and h["amount"] <= 100
            and _in_window(h, t, 10)
        )

        card30 = [
            h["amount"] for h in history
            if h["type"] == "CARD_TXN"
            and _same_card(h, event)
            and _is_int(h.get("amount"))
            and _in_window(h, t, 30)
        ]
        f["f.card_max_30m"] = max(card30) if card30 else None

        # f.card_max_120m (current event ALSO counts if it qualifies)
        card120 = [
            h["amount"] for h in history
            if h["type"] == "CARD_TXN"
            and _same_card(h, event)
            and _is_int(h.get("amount"))
            and _in_window(h, t, 120)
        ]
        if typ == "CARD_TXN" and _is_int(event.get("amount")):
            card120.append(event["amount"])
        f["f.card_max_120m"] = max(card120) if card120 else None
    else:
        for k in (
            "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_txn_15m",
            "f.small_card_10m", "f.card_max_30m", "f.card_max_120m",
        ):
            f[k] = None

    # ------------------------------------------------------------------
    # 4. Counterparty-keyed features
    # ------------------------------------------------------------------
    if cp_acct is not None:
        senders30 = set()
        payers60 = set()
        cp_senders15 = set()
        cp_senders60 = set()

        for h in history:
            if h["type"] != "TRANSFER" or not _same_counterparty(h, event):
                continue
            acct = h.get("account_id")
            if acct is not None:
                key_val = (type(acct), acct)
                if _in_window(h, t, 30):
                    senders30.add(key_val)
                if _in_window(h, t, 60):
                    payers60.add(key_val)
                    cp_senders60.add(key_val)
                if _in_window(h, t, 15):
                    cp_senders15.add(key_val)

        # Current event ALSO counts if it qualifies for cp_senders_30m, senders_15m, senders_to_cp_60m
        if typ == "TRANSFER" and account_id is not None:
            cur_key = (type(account_id), account_id)
            senders30.add(cur_key)
            cp_senders15.add(cur_key)
            cp_senders60.add(cur_key)

        f["f.cp_senders_30m"] = len(senders30)
        f["f.payers_60m"] = len(payers60)
        f["f.senders_15m"] = len(cp_senders15)
        f["f.senders_to_cp_60m"] = len(cp_senders60)
    else:
        for k in ("f.cp_senders_30m", "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m"):
            f[k] = None

    # ------------------------------------------------------------------
    # 5. Device-keyed features
    # ------------------------------------------------------------------
    if device_id is not None:
        f["f.dev_big_60m"] = sum(
            1 for h in history
            if h["type"] in {"TRANSFER", "MFS_CASHOUT"}
            and _same_device(h, event)
            and _is_int(h.get("amount"))
            and h["amount"] >= 10000
            and _in_window(h, t, 60)
        )
        f["f.dev_fail_30m"] = sum(
            1 for h in history
            if h["type"] == "LOGIN"
            and _same_device(h, event)
            and h.get("success") is False
            and _in_window(h, t, 30)
        )
        f["f.dev_people_60m"] = len({
            (type((h.get("customer") or {}).get("id")), (h.get("customer") or {}).get("id"))
            for h in history
            if h["type"] in {"LOGIN", "TRANSFER"}
            and (h.get("customer") or {}).get("id") is not None
            and _same_device(h, event)
            and _in_window(h, t, 60)
        })
    else:
        for k in ("f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m"):
            f[k] = None

    # ------------------------------------------------------------------
    # 6. Customer-keyed features
    # ------------------------------------------------------------------
    if customer_id is not None:
        f["f.cash_count_60m"] = sum(
            1 for h in history
            if h["type"] == "MFS_CASHOUT" and _same_customer(h, event) and _in_window(h, t, 60)
        )
        f["f.cust_amt_60m"] = sum(
            h["amount"] for h in history
            if h["type"] in {"TRANSFER", "LOGIN"}
            and _same_customer(h, event)
            and _is_int(h.get("amount"))
            and _in_window(h, t, 60)
        )
        f["f.devices_60m"] = len({
            (type(h.get("device_id")), h.get("device_id"))
            for h in history
            if h["type"] == "LOGIN"
            and h.get("device_id") is not None
            and _same_customer(h, event)
            and _in_window(h, t, 60)
        })
        f["f.failed_25m"] = sum(
            1 for h in history
            if h["type"] == "LOGIN"
            and _same_customer(h, event)
            and h.get("success") is False
            and _in_window(h, t, 25)
        )
        for n in (20, 30, 45, 60):
            f[f"f.failed_logins_{n}m"] = sum(
                1 for h in history
                if h["type"] == "LOGIN"
                and _same_customer(h, event)
                and h.get("success") is False
                and _in_window(h, t, n)
            )

        latest_reset = next(
            (h for h in reversed(history) if h["type"] == "PASSWORD_RESET" and _same_customer(h, event)),
            None,
        )
        f["f.last_reset_method"] = latest_reset.get("method") if latest_reset else None

        latest_devchg = next(
            (h for h in reversed(history) if h["type"] == "DEVICE_CHANGE" and _same_customer(h, event)),
            None,
        )
        f["f.new_device"] = latest_devchg.get("new_device_id") if latest_devchg else None

        def _since_cust(h_types, predicate=None):
            for h in reversed(history):
                if h["type"] in h_types and _same_customer(h, event):
                    if predicate is None or predicate(h):
                        return (t - _ep(h)) // 60
            return None

        f["f.mins_since_device_change"] = _since_cust({"DEVICE_CHANGE"})
        f["f.mins_since_fail"] = _since_cust({"LOGIN"}, lambda h: h.get("success") is False)
        f["f.mins_since_login"] = _since_cust({"LOGIN"}, lambda h: h.get("success") is True)
        f["f.mins_since_reset"] = _since_cust({"PASSWORD_RESET"})
        f["f.mins_since_sim_swap"] = _since_cust({"SIM_SWAP"})
    else:
        for k in (
            "f.cash_count_60m", "f.cust_amt_60m", "f.devices_60m", "f.failed_25m",
            "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m",
            "f.failed_logins_60m", "f.last_reset_method", "f.new_device",
            "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login",
            "f.mins_since_reset", "f.mins_since_sim_swap",
        ):
            f[k] = None

    return f