"""Config flow for ZTE Router."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_DEVICES_FILE,
    CONF_FULL_INTERVAL,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    CONF_TELNET_ENABLED,
    CONF_TELNET_PASSWORD,
    CONF_TELNET_PORT,
    CONF_TELNET_USERNAME,
    DEFAULT_DEVICES_FILE,
    DEFAULT_FULL_INTERVAL,
    DEFAULT_TELNET_WEB_INTERVAL,
    DEFAULT_HOST,
    DEFAULT_PASSWORD,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TELNET_ENABLED,
    DEFAULT_TELNET_PORT,
    DEFAULT_TELNET_USERNAME,
    DEFAULT_USERNAME,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .zte_client import ZTEAuthError, ZTEConnectionError, ZTERouterClient

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
        vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
        vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): str,
        vol.Optional(CONF_NAME, default=""): str,
    }
)


async def validate_input(hass, data):
    """Validate credentials by performing a login."""
    client = ZTERouterClient(
        host=data[CONF_HOST],
        username=data[CONF_USERNAME],
        password=data[CONF_PASSWORD],
    )
    try:
        info = await hass.async_add_executor_job(client.get_device_info)
    finally:
        await hass.async_add_executor_job(client.close)
    return {
        "serial_number": info.get("serial_number") or data[CONF_HOST],
        "model": info.get("model") or "ZTE Router",
    }


class ZTERouterConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for ZTE Router."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = await validate_input(self.hass, user_input)
            except ZTEAuthError:
                errors["base"] = "invalid_auth"
            except ZTEConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected exception in config flow")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(info["serial_number"])
                self._abort_if_unique_id_configured()
                custom_name = (user_input.get(CONF_NAME) or "").strip()
                return self.async_create_entry(
                    title=custom_name
                    or f"{info['model']} ({user_input[CONF_HOST]})",
                    data=user_input,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return ZTEOptionsFlowHandler()


class ZTEOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options: device name, refresh speed."""

    async def async_step_init(self, user_input=None) -> FlowResult:
        if user_input is not None:
            host = (user_input.pop(CONF_HOST, "") or "").strip()
            username = (user_input.pop(CONF_USERNAME, "") or "").strip()
            password = user_input.pop(CONF_PASSWORD, "") or ""
            new_data = dict(self.config_entry.data)
            if host:
                new_data[CONF_HOST] = host
            if username:
                new_data[CONF_USERNAME] = username
            if password:
                new_data[CONF_PASSWORD] = password
            if new_data != self.config_entry.data:
                self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)
            if user_input.get(CONF_TELNET_ENABLED) and not user_input.get(CONF_TELNET_PASSWORD):
                # 密码留空表示沿用已保存的值
                saved = self.config_entry.options.get(CONF_TELNET_PASSWORD, "")
                user_input[CONF_TELNET_PASSWORD] = saved
            return self.async_create_entry(title="", data=user_input)
        entry = self.config_entry
        current_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        telnet_enabled = entry.options.get(CONF_TELNET_ENABLED, DEFAULT_TELNET_ENABLED)
        # 表单默认值必须与运行期一致：开启 Telnet 时默认 3600，否则 30
        default_full = (DEFAULT_TELNET_WEB_INTERVAL if telnet_enabled
                        else DEFAULT_FULL_INTERVAL)
        current_full = entry.options.get(CONF_FULL_INTERVAL)
        if current_full is None:
            current_full = default_full
        elif telnet_enabled and current_full == DEFAULT_FULL_INTERVAL:
            # 旧版表单在 Telnet 模式下也把 30 预填并写进选项，视为"未设置"，
            # 打开配置页即纠正为 3600（用户仍可手动改回 30）
            current_full = default_full
        current_name = entry.options.get(CONF_NAME, "")
        current_devices = entry.options.get(CONF_DEVICES_FILE, DEFAULT_DEVICES_FILE)
        telnet_port = entry.options.get(CONF_TELNET_PORT, DEFAULT_TELNET_PORT)
        telnet_user = entry.options.get(CONF_TELNET_USERNAME, DEFAULT_TELNET_USERNAME)
        telnet_pass = entry.options.get(CONF_TELNET_PASSWORD, "")
        schema = vol.Schema(
            {
                # 连接信息：原来只能在"添加集成"向导里设置，这里允许直接修改
                vol.Required(CONF_HOST, default=entry.data.get(CONF_HOST, DEFAULT_HOST)): str,
                vol.Required(CONF_USERNAME,
                             default=entry.data.get(CONF_USERNAME, DEFAULT_USERNAME)): str,
                vol.Optional(CONF_PASSWORD, default=""): str,
                vol.Optional(CONF_NAME, default=current_name): str,
                vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
                ),
                vol.Required(CONF_FULL_INTERVAL, default=current_full): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=86400)
                ),
                # Telnet 只读兜底：Web 会话被占用时用设备列表与实时速率顶上
                vol.Optional(CONF_TELNET_ENABLED, default=telnet_enabled): bool,
                vol.Optional(CONF_TELNET_PORT, default=telnet_port): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Optional(CONF_TELNET_USERNAME, default=telnet_user): str,
                vol.Optional(CONF_TELNET_PASSWORD, default=telnet_pass): str,
                vol.Optional(CONF_DEVICES_FILE, default=current_devices): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
