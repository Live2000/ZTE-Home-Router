"""Data update coordinator for ZTE Router."""
from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_DEVICES_FILE,
    CONF_FULL_INTERVAL,
    DEFAULT_TELNET_WEB_INTERVAL,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    DEFAULT_DEVICES_FILE,
    DEFAULT_FULL_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    KEY_DEVICE,
    KEY_LAN_DEVICES,
)
from .alerts import ALERT_EVENT, evaluate as evaluate_alerts
from .telnet_client import TelnetError, TelnetSession, collect as telnet_collect
from .telnet_payload import to_clients, to_lan_devices
from .zte_client import (
    ZTEAuthError,
    ZTECommandError,
    ZTEConnectionError,
    ZTESessionYielded,
    ZTERouterClient,
)

_LOGGER = logging.getLogger(__name__)

# Telnet 主力模式下，Web 配置类数据的默认刷新间隔（0 = 仅启动/手动同步）
TELNET_WEB_INTERVAL = DEFAULT_TELNET_WEB_INTERVAL
def _wan_speed(rows: list[dict[str, Any]]) -> float | None:
    """从 InterfaceStatus 取 WAN 口协商速率（Mbps）。"""
    speeds = []
    for row in rows:
        if (row.get("Alias") or "").upper() == "ETH_WAN":
            try:
                value = int(row.get("UpCurrBitRate") or 0)
            except (TypeError, ValueError):
                continue
            if value > 0:
                speeds.append(value)
    # 同一 WAN 可能有多行（含未生效的备份行），取最大非零值
    return round(max(speeds) / 1000, 1) if speeds else None


def _wifi_max_rate(raw: str | None) -> float | None:
    """``iwconfig`` 的 ``344 Mb/s`` / ``4.323 Gb/s`` → Mbps。"""
    match = re.match(r"([\d.]+)\s*([kmg]?)b/s", str(raw or "").strip(), re.I)
    if not match:
        return None
    factor = {"": 1.0, "k": 0.001, "m": 1.0, "g": 1000.0}[match.group(2).lower()]
    return round(float(match.group(1)) * factor, 1)


def _firmware_date(raw: str | None) -> str | None:
    """``20260520154407`` → ``2026-05-20``（与 Web 的 ver_date 同格式）。"""
    value = (raw or "").strip()
    if len(value) >= 8 and value[:8].isdigit():
        return f"{value[0:4]}-{value[4:6]}-{value[6:8]}"
    return None


def _safe_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _deep_merge(base: Any, patch: Any) -> Any:
    """两层深合并：telnet 只覆盖它有的字段，保留 Web 的其余字段。

    注意 ``portfw`` / ``pctrl`` 这类值是**整数**，不能假定两边都是 dict，
    否则会抛 ``'int' object has no attribute 'items'``（v1.0.16 的实际 bug）。
    """
    if not isinstance(base, dict) or not isinstance(patch, dict):
        return patch
    result = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            merged = dict(result[key])
            merged.update(value)
            result[key] = merged
        else:
            result[key] = value
    return result


def _pick_fields(source: Any, paths: tuple[str, ...]) -> dict[str, Any]:
    """按 ``a.b.c`` 路径从 Web 快照里挑字段；空值不返回。

    Telnet 主力模式下 Web 只用于补齐它确实拿不到的字段，不能整块合并，
    否则 Web 的旧 WAN 状态会把 Telnet 5 秒级刷新出来的值覆盖回去。
    """
    result: dict[str, Any] = {}
    for path in paths:
        parts = path.split(".")
        value: Any = source
        for part in parts:
            if not isinstance(value, dict) or part not in value:
                value = None
                break
            value = value[part]
        if value is None or value == "":
            continue
        if path.endswith("uptime_seconds") and value == 0:
            continue
        target = result
        for part in parts[:-1]:
            node = target.setdefault(part, {})
            if not isinstance(node, dict):
                break
            target = node
        else:
            target[parts[-1]] = value
    return result


