"""Haohan EVSE (Geely Galaxy / Lynk home charger) integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import HaohanApi
from .const import (
    CONF_AUTHORIZATION,
    CONF_CTOKEN,
    CONF_DEVICE_ID,
    CONF_EQUIPMENT_ID,
    CONF_ORDERS_SYNC_INTERVAL,
    CONF_PROVIDER_NO,
    CONF_REFRESH_TOKEN,
    CONF_SOURCE_TYPE_KEY,
    CONF_STATUS_INTERVAL_ACTIVE,
    CONF_STATUS_INTERVAL_IDLE,
    CONF_USER_ID,
    DEFAULT_ORDERS_SYNC_INTERVAL,
    DEFAULT_PROVIDER_NO,
    DEFAULT_SOURCE_TYPE_KEY,
    DEFAULT_STATUS_INTERVAL_ACTIVE,
    DEFAULT_STATUS_INTERVAL_IDLE,
    DOMAIN,
)
from .storage import ChargeStore
from .sync import HaohanSyncManager

_LOGGER = logging.getLogger(__name__)
_PLATFORMS = ("sensor", "button")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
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
    source_type_key = data.get(CONF_SOURCE_TYPE_KEY) or DEFAULT_SOURCE_TYPE_KEY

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
        source_type_key,
        conf=conf,
        on_renew=_on_renew,
    )

    idle_min = int(
        data.get(CONF_STATUS_INTERVAL_IDLE, DEFAULT_STATUS_INTERVAL_IDLE)
        or DEFAULT_STATUS_INTERVAL_IDLE
    )
    active_min = int(
        data.get(CONF_STATUS_INTERVAL_ACTIVE, DEFAULT_STATUS_INTERVAL_ACTIVE)
        or DEFAULT_STATUS_INTERVAL_ACTIVE
    )
    sync_hours = int(
        data.get(CONF_ORDERS_SYNC_INTERVAL, DEFAULT_ORDERS_SYNC_INTERVAL)
        or DEFAULT_ORDERS_SYNC_INTERVAL
    )
    db_path = hass.config.path("haohan_evse_charges.db")
    export_path = hass.config.path("www", "haohan_charges.json")
    store = await hass.async_add_executor_job(ChargeStore, db_path)
    manager = await hass.async_add_executor_job(
        HaohanSyncManager,
        api,
        store,
        export_path,
        idle_min,
        active_min,
        sync_hours,
    )

    async def _update():
        result = await hass.async_add_executor_job(manager.poll)
        coordinator.update_interval = manager.next_interval
        return result

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"{DOMAIN}_{equipment_id}",
        update_method=_update,
        update_interval=manager.next_interval,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": api,
        "manager": manager,
        "coordinator": coordinator,
    }
    await hass.config_entries.async_forward_entry_setups(entry, list(_PLATFORMS))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, list(_PLATFORMS))
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok
