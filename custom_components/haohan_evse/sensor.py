"""Sensors for Haohan EVSE (Geely Galaxy / Lynk home charger)."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
from datetime import timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import HaohanApi
from .const import (
    CONF_AUTHORIZATION,
    CONF_CTOKEN,
    CONF_DEVICE_ID,
    CONF_EQUIPMENT_ID,
    CONF_PROVIDER_NO,
    CONF_REFRESH_TOKEN,
    CONF_SOURCE_TYPE_KEY,
    CONF_USER_ID,
    DEFAULT_PROVIDER_NO,
    DEFAULT_SOURCE_TYPE_KEY,
    DOMAIN,
    UPDATE_INTERVAL_MINUTES,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = {**entry.data, **entry.options}
    conf = {
        CONF_AUTHORIZATION: data[CONF_AUTHORIZATION],
        CONF_CTOKEN: data[CONF_CTOKEN],
        CONF_REFRESH_TOKEN: data.get(CONF_REFRESH_TOKEN, ""),
        CONF_USER_ID: data.get(CONF_USER_ID, ""),
        CONF_DEVICE_ID: data.get(CONF_DEVICE_ID, ""),
        CONF_SOURCE_TYPE_KEY: data.get(CONF_SOURCE_TYPE_KEY, DEFAULT_SOURCE_TYPE_KEY),
    }
    equipment_id = data[CONF_EQUIPMENT_ID]
    provider_no = data.get(CONF_PROVIDER_NO) or DEFAULT_PROVIDER_NO

    @callback
    def _on_renew(updated: dict) -> None:
        """Persist refreshed credentials back into the config entry."""
        hass.add_job(_persist_credentials, entry, updated)

    @callback
    def _persist_credentials(target: ConfigEntry, updated: dict) -> None:
        merged = {**target.data, **updated}
        hass.config_entries.async_update_entry(target, data=merged)

    api = HaohanApi(
        data[CONF_AUTHORIZATION],
        data[CONF_CTOKEN],
        provider_no,
        equipment_id,
        data.get(CONF_SOURCE_TYPE_KEY) or DEFAULT_SOURCE_TYPE_KEY,
        conf=conf,
        on_renew=_on_renew,
    )

    def _export_history(result: dict) -> None:
        """Write charge order history to www/haohan_charges.json for Lovelace cards."""
        try:
            target = hass.config.path("www", "haohan_charges.json")
            payload = {
                "updated_at": result["updated_at"],
                "equipment_id": equipment_id,
                "provider_no": provider_no,
                "orders_year": result["orders_year"],
                "orders_month": result["orders_month"],
                "calc_year": _calc_list(result, "calc_year"),
                "calc_month": _calc_list(result, "calc_month"),
            }
            tmp = target + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, target)
        except Exception as err:
            _LOGGER.debug("Skipping charge history export: %s", err)

    async def _update():
        result = await hass.async_add_executor_job(api.fetch_all)
        if result["detail"].get("code") != "0" or result["calc_year"].get("code") != "0":
            raise UpdateFailed(
                f"Haohan API error: detail={result['detail'].get('code')} "
                f"calc={result['calc_year'].get('code')}"
            )
        await hass.async_add_executor_job(_export_history, result)
        return result

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"{DOMAIN}_{equipment_id}",
        update_method=_update,
        update_interval=timedelta(minutes=UPDATE_INTERVAL_MINUTES),
    )
    await coordinator.async_config_entry_first_refresh()

    async_add_entities(
        [
            HaohanStatusSensor(coordinator, equipment_id, provider_no),
            HaohanYearPowerSensor(coordinator, equipment_id, provider_no),
            HaohanYearTimesSensor(coordinator, equipment_id, provider_no),
            HaohanMonthPowerSensor(coordinator, equipment_id, provider_no),
            HaohanMonthTimesSensor(coordinator, equipment_id, provider_no),
            HaohanLastChargeSensor(coordinator, equipment_id, provider_no),
            HaohanTokenDaysSensor(coordinator, equipment_id, provider_no),
            HaohanChargeHistorySensor(coordinator, equipment_id, provider_no),
        ]
    )


def _calc_list(data: dict, key: str) -> list:
    return (data.get(key, {}).get("data") or {}).get("resultList") or []


def _year_stat(data: dict, year: str) -> dict:
    for item in _calc_list(data, "calc_year"):
        if item.get("longDate") == year:
            return item
    return {"chargeTimes": 0, "totalPower": 0}


def _month_stat(data: dict, month: str) -> dict:
    for item in _calc_list(data, "calc_month"):
        if item.get("longDate") == month:
            return item
    return {"chargeTimes": 0, "totalPower": 0}


class _Base(CoordinatorEntity, SensorEntity):

    def __init__(self, coordinator: DataUpdateCoordinator, equipment_id: str, provider_no: str):
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{equipment_id}_{self.suffix}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, equipment_id)},
            "name": "浩瀚能源家充桩",
            "manufacturer": "浩瀚能源",
            "model": provider_no,
        }

    @property
    def suffix(self) -> str:
        return "base"


class HaohanStatusSensor(_Base):
    suffix = "status"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "状态"
        self._attr_icon = "mdi:ev-station"

    @property
    def native_value(self):
        info = (self.coordinator.data["detail"].get("data") or {}).get("equipStatusInfo") or {}
        return info.get("desc")

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data["detail"].get("data") or {}
        info = d.get("equipStatusInfo") or {}
        return {
            "status_code": info.get("status"),
            "display_msg": info.get("displayMsgList"),
            "equipment_id": d.get("equipmentId"),
            "provider_no": d.get("providerNo"),
            "bluetooth_name": d.get("blueName"),
            "firmware": next(
                (x.get("callbackData") for x in d.get("equipFuncInfoList", []) if x.get("code") == "4"),
                None,
            ),
            "updated_at": self.coordinator.data["updated_at"],
        }


class HaohanYearPowerSensor(_Base):
    suffix = "year_power"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "年度充电量"
        self._attr_icon = "mdi:lightning-bolt"
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_device_class = "energy"
        self._attr_state_class = "total"

    @property
    def native_value(self):
        return _year_stat(self.coordinator.data, str(dt.datetime.now().year)).get("totalPower")

    @property
    def extra_state_attributes(self):
        return {"history": _calc_list(self.coordinator.data, "calc_year")}


class HaohanYearTimesSensor(_Base):
    suffix = "year_times"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "年度充电次数"
        self._attr_icon = "mdi:chart-bar"
        self._attr_native_unit_of_measurement = "次"
        self._attr_state_class = "total"

    @property
    def native_value(self):
        return _year_stat(self.coordinator.data, str(dt.datetime.now().year)).get("chargeTimes")


class HaohanMonthPowerSensor(_Base):
    suffix = "month_power"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "本月充电量"
        self._attr_icon = "mdi:lightning-bolt-outline"
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_device_class = "energy"
        self._attr_state_class = "total"

    @property
    def native_value(self):
        n = dt.datetime.now()
        return _month_stat(self.coordinator.data, f"{n.year}.{n.month:02d}").get("totalPower")

    @property
    def extra_state_attributes(self):
        return {"history": _calc_list(self.coordinator.data, "calc_month")}


class HaohanMonthTimesSensor(_Base):
    suffix = "month_times"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "本月充电次数"
        self._attr_icon = "mdi:calendar-month"
        self._attr_native_unit_of_measurement = "次"
        self._attr_state_class = "total"

    @property
    def native_value(self):
        n = dt.datetime.now()
        return _month_stat(self.coordinator.data, f"{n.year}.{n.month:02d}").get("chargeTimes")


class HaohanLastChargeSensor(_Base):
    suffix = "last_charge"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "最近一次充电量"
        self._attr_icon = "mdi:battery-charging"
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_device_class = "energy"

    @property
    def _orders(self):
        return self.coordinator.data["orders_month"] or self.coordinator.data["orders_year"]

    @property
    def native_value(self):
        orders = self._orders
        return orders[0].get("power") if orders else None

    @property
    def extra_state_attributes(self):
        orders = self._orders
        if not orders:
            return {}
        o = orders[0]
        return {
            "start_time": o.get("startTime"),
            "end_time": o.get("endTime"),
            "charge_mode": o.get("chargeModeDesc"),
            "card_number": o.get("cardNumber"),
            "recent_orders": orders[:20],
        }


class HaohanTokenDaysSensor(_Base):
    suffix = "token_days"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "登录令牌剩余天数"
        self._attr_icon = "mdi:key-clock"
        self._attr_native_unit_of_measurement = "天"

    @property
    def native_value(self):
        return self.coordinator.data.get("token_days_left")


class HaohanChargeHistorySensor(_Base):
    """Exposes charge order details as attributes for history inspection."""

    suffix = "charge_history"

    def __init__(self, coordinator, equipment_id, provider_no):
        super().__init__(coordinator, equipment_id, provider_no)
        self._attr_name = "充电记录"
        self._attr_icon = "mdi:history"
        self._attr_native_unit_of_measurement = "次"

    @property
    def native_value(self):
        return len(self.coordinator.data["orders_year"])

    @property
    def extra_state_attributes(self):
        orders = self.coordinator.data["orders_year"]
        return {
            "orders": orders[:50],
            "year_summary": _calc_list(self.coordinator.data, "calc_year"),
            "month_summary": _calc_list(self.coordinator.data, "calc_month"),
            "export_url": "/local/haohan_charges.json",
        }
