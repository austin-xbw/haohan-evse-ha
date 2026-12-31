"""Buttons for Haohan EVSE (cloud start / stop charging)."""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .api import HaohanApi
from .const import DOMAIN
from .sync import HaohanSyncManager

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime = hass.data[DOMAIN][entry.entry_id]
    api = runtime["api"]
    manager = runtime["manager"]
    coordinator = runtime["coordinator"]
    equipment_id = api.equipment_id
    provider_no = api.provider_no

    async_add_entities(
        [
            HaohanStartChargeButton(coordinator, api, manager, equipment_id, provider_no),
            HaohanStopChargeButton(coordinator, api, manager, equipment_id, provider_no),
        ]
    )


class _BaseChargeButton(CoordinatorEntity, ButtonEntity):
    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        api: HaohanApi,
        manager: HaohanSyncManager,
        equipment_id: str,
        provider_no: str,
    ):
        super().__init__(coordinator)
        self._api = api
        self._manager = manager
        self._attr_unique_id = f"{DOMAIN}_{equipment_id}_{self.suffix}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, equipment_id)},
            "name": "浩瀚能源家充桩",
            "manufacturer": "浩瀚能源",
            "model": provider_no,
        }
        self._last_result: dict = {}

    @property
    def suffix(self) -> str:
        return "base"

    def _send(self) -> dict:
        raise NotImplementedError

    @property
    def extra_state_attributes(self):
        return {
            "last_command_code": self._last_result.get("code"),
            "last_command_message": self._last_result.get("message"),
            "last_order_id": (self._last_result.get("data") or {}).get("orderId"),
        }

    async def async_press(self) -> None:
        """Send the cloud command, then immediately refresh device status."""
        result = await self.hass.async_add_executor_job(self._send)
        self._last_result = result
        if result.get("code") != "0":
            msg = f"{result.get('code')} {result.get('message')}"
            _LOGGER.warning("Haohan EVSE %s failed: %s", self._attr_name, msg)
            raise HomeAssistantError(f"充电控制指令失败：{msg}")
        _LOGGER.info("Haohan EVSE %s succeeded", self._attr_name)
        self._manager.invalidate_status()
        await self.coordinator.async_request_refresh()


class HaohanStartChargeButton(_BaseChargeButton):
    suffix = "start_charge"

    def __init__(self, coordinator, api, manager, equipment_id, provider_no):
        super().__init__(coordinator, api, manager, equipment_id, provider_no)
        self._attr_name = "启动充电"
        self._attr_icon = "mdi:play"

    def _send(self) -> dict:
        return self._api.start_charge()


class HaohanStopChargeButton(_BaseChargeButton):
    suffix = "stop_charge"

    def __init__(self, coordinator, api, manager, equipment_id, provider_no):
        super().__init__(coordinator, api, manager, equipment_id, provider_no)
        self._attr_name = "停止充电"
        self._attr_icon = "mdi:stop"

    def _send(self) -> dict:
        return self._api.stop_charge()
