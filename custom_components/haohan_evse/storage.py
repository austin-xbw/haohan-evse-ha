"""Local SQLite store for charge orders.

Kept in the Home Assistant config directory so records survive recorder purges
and upgrades. Cloud pulls are merged by natural key; existing local rows are
never deleted by a later sync.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3


class ChargeStore:
    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=30)

    def _init(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS charge_orders (
                    key TEXT PRIMARY KEY,
                    start_time TEXT,
                    end_time TEXT,
                    power REAL,
                    charge_mode TEXT,
                    card_number TEXT,
                    raw_json TEXT,
                    source TEXT,
                    synced_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_charge_orders_start ON charge_orders(start_time)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS sync_meta (key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.commit()

    @staticmethod
    def order_key(order: dict) -> str:
        """Stable key: the vendor API does not return an orderId."""
        return "|".join(
            str(order.get(k) or "") for k in ("startTime", "endTime", "power")
        )

    def merge(self, orders: list[dict], source: str = "cloud") -> int:
        """Upsert orders; return how many were new to the local store."""
        now = dt.datetime.now().isoformat(timespec="seconds")
        added = 0
        with self._connect() as conn:
            for order in orders:
                key = self.order_key(order)
                if conn.execute(
                    "SELECT 1 FROM charge_orders WHERE key = ?", (key,)
                ).fetchone():
                    continue
                conn.execute(
                    """
                    INSERT INTO charge_orders
                        (key, start_time, end_time, power, charge_mode,
                         card_number, raw_json, source, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        order.get("startTime"),
                        order.get("endTime"),
                        order.get("power"),
                        order.get("chargeModeDesc"),
                        order.get("cardNumber"),
                        json.dumps(order, ensure_ascii=False),
                        source,
                        now,
                    ),
                )
                added += 1
            conn.commit()
        return added

    def import_legacy_json(self, path: str) -> int:
        """One-off migration of the old haohan_charges.json export."""
        if not path or not os.path.exists(path):
            return 0
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            orders = list(data.get("orders_year") or []) + list(data.get("orders_month") or [])
            return self.merge(orders, source="local_import")
        except Exception:  # noqa: BLE001 - legacy file is optional
            return 0

    def get_orders(
        self, year: str | None = None, month: str | None = None
    ) -> list[dict]:
        """Return orders newest first, optionally filtered by 'YYYY' or 'YYYY.MM'."""
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            if month:
                prefix = month.replace(".", "-") + "%"
                rows = conn.execute(
                    "SELECT raw_json FROM charge_orders WHERE start_time LIKE ? "
                    "ORDER BY start_time DESC",
                    (prefix,),
                ).fetchall()
            elif year:
                rows = conn.execute(
                    "SELECT raw_json FROM charge_orders WHERE start_time LIKE ? "
                    "ORDER BY start_time DESC",
                    (str(year) + "%",),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT raw_json FROM charge_orders ORDER BY start_time DESC"
                ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def count(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT count(*) FROM charge_orders").fetchone()[0]

    def get_meta(self, key: str, default=None):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM sync_meta WHERE key = ?", (key,)
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row[0])
        except (TypeError, ValueError):
            return row[0]

    def set_meta(self, key: str, value) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sync_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            conn.commit()

    def merge_cloud_calc(self, calc_year: list, calc_month: list) -> None:
        """Remember vendor summary rows for years/months not covered by local orders."""
        for key, rows in (("calc_year", calc_year), ("calc_month", calc_month)):
            merged = {str(r.get("longDate")): r for r in (self.get_meta(key) or [])}
            for row in rows:
                label = str(row.get("longDate") or "")
                if label:
                    merged[label] = row
            self.set_meta(key, list(merged.values()))

    def summary(self, year: str | None = None, month: str | None = None) -> list[dict]:
        """Compute summary rows from locally stored orders (fallback when cloud fails)."""
        prefix = (month.replace(".", "-") if month else str(year or "")) + "%"
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT start_time, power FROM charge_orders WHERE start_time LIKE ?",
                (prefix,),
            ).fetchall()
        groups: dict[str, dict] = {}
        for start, power in rows:
            label = start[:7] if month else start[:4]
            g = groups.setdefault(label, {"longDate": label, "chargeTimes": 0, "totalPower": 0.0})
            g["chargeTimes"] += 1
            g["totalPower"] = round(g["totalPower"] + float(power or 0), 2)
        return sorted(groups.values(), key=lambda x: x["longDate"])
