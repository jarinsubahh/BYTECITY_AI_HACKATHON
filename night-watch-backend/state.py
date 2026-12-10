"""Per-session state. Every session_id gets its own Session object; nothing is shared."""
import asyncio
import json
from dataclasses import dataclass
from typing import Optional


@dataclass
class Record:
    fingerprint: str
    status: int
    body: dict


@dataclass
class Pending:
    event: dict
    fingerprint: str
    future: "asyncio.Future"


def fingerprint(event: dict) -> str:
    """Payload identity for duplicate / mismatch detection.
    received_at is ignored: the statement says it is network noise ("no rule and
    no pipeline step uses it") and a re-delivery may carry a different value."""
    return json.dumps({k: v for k, v in event.items() if k != "received_at"},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class Session:
    def __init__(self, session_id: str, config: dict):
        self.session_id = session_id
        self.config = config
        self.gap_timeout = (config.get("gap_timeout_ms") or 1500) / 1000.0
        self.hold_capacity = config.get("hold_capacity_per_hour", 0)

        # sequencing
        self.expected = 1
        self.pending: dict[int, Pending] = {}
        self.processed: dict[int, Record] = {}
        self.events: dict[int, dict] = {}      # seq -> processed event
        self.given_up: set[int] = set()
        self.lock = asyncio.Lock()
        self.timer: Optional[asyncio.Task] = None
        self.timer_for: Optional[int] = None

        # banking
        self.balances: dict[str, int] = {a["account_id"]: a["balance"] for a in config["accounts"]}
        self.account_customer = {a["account_id"]: a["customer_id"] for a in config["accounts"]}
        self.frozen: set[str] = set()
        self.confirmed_fraud: set[str] = set()
        self.holds: dict[int, dict] = {}       # seq -> {account_id, amount, counterparty, internal, status}
        self.hold_counts: dict[str, int] = {}  # "YYYY-MM-DDTHH" (Dhaka hour) -> final HOLDs
        self.history: list[dict] = []          # processed events in seq order (+ "_epoch")

        # rules
        self.compiled: Optional[dict] = None
        self.fallback_default = {"decision": "APPROVE", "reason": "NONE"}
        self.rules_version: Optional[str] = None
        self.ended = False

    @property
    def state(self) -> dict:
        """The dict handed to features.calculate_facts(). Live references."""
        return {
            "session_id": self.session_id,
            "config": self.config,
            "balances": self.balances,                    # available balance per account
            "frozen_accounts": self.frozen,
            "confirmed_fraud_payees": self.confirmed_fraud,
            "history": self.history,
            "holds": self.holds,
            "hold_counts": self.hold_counts,
        }


class Registry:
    def __init__(self):
        self.sessions: dict[str, Session] = {}

    def get(self, sid: str) -> Optional[Session]:
        return self.sessions.get(sid)

    def create(self, sid: str, config: dict) -> Session:
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = Session(sid, config)
        return s

    def clear(self):
        for s in self.sessions.values():
            if s.timer:
                s.timer.cancel()
        self.sessions.clear()


registry = Registry()
