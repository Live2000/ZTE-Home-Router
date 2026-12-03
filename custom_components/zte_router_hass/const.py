"""Constants for the ZTE Router integration."""
from __future__ import annotations

from datetime import timedelta

DOMAIN = "zte_router_hass"
MANUFACTURER = "ZTE"

CONF_HOST = "host"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_NAME = "name"

DEFAULT_HOST = "192.168.2.1"
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "admin"

CONF_SCAN_INTERVAL = "scan_interval"
CONF_FULL_INTERVAL = "full_interval"
# Fast endpoints (WiFi/WAN/system status) are polled at this interval so state
# changes made elsewhere (router web UI, ZTE app) show up within seconds.
DEFAULT_SCAN_INTERVAL = 5
MIN_SCAN_INTERVAL = 3
MAX_SCAN_INTERVAL = 600

# The slow endpoints (device info, LED/auto-restart, LAN device list, mesh
# topology) are refreshed on their own interval (seconds), configurable.
DEFAULT_FULL_INTERVAL = 30

# After a successful login, yield the single admin session to another client
# (browser / ZTE app) for this long instead of immediately re-logging in and
# kicking it back out. Same strategy as our headless collector's RECLAIM_GRACE.
RECLAIM_GRACE = 360

# Telnet 只读通道（可选）：Web 会话被占用时用它兜底设备列表与实时速率
CONF_TELNET_ENABLED = "telnet_enabled"
CONF_TELNET_PORT = "telnet_port"
CONF_TELNET_USERNAME = "telnet_username"
CONF_TELNET_PASSWORD = "telnet_password"
CONF_DEVICES_FILE = "devices_file"

DEFAULT_TELNET_ENABLED = False
# Telnet 模式下 Web 配置刷新的默认间隔（秒）；0 表示只在启动与手动同步时访问
DEFAULT_TELNET_WEB_INTERVAL = 3600
SERVICE_REFRESH_WEB = "refresh_web"
DEFAULT_TELNET_PORT = 23
DEFAULT_TELNET_USERNAME = "root"
DEFAULT_DEVICES_FILE = "zte_router_hass.devices.json"
DEFAULT_AP_MAP = "AP1=2.4G,AP2=guest,AP3=compat,AP4=5G,AP5=5G,AP6=guest,AP7=compat,AP8=5G"

UPDATE_INTERVAL = timedelta(seconds=DEFAULT_SCAN_INTERVAL)

# coordinator data keys
KEY_DEVICE = "device"
KEY_WAN = "wan"
KEY_WIFI = "wifi"
KEY_GUEST = "guest_wifi"
KEY_SYSTEM = "system"
KEY_LAN_DEVICES = "lan_devices"
KEY_TOPOLOGY = "topology"
KEY_MUMIMO = "mumimo"
