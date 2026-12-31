"""Adaptive polling and local-first merge between HA storage and the cloud API.

The vendor API is called at two independent, low frequencies:
  * status: 1 request every 60 min while idle, 10 min while active
  * orders/stats: ~8 requests every 6 h, plus immediately after charging ends
All other coordinator refreshes read the local SQLite database only.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time
from datetime import timedelta

from .api import HaohanApi
from .storage import ChargeStore

_LOGGER = logging.getLogger(__name__)


def _calc_list(payload: dict, key: str) -> list:
    return (payload.get(key, {}).get("data") or {}).get("resultList") or []


class HaohanSyncManager:
    def __init__(
        self,
        api: HaohanApi,
        store: ChargeStore,
        export_path: str | None = None,
        idle_minutes: int = 60,
        active_minutes: int = 10,
        sync_hours: int = 6,
    ):
        self.api = api
        self.store = store
        self.export_path = export_path
        self.idle_minutes = max(2, int(idle_minutes))
        self.active_minutes = max(2, int(active_minutes))
        self.sync_hours = max(1, int(sync_hours))
        self.next_interval = timedelta(minutes=self.idle_minutes)
        self._last_status = 0.0
        self._last_orders_sync = float(store.get_meta("last_orders_sync", 0) or 0)
        self._detail = store.get_meta("detail_cache") or {}
        self._token_days_left = None
        self._was_active = False
        self.last_error = None
        self._seed_from_legacy()

    def _seed_from_legacy(self) -> None:
        """Import the old haohan_charges.json export on first upgrade."""
        if not self.export_path or not os.path.exists(self.export_path):
            return
        try:
            with open(self.export_path, encoding="utf-8") as f:
                legacy = json.load(f)
            added = self.store.import_legacy_json(self.export_path)
            if added:
                _LOGGER.info("Haohan EVSE: imported %d orders from legacy export", added)
            self.store.merge_cloud_calc(
                legacy.get("calc_year") or [], legacy.get("calc_month") or []
            )
            if self.store.count() == 0 and not self._last_orders_sync:
                self._last_orders_sync = time.time()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Legacy import skipped: %s", err)

    def invalidate_status(self) -> None:
        """Force the next poll to fetch fresh device status from the cloud."""
        self._last_status = 0.0

    @staticmethod
    def _is_active(detail: dict) -> bool:
        info = (detail.get("data") or {}).get("equipStatusInfo") or {}
        desc = str(info.get("desc") or "")
        if "空闲" in desc or "未检测到插枪" in desc or info.get("status") == 101:
            return False
        return True

    def _calc_result(self, key: str, label: str, local_orders: list) -> dict:
        cached = {str(r.get("longDate")): r for r in (self.store.get_meta(key) or [])}
        row = cached.get(label)
        if row is None:
            month = ".".join(label.split("-")) if "-" in label else None
            summary = self.store.summary(year=label, month=month)
            row = summary[0] if summary else {"longDate": label, "chargeTimes": 0, "totalPower": 0}
        return {"code": "0", "data": {"resultList": [row]}}

    def _export(self, result: dict) -> None:
        if not self.export_path:
            return
        try:
            parent = os.path.dirname(self.export_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            payload = {
                "updated_at": result["updated_at"],
                "equipment_id": self.api.equipment_id,
                "provider_no": self.api.provider_no,
                "orders_year": result["orders_year"],
                "orders_month": result["orders_month"],
                "calc_year": _calc_list(result, "calc_year"),
                "calc_month": _calc_list(result, "calc_month"),
                "local_db_count": self.store.count(),
                "last_cloud_sync": dt.datetime.fromtimestamp(
                    self._last_orders_sync
                ).isoformat(timespec="seconds")
                if self._last_orders_sync
                else None,
            }
            tmp = self.export_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.export_path)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Charge history export skipped: %s", err)

    def poll(self) -> dict:
        """One coordinator cycle. Calls the cloud only when actually due."""
        now_ts = time.time()
        now = dt.datetime.now()
        year = str(now.year)
        month = f"{now.year}.{now.month:02d}"
        errors = []

        status_interval = (self.active_minutes if self._was_active else self.idle_minutes) * 60
        status_due = not self._last_status or (now_ts - self._last_status >= status_interval)
        orders_due = (
            not self._last_orders_sync
            or (now_ts - self._last_orders_sync >= self.sync_hours * 3600)
            or self.store.count() == 0
        )
        force_orders = False

        if status_due:
            try:
                res = self.api.fetch_status()
                if res["detail"].get("code") == "0":
                    self._detail = res["detail"]
                    self._token_days_left = res["token_days_left"]
                    self.store.set_meta("detail_cache", self._detail)
                    self._last_status = now_ts
                    active = self._is_active(self._detail)
                    if self._was_active and not active:
                        force_orders = True  # charging just ended -> grab the new order
                    self._was_active = active
                else:
                    errors.append(f"detail={res['detail'].get('code')}")
            except Exception as err:  # noqa: BLE001
                errors.append(f"status:{type(err).__name__}")
                _LOGGER.warning("Haohan EVSE status poll failed: %s", err)

        self.next_interval = timedelta(
            minutes=self.active_minutes if self._was_active else self.idle_minutes
        )

        if orders_due or force_orders:
            try:
                res = self.api.fetch_orders()
                if res["calc_year"].get("code") == "0":
                    added_year = self.store.merge(res["orders_year"], "cloud")
                    added_month = self.store.merge(res["orders_month"], "cloud")
                    self.store.merge_cloud_calc(
                        _calc_list(res, "calc_year"), _calc_list(res, "calc_month")
                    )
                    self._last_orders_sync = now_ts
                    self.store.set_meta("last_orders_sync", now_ts)
                    _LOGGER.info(
                        "Haohan EVSE cloud sync: %d new orders (local total %d)",
                        added_year + added_month,
                        self.store.count(),
                    )
                else:
                    errors.append(f"orders={res['calc_year'].get('code')}")
            except Exception as err:  # noqa: BLE001
                errors.append(f"orders:{type(err).__name__}")
                _LOGGER.warning("Haohan EVSE order sync failed: %s", err)

        self.last_error = "; ".join(errors) if errors else None
        orders_year = self.store.get_orders(year=year)
        orders_month = self.store.get_orders(month=month)
        result = {
            "detail": self._detail,
            "calc_year": self._calc_result("calc_year", year, orders_year),
            "calc_month": self._calc_result("calc_month", month, orders_month),
            "orders_year": orders_year,
            "orders_month": orders_month,
            "token_days_left": self._token_days_left,
            "updated_at": now.isoformat(timespec="seconds"),
            "sync_meta": {
                "local_order_count": self.store.count(),
                "last_cloud_sync": dt.datetime.fromtimestamp(self._last_orders_sync)
                .isoformat(timespec="seconds")
                if self._last_orders_sync
                else None,
                "last_status_check": dt.datetime.fromtimestamp(self._last_status)
                .isoformat(timespec="seconds")
                if self._last_status
                else None,
                "poll_interval_min": self.next_interval.total_seconds() / 60,
                "sync_error": self.last_error,
            },
        }
        self._export(result)
        return result
