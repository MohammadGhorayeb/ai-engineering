"""A separate, persistent ledger for every application API request."""

import math
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from simi.storage import identifier, now

# Ordinary Standard-tier text prices, USD per million tokens (checked 2026-12-11).
# The same numbers are micro-USD per token. No cache discount is assumed.
PRICES = {"gpt-6-luna": (0.10, 0.50)}


class BudgetExceeded(RuntimeError):
    pass


class UsageLedger:
    def __init__(self, path: Path, limit_usd=18.0, prior_spend_usd=0.0):
        if not 0 < limit_usd <= 20 or not 0 <= prior_spend_usd <= 20:
            raise ValueError("API limits must fit the $20 allowance.")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.limit = math.floor(limit_usd * 1_000_000)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS allowance (id INTEGER PRIMARY KEY, prior INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS api_calls (
                    id TEXT PRIMARY KEY, stage TEXT NOT NULL, model TEXT NOT NULL,
                    status TEXT NOT NULL, reserved INTEGER NOT NULL, charged INTEGER NOT NULL,
                    input_tokens INTEGER, output_tokens INTEGER, created_at TEXT NOT NULL
                );
            """)
            db.execute(
                "INSERT OR IGNORE INTO allowance VALUES (1,?)", (math.ceil(prior_spend_usd * 1_000_000),)
            )
            # Restarting with a lower value must not restore already-used allowance.
            db.execute(
                "UPDATE allowance SET prior=max(prior,?) WHERE id=1",
                (math.ceil(prior_spend_usd * 1_000_000),),
            )
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def used_microusd(self, db):
        return (
            db.execute("SELECT prior FROM allowance WHERE id=1").fetchone()[0]
            + db.execute("SELECT coalesce(sum(charged),0) FROM api_calls").fetchone()[0]
        )

    def total_usd(self):
        with self.connect() as db:
            return self.used_microusd(db) / 1_000_000

    @staticmethod
    def price(model, inputs, outputs):
        if model not in PRICES:
            raise ValueError("This model has no verified price configured; automatic fallback is disabled.")
        input_rate, output_rate = PRICES[model]
        return math.ceil(inputs * input_rate + outputs * output_rate)

    def reserve(self, stage, model, input_bound, output_bound):
        cost = self.price(model, input_bound, output_bound)
        call_id = identifier()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.used_microusd(db) + cost > self.limit:
                raise BudgetExceeded("The remaining API allowance cannot cover this request.")
            db.execute(
                "INSERT INTO api_calls VALUES (?,?,?,'reserved',?,?,NULL,NULL,?)",
                (call_id, stage, model, cost, cost, now()),
            )
        return call_id

    def reconcile(self, call_id, input_tokens, output_tokens):
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("Invalid provider usage.")
        with self.connect() as db:
            model = db.execute("SELECT model FROM api_calls WHERE id=?", (call_id,)).fetchone()[0]
            charged = self.price(model, input_tokens, output_tokens)
            db.execute(
                """UPDATE api_calls SET status='reconciled',charged=?,input_tokens=?,output_tokens=?
                       WHERE id=?""",
                (charged, input_tokens, output_tokens, call_id),
            )

    def unknown(self, call_id):
        with self.connect() as db:
            db.execute("UPDATE api_calls SET status='unknown' WHERE id=? AND status='reserved'", (call_id,))
