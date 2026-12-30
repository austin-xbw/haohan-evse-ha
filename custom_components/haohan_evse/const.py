"""Constants for the Haohan EVSE integration."""

DOMAIN = "haohan_evse"

CONF_AUTHORIZATION = "authorization"
CONF_CTOKEN = "ctoken"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_USER_ID = "user_id"
CONF_DEVICE_ID = "device_id"
CONF_EQUIPMENT_ID = "equipment_id"
CONF_PROVIDER_NO = "provider_no"
CONF_SOURCE_TYPE_KEY = "source_type_key"
CONF_STATUS_INTERVAL_IDLE = "status_interval_idle_min"
CONF_STATUS_INTERVAL_ACTIVE = "status_interval_active_min"
CONF_ORDERS_SYNC_INTERVAL = "orders_sync_interval_h"

DEFAULT_PROVIDER_NO = "GEEGA_WDZ"
DEFAULT_SOURCE_TYPE_KEY = "0010000"

# Adaptive polling: only the cheap status endpoint is called frequently, and
# its interval widens while the charger is idle. Order/stats sync is rare and
# merged into a local SQLite store so HA does not hammer the vendor API.
DEFAULT_STATUS_INTERVAL_IDLE = 60
DEFAULT_STATUS_INTERVAL_ACTIVE = 10
DEFAULT_ORDERS_SYNC_INTERVAL = 6
MIN_STATUS_INTERVAL = 2
MIN_ORDERS_SYNC_INTERVAL = 1

UPDATE_INTERVAL_MINUTES = DEFAULT_STATUS_INTERVAL_IDLE  # backwards compatibility
