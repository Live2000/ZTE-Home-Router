"""Connectivity binary sensors for LAN devices tracked by the ZTE router."""
from __future__ import annotations

from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ZTEDataUpdateCoordinator
from .entity import build_device_info

_TRACKER_SUFFIX = "_connectivity"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up connectivity sensors for all known LAN devices."""
    coordinator: ZTEDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_macs: set[str] = set()

    @callback
    def async_update_sensors() -> None:
        new_entities = []
        for device in coordinator.lan_devices:
            mac = device.get("mac")
            if not mac or mac in known_macs:
                continue
            known_macs.add(mac)
            new_entities.append(ZTEDeviceConnectivity(coordinator, device))
        if new_entities:
            async_add_entities(new_entities)

    async_update_sensors()
    entry.async_on_unload(coordinator.async_add_listener(async_update_sensors))


class ZTEDeviceConnectivity(
    CoordinatorEntity[ZTEDataUpdateCoordinator],
    BinarySensorEntity,
):
    """Online/offline state for a LAN or WiFi device."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self,
        coordinator: ZTEDataUpdateCoordinator,
        device: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = build_device_info(coordinator)
        self._mac = device["mac"]
        self._attr_unique_id = f"{self._mac}{_TRACKER_SUFFIX}"
        self._update_from_device(device)

    def _current_device(self) -> dict[str, Any] | None:
        for device in self.coordinator.lan_devices:
            if device.get("mac") == self._mac:
                return device
        return None

    def _update_from_device(self, device: dict[str, Any]) -> None:
        self._attr_name = device.get("hostname") or self._mac
        detail = (self.coordinator.data or {}).get("clients", {}).get(self._mac, {})
        self._attr_extra_state_attributes = {
            "mac": self._mac,
            "ip": device.get("ip"),
            "connection_type": device.get("connection_type"),
            "interface": device.get("interface"),
            "band": device.get("band") or None,
            "rssi": device.get("rssi") or None,
            "is_guest": device.get("is_guest"),
            "parent_device": device.get("parent_device") or None,
            "device_type": device.get("device_type") or None,
            "rx_bytes": device.get("rx_bytes"),
            "tx_bytes": device.get("tx_bytes"),
            "ipv6": detail.get("ipv6") or None,
            "ipv6_gua": detail.get("ipv6_gua") or None,
            "alias": detail.get("alias") or None,
            "iface_type": detail.get("iface_type") or None,
            "last_connection": detail.get("last_connection") or None,
            "up_rate": detail.get("up_rate") or None,
            "down_rate": detail.get("down_rate") or None,
            "snr": detail.get("snr"),
            "mcs": detail.get("mcs"),
            "phy_tx_rate": detail.get("phy_tx_rate"),
            "phy_rx_rate": detail.get("phy_rx_rate"),
            "connected_time": detail.get("connected_time"),
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        device = self._current_device()
        if device:
            self._update_from_device(device)
        self.async_write_ha_state()

    @property
    @override
    def is_on(self) -> bool:
        device = self._current_device()
        return bool(device and device.get("active"))
