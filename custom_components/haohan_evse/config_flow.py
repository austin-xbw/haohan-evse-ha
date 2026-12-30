"""Config flow for Haohan EVSE."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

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
)

_LOGGER = logging.getLogger(__name__)


def _schema(defaults: dict | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_AUTHORIZATION, default=defaults.get(CONF_AUTHORIZATION, "")): cv.string,
            vol.Required(CONF_CTOKEN, default=defaults.get(CONF_CTOKEN, "")): cv.string,
            vol.Required(CONF_EQUIPMENT_ID, default=defaults.get(CONF_EQUIPMENT_ID, "")): cv.string,
            vol.Optional(
                CONF_PROVIDER_NO, default=defaults.get(CONF_PROVIDER_NO, DEFAULT_PROVIDER_NO)
            ): cv.string,
            vol.Optional(
                CONF_SOURCE_TYPE_KEY,
                default=defaults.get(CONF_SOURCE_TYPE_KEY, DEFAULT_SOURCE_TYPE_KEY),
            ): cv.string,
            vol.Optional(CONF_REFRESH_TOKEN, default=defaults.get(CONF_REFRESH_TOKEN, "")): cv.string,
            vol.Optional(CONF_USER_ID, default=defaults.get(CONF_USER_ID, "")): cv.string,
            vol.Optional(CONF_DEVICE_ID, default=defaults.get(CONF_DEVICE_ID, "")): cv.string,
        }
    )


def _validate_connection(data: dict) -> dict:
    api = HaohanApi(
        data[CONF_AUTHORIZATION],
        data[CONF_CTOKEN],
        data.get(CONF_PROVIDER_NO) or DEFAULT_PROVIDER_NO,
        data[CONF_EQUIPMENT_ID],
        data.get(CONF_SOURCE_TYPE_KEY) or DEFAULT_SOURCE_TYPE_KEY,
    )
    result = api.get_equipment_detail()
    if result.get("code") != "0":
        raise ValueError(f"API error {result.get('code')}: {result.get('message')}")
    return result


class HaohanEvseConfigFlow(config_entries.ConfigFlow, domain="haohan_evse"):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self.hass.async_add_executor_job(_validate_connection, user_input)
            except ValueError as err:
                _LOGGER.warning("Haohan EVSE auth validation failed: %s", err)
                errors["base"] = "invalid_auth"
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Haohan EVSE connection failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                data = {k: v.strip() for k, v in user_input.items() if isinstance(v, str) and v.strip()}
                data.setdefault(CONF_PROVIDER_NO, DEFAULT_PROVIDER_NO)
                data.setdefault(CONF_SOURCE_TYPE_KEY, DEFAULT_SOURCE_TYPE_KEY)
                return self.async_create_entry(
                    title=f"浩瀚家充桩 {data[CONF_EQUIPMENT_ID]}",
                    data=data,
                )

        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HaohanEvseOptionsFlow(config_entry)


class HaohanEvseOptionsFlow(config_entries.OptionsFlow):
    """Allow updating tokens without removing the integration."""

    def __init__(self, config_entry):
        # HA 2025.12+ provides self.config_entry as a property and forbids assigning it.
        pass

    async def async_step_init(self, user_input=None):
        errors: dict[str, str] = {}
        merged = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            candidate = {**merged, **{k: v for k, v in user_input.items() if isinstance(v, str) and v.strip()}}
            try:
                await self.hass.async_add_executor_job(_validate_connection, candidate)
            except ValueError as err:
                _LOGGER.warning("Haohan EVSE auth validation failed: %s", err)
                errors["base"] = "invalid_auth"
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Haohan EVSE connection failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                new_data = {k: v for k, v in candidate.items() if v}
                self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)
                self.hass.async_create_task(
                    self.hass.config_entries.async_reload(self.config_entry.entry_id)
                )
                return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="init", data_schema=_schema(merged), errors=errors
        )