def _kbps(prev: int | None, cur: int | None, seconds: float) -> float:
    if not prev or not cur or not seconds or cur < prev:
        return 0.0
    return round((cur - prev) * 8 / 1000 / seconds, 1)


# 这些 key 来自 Web 且 telnet 无法提供，慢周期刷新时只合并它们
# telnet 已覆盖：device(uptime/sw/hw/model/manufacturer/serial) / wan(IP/网关/DNS1-2/IPv6 状态/WAN 时长) /
# summary(实时速率/协商速率/接入设备数) / fwver / portfw / roam / ntp / wifi /
# guest_wifi / wifi_compat / wifi_radio(信道/理论速率) / dmz / ddns / qos /
# wifi_timer(开关) / system / dual_wan
# 仍必须由 Web 提供（DB 无一致来源或 telnet 无法获取）：
#   mode / work_mode / mesh_enabled / band_choice / pctrl /
#   topology / ports / wan1.dns3 / WAN MAC / IPv6 地址细节 / Wi-Fi 定时时段
WEB_CONFIG_KEYS = (
    "device", "wifi_radio", "topology", "band", "ports",
    "pctrl", "mumimo",
)

# 这些字段 Web 能取到、Telnet 没有可靠来源；只按路径补齐，不整块覆盖。
WEB_ONLY_FIELDS: dict[str, tuple[str, ...]] = {
    "wan": (
        "wan1.mac_address", "wan1.dns3", "wan1.wan_uptime_seconds",
        "ipv6.global_address", "ipv6.gateway",
    ),
    "wifi_timer": ("start", "end"),
}


class ZTEDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the router and expose the aggregated state.

    Polling runs in two tiers: the fast endpoints (WiFi/WAN/MU-MIMO) every
    few seconds, the slow ones (device info, LAN devices, mesh topology) every
    ``SLOW_REFRESH_EVERY`` cycles.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: ZTERouterClient,
                 telnet: TelnetSession | None = None,
                 device_map: Any = None) -> None:
        scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.data[CONF_HOST]}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.entry = entry
        # 可选：Telnet 只读通道。Web 会话被占用时用它兜底设备列表与实时速率。
        self.telnet = telnet
        self.device_map = device_map
        self._previous_telnet: dict[str, Any] | None = None
        self._alert_fired: dict[str, float] = {}
        self._cycle = 0
        # Telnet 主力模式：Web 只在慢周期访问一次（配置类实体），默认 300s；
        # Web 主力模式：保持原来的 30s。
        default_full = TELNET_WEB_INTERVAL if telnet is not None else DEFAULT_FULL_INTERVAL
        self.web_interval = entry.options.get(CONF_FULL_INTERVAL, default_full)
        # 0 或负数 = 只在启动与手动同步时访问 Web
        self.web_on_demand = telnet is not None and self.web_interval <= 0
        self._slow_every = max(1, round(max(self.web_interval, 1) / max(1, scan_interval)))
        self._force_web = True   # 首次启动总是拉一次 Web
        self._last_web_probe = 0.0  # Web-only 字段缺失时的限频重试
        self._last_targeted_probe = 0.0
        self._web_debug: dict[str, Any] = {}

    @property
    def device_name(self) -> str:
        """Device name, overridable from the options flow."""
        custom = (self.entry.options.get(CONF_NAME) or "").strip()
        if custom:
            return custom
        model = self.device_info_state.get("model") or "ZTE Router"
        return f"{model} ({self.entry.data[CONF_HOST]})"

    def force_web_refresh(self) -> None:
        """下一次刷新时强制访问一次 Web（用于手动同步）。"""
        self._force_web = True
        self.hass.async_create_task(self.async_request_refresh())

    def _is_slow_cycle(self) -> bool:
        """True when the device/LAN/topology endpoints should be refreshed."""
        if self.data is None:
            return True
        self._cycle += 1
        return self._cycle % self._slow_every == 0

    def _telnet_payload(self, full: bool = False) -> dict[str, Any] | None:
        """采集一次 Telnet 快照并转成集成内部结构；失败返回 None。"""
        if self.telnet is None:
            return None
        try:
            snapshot = telnet_collect(self.telnet, full=full)
        except (TelnetError, OSError) as err:
            _LOGGER.debug("Telnet collection failed: %s", err)
            return None
        previous = self._previous_telnet or {}
        counters = snapshot.get("counters") or {}
        ppp = counters.get("ppp0") or {}
        prev_ppp = ((previous.get("counters") or {}).get("ppp0")) or {}
        seconds = (snapshot.get("ts") or 0) - (previous.get("ts") or 0)
        wan = snapshot.get("wan") or {}
        down = _kbps(prev_ppp.get("rx_bytes"), ppp.get("rx_bytes"), seconds)
        up = _kbps(prev_ppp.get("tx_bytes"), ppp.get("tx_bytes"), seconds)
        # 速率：有上一轮样本就出数（0 也照实显示），首轮没有样本才留空
        has_prev = bool(prev_ppp) and seconds > 0
        # 固件的 OnLineTime 可能是假值（实测 42949443 秒 ≈ 497 天），
        # 超过路由器自身运行时长的一律丢弃，避免"去年"这种时间戳。
        # pppd 进程启动时间是更可靠的来源，Web 只作为兜底。
        wan_up = snapshot.get("ppp_uptime")
        uptime = snapshot.get("uptime")
        if wan_up is None:
            wan_up = _safe_int(wan.get("OnLineTime"))
        if wan_up is not None and (wan_up <= 0 or (uptime and wan_up > uptime + 120)):
            wan_up = None
        conn = (wan.get("ConnStatus") or "").strip()
        wan_status = {"3": "Connected", "4": "Connected"}.get(conn)
        wan_type = "PPPoE" if "PPP" in (wan.get("IF_ID") or "") else None
        conn6 = (wan.get("ConnStatus6") or "").strip()
        ipv6_status = {"0": "Unconfigured", "3": "Connected", "4": "Connected"}.get(conn6)

        config = snapshot.get('config') or {}
        wifi = snapshot.get('wifi') or {}
        info = snapshot.get('device_info') or {}
        dev_info = snapshot.get('dev_info') or {}
        radio = snapshot.get('radio') or {}
        iwconfig = snapshot.get('iwconfig') or {}
        lan_devices = to_lan_devices(snapshot, self.device_map, self._previous_telnet)
        # 不再用 ip neigh 判离线：内核邻居表会被探测/重探测反复翻转，
        # 反而比 AccessDev.Active 更抖；现在只信路由器自己的在线表。
        payload = {
            KEY_LAN_DEVICES: lan_devices,
            "clients": to_clients(snapshot, self.device_map, self._previous_telnet),
            # 复用现有实体：只覆盖 telnet 能算准的字段，其余留给 300s 的 Web 刷新
            "device": {k: v for k, v in {
                "uptime_seconds": snapshot.get("uptime"),
                "software_version": info.get("software_version") or dev_info.get("software_version"),
                "hardware_version": info.get("hardware_version") or dev_info.get("hardware_version"),
                "model": dev_info.get("model"),
                "manufacturer": dev_info.get("manufacturer"),
                "serial_number": dev_info.get("serial_number"),
            }.items() if v is not None},
            # 只放入"确实取到"的字段：None 不覆盖 Web 已有的好值
            "wan": {
                "wan1": {k: v for k, v in {
                    "ip_address": wan.get("LocalIPAddr") or None,
                    "gateway": wan.get("RemoteIP") or None,
                    "dns1": wan.get("DNS1") or None,
                    "dns2": wan.get("DNS2") or None,
                    "rx_bytes": ppp.get("rx_bytes"),
                    "tx_bytes": ppp.get("tx_bytes"),
                    "wan_uptime_seconds": wan_up,
                    "connection_status": wan_status,
                    "connection_type": wan_type,
                }.items() if v is not None},
                "ipv6": {k: v for k, v in {
                    "connection_status": ipv6_status,
                    "lla": snapshot.get("ipv6_lla"),
                }.items() if v is not None} if ipv6_status or snapshot.get("ipv6_lla") else {},
            },
            "summary": {k: v for k, v in {
                "wan_down_rate": f"{int(down)} Kbps" if has_prev else None,
                "wan_up_rate": f"{int(up)} Kbps" if has_prev else None,
                # 协商速率：InterfaceStatus 里 ETH_WAN 行的 UpCurrBitRate（kbps）
                "wan_speed": _wan_speed(snapshot.get("if_status") or []),
                "access_dev_num": sum(1 for d in lan_devices if d.get("active")),
            }.items() if v is not None},
            # 快周期拿不到固件日期时必须输出空 dict，不能写 None 覆盖 Web 补上的值
            "fwver": {k: v for k, v in {
                "ver_date": _firmware_date(info.get("firmware_date") or dev_info.get("firmware_date")),
                "boot_version": dev_info.get("boot_version"),
            }.items() if v is not None},
            "portfw": snapshot.get("portfw_count"),
            "roam": snapshot.get("roam"),
            "ntp": snapshot.get("ntp"),
            **config,
            **{k: v for k, v in wifi.items() if v},
            "wifi_radio": {
                band: {k: v for k, v in {
                    "channel": (radio.get(iface) or {}).get("channel"),
                    # iwconfig 的 Bit Rate 与 Web MaxRate 实测一致（344 / 4323 Mbps）
                    "max_rate_mbps": _wifi_max_rate((iwconfig.get(iface) or {}).get("bitrate")),
                }.items() if v is not None}
                for band, iface in (("2.4ghz", "wlan0"), ("5ghz", "wlan4"))
            },
            "telnet": {
                "uptime": snapshot.get("uptime"),
                "temperature": snapshot.get("temperature"),
                "cpu": snapshot.get("cpu"),
                "conntrack": snapshot.get("conntrack"),
                "wan": wan,
                "counters": counters,
                "ports": snapshot.get("switch_ports") or {},
                "radios": snapshot.get("radios") or {},
            },
        }
        # 这些字段只在 Telnet 慢周期（full=True）里采集；
        # 快周期不能输出 None 覆盖上一轮的数据，否则实体会闪回 unknown。
        if "portfw_count" in snapshot:
            payload["portfw"] = snapshot["portfw_count"]
        if "roam" in snapshot:
            payload["roam"] = snapshot["roam"]
        if "ntp" in snapshot:
            payload["ntp"] = snapshot["ntp"]
        self._emit_alerts(snapshot)
        self._previous_telnet = snapshot
        _LOGGER.debug("Telnet served %d devices", len(payload[KEY_LAN_DEVICES]))
        return payload

    def _merge_web_device_map(self, web_slow: dict[str, Any]) -> None:
        """把 Web 慢周期拿到的设备元数据合并进本地映射文件。"""
        if self.device_map is None:
            return
        devices = web_slow.get("lan_devices")
        if not isinstance(devices, list) or not devices:
            return
        try:
            stats = self.device_map.merge_web(
                devices,
                dhcp_macs=[d.get("mac") for d in devices if d.get("mac")],
            )
            path = self.hass.config.path(
                self.entry.options.get(CONF_DEVICES_FILE, DEFAULT_DEVICES_FILE)
            )
            self.device_map.save(path)
            _LOGGER.debug("Device map merged from web: %s", stats)
        except Exception as err:  # noqa: BLE001 - 映射失败不能影响采集
            _LOGGER.debug("Device map merge failed: %s", err)

    def _emit_alerts(self, snapshot: dict[str, Any]) -> None:
        """评估阈值告警：发事件 + 持久通知（带冷却）。"""
        try:
            alerts = evaluate_alerts(self._previous_telnet, snapshot,
                                     snapshot.get("ts") or 0, self._alert_fired)
        except Exception as err:  # noqa: BLE001 - 告警不能影响采集
            _LOGGER.debug("Alert evaluation failed: %s", err)
            return
        for alert in alerts:
            _LOGGER.warning("路由器告警：%s", alert["message"])
            # 这里在 executor 线程里，必须调度回事件循环，否则 HA 会报
            # “calls async_fire from a thread other than the event loop”。
            self.hass.loop.call_soon_threadsafe(self._async_emit_alert, alert)

    def _async_emit_alert(self, alert: dict[str, Any]) -> None:
        """在事件循环内发事件与持久通知。"""
        try:
            self.hass.bus.async_fire(ALERT_EVENT, alert)
        except Exception:  # noqa: BLE001 - 通知失败不能影响采集
            pass
        try:
            from homeassistant.components import persistent_notification
            persistent_notification.async_create(
                self.hass, alert["message"],
                title="ZTE 路由器告警", notification_id=f"zte_router_{alert['type']}",
            )
        except Exception:  # noqa: BLE001
            pass

    async def _telnet_primary_update(self) -> dict[str, Any]:
        """Telnet 主力：每轮只走 telnet，Web 仅在慢周期刷一次配置类数据。"""
        slow = self._is_slow_cycle()
        payload = await self.hass.async_add_executor_job(self._telnet_payload, slow)
        if payload is None:
            # telnet 也挂了：退回 Web 轮询（保持实体可用）
            return await self._web_update()

        data = _deep_merge(self.data, payload)

        if self.web_on_demand:
            slow = self._force_web
            self._force_web = False
        # WAN 时长 / 固件日期只能由 Web 补；首次 Web 访问失败时不要等一小时，
        # 限频重试直到拿到，避免实体长期 unknown。
        missing_web_fields = (
            not (data.get("wan", {}).get("wan1", {}) or {}).get("wan_uptime_seconds")
            or not (data.get("fwver") or {}).get("ver_date")
        )
        if missing_web_fields and time.monotonic() - self._last_web_probe > 60:
            slow = True
            self._last_web_probe = time.monotonic()
        if slow:
            try:
                web_slow = await self.hass.async_add_executor_job(self.client.poll_all)
            except (ZTESessionYielded, ZTEAuthError, ZTEConnectionError, ZTECommandError) as err:
                # 配置类实体保持旧值，不影响 telnet 主数据
                _LOGGER.debug("Web config refresh skipped: %s", err)
            else:
                # 只取配置类 key：设备与客户端数据继续以 telnet 为准
                for key in WEB_CONFIG_KEYS:
                    if key not in web_slow:
                        continue
                    try:
                        data[key] = _deep_merge(data.get(key), web_slow[key])
                    except Exception as err:  # noqa: BLE001 - 单个 key 出错不影响整轮
                        _LOGGER.debug("Merging %s failed: %s", key, err)
                for key, paths in WEB_ONLY_FIELDS.items():
                    source = web_slow.get(key)
                    if not isinstance(source, dict):
                        continue
                    patch = _pick_fields(source, paths)
                    if not patch:
                        continue
                    try:
                        data[key] = _deep_merge(data.get(key), patch)
                    except Exception as err:  # noqa: BLE001 - 单个 key 出错不影响整轮
                        _LOGGER.debug("Merging web-only %s failed: %s", key, err)
                await self.hass.async_add_executor_job(self._merge_web_device_map, web_slow)

        # poll_all 里单个 reader 失败会导致这两个字段一直缺；直接定点补一次，
        # 且与上面的限频共用节奏，避免每 5 秒都去碰 Web 会话。
        self._web_debug["missing_web_fields"] = missing_web_fields
        self._web_debug["monotonic"] = time.monotonic()
        self._web_debug["last_targeted_probe"] = self._last_targeted_probe
        if (missing_web_fields
                and time.monotonic() - self._last_targeted_probe > 60):
            self._last_targeted_probe = time.monotonic()
            if not (data.get("wan", {}).get("wan1", {}) or {}).get("wan_uptime_seconds"):
                try:
                    web_wan = await self.hass.async_add_executor_job(self.client.get_wan_status)
                    patch = _pick_fields(web_wan, WEB_ONLY_FIELDS["wan"])
                    self._web_debug["wan_uptime_from_web"] = (
                        (patch.get("wan1") or {}).get("wan_uptime_seconds")
                    )
                    if patch:
                        data["wan"] = _deep_merge(data.get("wan"), patch)
                        self._web_debug.pop("wan_error", None)
                except Exception as err:  # noqa: BLE001 - 诊断必须能记录到实体属性
                    self._web_debug["wan_error"] = f"{type(err).__name__}: {err}"
                    _LOGGER.debug("Targeted WAN refresh failed: %s", err)
            if not (data.get("fwver") or {}).get("ver_date"):
                try:
                    web_fw = await self.hass.async_add_executor_job(self.client.get_firmware_date)
                    patch = _pick_fields(web_fw, ("ver_date",))
                    self._web_debug["fw_patch"] = patch
                    if patch:
                        data["fwver"] = _deep_merge(data.get("fwver"), patch)
                        self._web_debug.pop("fw_error", None)
                except Exception as err:  # noqa: BLE001 - 诊断必须能记录到实体属性
                    self._web_debug["fw_error"] = f"{type(err).__name__}: {err}"
                    _LOGGER.debug("Targeted firmware refresh failed: %s", err)
        return data

    async def _web_update(self) -> dict[str, Any]:
        """Web 轮询（主力模式与兜底共用）。"""
        try:
            if self._is_slow_cycle():
                # merge instead of replace: a full poll that skips (or fails on)
                # one endpoint must not wipe that key, otherwise every entity
                # bound to it flashes "unavailable" until the next fast poll
                slow = await self.hass.async_add_executor_job(self.client.poll_all)
                data = dict(self.data or {})
                data.update(slow)
                return data
            fast = await self.hass.async_add_executor_job(self.client.poll_fast)
            data = dict(self.data or {})
            data.update(fast)
            return data
        except ZTESessionYielded as err:
            # 宽限期内会话被浏览器/App 占用：保持上次数据、实体不 unavailable，
            # 也不抢登。宽限期结束后客户端会自行重登恢复轮询。
            if self.data is None:
                fallback = await self.hass.async_add_executor_job(self._telnet_payload)
                if fallback is not None:
                    return fallback
                raise UpdateFailed(
                    f"Session yielded during initial refresh: {err}"
                ) from err
            _LOGGER.debug("Session yielded during grace period: %s", err)
            return dict(self.data)
        except (ZTEAuthError, ZTEConnectionError, ZTECommandError) as err:
            fallback = await self.hass.async_add_executor_job(self._telnet_payload)
            if fallback is not None:
                data = dict(self.data or {})
                data.update(fallback)
                return data
            raise UpdateFailed(f"Error communicating with router: {err}") from err

    async def _async_update_data(self) -> dict[str, Any]:
        if self.telnet is not None:
            return await self._telnet_primary_update()
        return await self._web_update()

    @property
    def device_info_state(self) -> dict[str, Any]:
        return self.data.get(KEY_DEVICE, {}) if self.data else {}

    @property
    def lan_devices(self) -> list[dict[str, Any]]:
        return (self.data or {}).get(KEY_LAN_DEVICES, []) or []

    @property
    def web_debug(self) -> dict[str, Any]:
        return dict(self._web_debug)

    # ------------------------------------------------------------------
    # pause / resume polling (mirrors zte_tracker's pause switch)
    # ------------------------------------------------------------------
    @property
    def paused(self) -> bool:
        """True while scheduled polling is suspended."""
        return self.update_interval is None

    def pause(self) -> None:
        """Suspend all scheduled polling.

        While paused the integration generates zero traffic to the router so
        the user can manage the web UI (or the mobile app) without the
        integration fighting over the single admin session. Entities keep
        showing their last known state.
        """
        self._unschedule_refresh()
        self.update_interval = None
        _LOGGER.info("Polling paused for %s", self.name)

    def resume(self) -> None:
        """Restart scheduled polling with the configured intervals."""
        scan_interval = self.entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        self._cycle = 0
        self.update_interval = timedelta(seconds=scan_interval)
        self.hass.async_create_task(self.async_request_refresh())
        _LOGGER.info("Polling resumed for %s", self.name)
