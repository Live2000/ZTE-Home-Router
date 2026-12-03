"""把 Telnet 快照转换成集成内部使用的数据结构。

目标是「形状与 ``ZTERouterClient.get_lan_devices()`` / ``get_client_details()``
一致」，这样设备跟踪器（device_tracker）和传感器无需改动即可消费。

单位约定（与 Web 侧保持一致）：
- ``rx_bytes`` / ``tx_bytes``：字节，累计值；
- ``up_speed`` / ``down_speed``：**Kbps**（Web 的 ``UploadSpeed`` 是 Kbps）；
- ``rssi``：dBm 字符串（Web 也是字符串）。
"""
from __future__ import annotations

import time
from typing import Any

# WLANCfg 的 AP 编号 → 频段 / 是否访客（ZTE 常见约定，可用配置覆盖）
# 实测（WLANCfg 导出，未掩码）：
# AP1=2.4G 主网  AP2=访客2.4G  AP3=兼容2.4G  AP4=Mesh 2.4G
# AP5=5G 主网   AP6=访客5G    AP7=兼容5G    AP8=Mesh 5G
AP_BAND = {
    'AP1': '2.4G', 'AP2': '2.4G', 'AP3': '2.4G', 'AP4': '2.4G',
    'AP5': '5G', 'AP6': '5G', 'AP7': '5G', 'AP8': '5G',
}
MESH_APS = {'AP4', 'AP8'}
GUEST_APS = {'AP2', 'AP6'}
IFACE_BAND = {'wlan0': '2.4G', 'wlan3': '2.4G', 'wlan4': '5G', 'wlan7': '5G'}


def _ap_of(client: dict[str, Any]) -> str:
    """从 ``DEV.WIFI.AP4`` 这类视图名里取出 AP 编号。"""
    view = client.get('ap_view') or ''
    tail = view.rsplit('.', 1)[-1]
    return tail if tail.startswith('AP') else ''


def _band_of(client: dict[str, Any]) -> str:
    ap = _ap_of(client)
    if ap in AP_BAND:
        return AP_BAND[ap]
    return IFACE_BAND.get(client.get('interface') or '', '')


def _lookup(mapping: Any, mac: str, ip: str, hostname: str) -> Any:
    if mapping is None:
        return None
    try:
        return mapping.lookup(mac=mac, ip=ip or None, hostname=hostname or None)
    except Exception:  # noqa: BLE001 - 映射损坏不应影响采集
        return None


def _kb(prev: int | None, cur: int | None, seconds: float) -> float:
    """两个累计计数之间的速率（Kbps）。"""
    if not cur or not seconds or cur < (prev or 0):
        return 0.0
    return round((cur - (prev or 0)) * 8 / 1000 / seconds, 1)


def to_lan_devices(snapshot: dict[str, Any], mapping: Any = None,
                   previous: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Telnet 快照 → ``get_lan_devices()`` 同形列表。"""
    now = snapshot.get('ts') or time.time()
    prev_ts = (previous or {}).get('ts') or 0
    seconds = max(0.001, now - prev_ts) if prev_ts else 0
    prev_clients = (previous or {}).get('clients') or {}

    devices: list[dict[str, Any]] = []
    for mac, client in (snapshot.get('clients') or {}).items():
        ip = client.get('ip') or ''
        if ip in ('', '0.0.0.0'):
            continue
        entry = _lookup(mapping, mac, ip, client.get('hostname') or '')
        iface = client.get('interface') or ''
        prev = prev_clients.get(mac) or {}

        # 有线回程的 agent 后面，客户端在 telnet 侧只会看到 eth*，
        # 用映射里缓存过的 WiFi/频段兜底（RSSI 仍取不到，保持 0）
        cached_wifi = (getattr(entry, 'conn_type', '') == 'WiFi'
                       and not iface.startswith('wlan'))
        conn_type = 'WiFi' if (iface.startswith('wlan') or cached_wifi) else 'LAN'
        band = (client.get('band') or _band_of(client)
                or (getattr(entry, 'band', '') if cached_wifi else ''))

        devices.append({
            'mac': mac.lower(),
            'ip': ip,
            'hostname': (getattr(entry, 'name', '') or client.get('hostname')
                         or client.get('dev_name') or mac),
            'active': bool(client.get('active', True)),
            'connection_type': conn_type,
            'interface': iface,
            'band': band,
            'rssi': str(client['rssi']) if client.get('rssi') is not None else '0',
            'is_guest': bool(getattr(entry, 'is_guest', False)) or (_ap_of(client) in GUEST_APS),
            'parent_device': getattr(entry, 'parent', '') or client.get('parent_device') or '',
            'device_type': getattr(entry, 'dev_type', '') or client.get('device_type') or '',
            'online_time': str(client.get('online_time') or 0),
            'down_speed': _kb(prev.get('sta_rx_bytes'), client.get('sta_rx_bytes'), seconds),
            'up_speed': _kb(prev.get('sta_tx_bytes'), client.get('sta_tx_bytes'), seconds),
            'rx_bytes': int(client.get('sta_rx_bytes') or 0),
            'tx_bytes': int(client.get('sta_tx_bytes') or 0),
        })

    # Web 的 get_lan_devices() 会返回"已知但当前离线"的设备；Telnet 的
    # AccessDev 只有在线终端。若不补回来，重启后这些 device_tracker 实体
    # 不会被创建，HA 里旧的注册表条目就一直显示"不可用"。
    if mapping is not None:
        seen_macs = {d['mac'] for d in devices}
        for entry in (getattr(mapping, 'devices', None) or {}).values():
            mac = (getattr(entry, 'mac', '') or '').lower()
            if not mac or mac in seen_macs:
                continue
            seen_macs.add(mac)
            devices.append({
                'mac': mac,
                'ip': entry.ip if entry.ip and entry.ip != '0.0.0.0' else '',
                'hostname': entry.display_name(),
                'active': False,
                'connection_type': entry.conn_type or 'LAN',
                'interface': '',
                'band': entry.band or '',
                'rssi': '0',
                'is_guest': bool(entry.is_guest),
                'parent_device': entry.parent or '',
                'device_type': entry.dev_type or '',
                'online_time': '0',
                'down_speed': 0.0,
                'up_speed': 0.0,
                'rx_bytes': 0,
                'tx_bytes': 0,
            })
    return devices


def to_clients(snapshot: dict[str, Any], mapping: Any = None,
               previous: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Telnet 快照 → ``get_client_details()`` 同形字典（按小写 MAC）。"""
    now = snapshot.get('ts') or time.time()
    prev_ts = (previous or {}).get('ts') or 0
    seconds = max(0.001, now - prev_ts) if prev_ts else 0
    prev_clients = (previous or {}).get('clients') or {}

    details: dict[str, dict[str, Any]] = {}
    for mac, client in (snapshot.get('clients') or {}).items():
        ip = client.get('ip') or ''
        if ip in ('', '0.0.0.0'):
            continue
        entry = _lookup(mapping, mac, ip, client.get('hostname') or '')
        prev = prev_clients.get(mac) or {}
        up = _kb(prev.get('sta_tx_bytes'), client.get('sta_tx_bytes'), seconds)
        down = _kb(prev.get('sta_rx_bytes'), client.get('sta_rx_bytes'), seconds)
        details[mac.lower()] = {
            'ipv6': client.get('ipv6') or '',
            'ipv6_gua': '',
            'alias': getattr(entry, 'alias', '') or '',
            'iface_type': 'WiFi' if (client.get('interface') or '').startswith('wlan') else 'Ethernet',
            'last_connection': client.get('last_connection') or '',
            'up_rate': f'{int(up)}Kbps' if up else '',
            'down_rate': f'{int(down)}Kbps' if down else '',
            # Telnet 独有：Wi-Fi 链路质量（Web 接口不提供）
            'snr': client.get('snr'),
            'mcs': client.get('mcs'),
            'phy_tx_rate': client.get('phy_tx_rate'),
            'phy_rx_rate': client.get('phy_rx_rate'),
            'connected_time': client.get('connected_time'),
        }
    return details
