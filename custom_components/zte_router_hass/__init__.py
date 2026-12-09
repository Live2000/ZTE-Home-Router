"""The ZTE Router integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import (
    CONF_DEVICES_FILE,
    SERVICE_REFRESH_WEB,
    CONF_TELNET_ENABLED,
    CONF_TELNET_PASSWORD,
    CONF_TELNET_PORT,
    CONF_TELNET_USERNAME,
    DEFAULT_DEVICES_FILE,
    DEFAULT_TELNET_PORT,
    DEFAULT_TELNET_USERNAME,
    DOMAIN,
)
from .coordinator import ZTEDataUpdateCoordinator
from .device_map import DeviceMap
from .telnet_client import TelnetSession
from .zte_client import ZTEAuthError, ZTEConnectionError, ZTERouterClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DEVICE_TRACKER,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up ZTE Router from a config entry."""
    client = ZTERouterClient(
        host=entry.data[CONF_HOST],
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
    )
    try:
        await hass.async_add_executor_job(client.login)
    except (ZTEAuthError, ZTEConnectionError) as err:
        raise ConfigEntryNotReady(err) from err

    telnet = None
    device_map = None
    if entry.options.get(CONF_TELNET_ENABLED):
        telnet = TelnetSession(
            host=entry.data[CONF_HOST],
            username=entry.options.get(CONF_TELNET_USERNAME, DEFAULT_TELNET_USERNAME),
            password=entry.options.get(CONF_TELNET_PASSWORD, ""),
            port=entry.options.get(CONF_TELNET_PORT, DEFAULT_TELNET_PORT),
        )
        devices_path = hass.config.path(
            entry.options.get(CONF_DEVICES_FILE, DEFAULT_DEVICES_FILE)
        )
        device_map = await hass.async_add_executor_job(DeviceMap.load, devices_path)
        _LOGGER.debug("Telnet fallback enabled, %d devices in map", len(device_map))

    coordinator = ZTEDataUpdateCoordinator(hass, entry, client, telnet=telnet,
                                           device_map=device_map)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    async def _async_refresh_web(call) -> None:  # noqa: ARG001
        """手动触发一次 Web 同步（Telnet 主力模式下的按需刷新）。"""
        for item in hass.data.get(DOMAIN, {}).values():
            if isinstance(item, ZTEDataUpdateCoordinator):
                item.force_web_refresh()

    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH_WEB):
        hass.services.async_register(DOMAIN, SERVICE_REFRESH_WEB, _async_refresh_web)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        if coordinator is not None:
            await hass.async_add_executor_job(coordinator.client.close)
            if coordinator.telnet is not None:
                await hass.async_add_executor_job(coordinator.telnet.close)
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry
) -> bool:
    """Allow removing stale device registry entries from the UI."""
    return True
