"""设备元数据映射：名称 / 类型 / 父节点 / 固定 IP / 共享 MAC。

为什么要单独一层：
- 路由器 Web 接口返回的 `DevName`、`DisplayedType`、`ParentDeviceName`、
  `isGuestAcessDev` 都是慢变化的，没必要每轮轮询；
- Telnet 侧没有这些字段，只有 MAC / IP / DHCP 主机名；
- MAC 不能当唯一身份（旁路由代持、手机私有地址），所以匹配按
  「固定 IP → MAC → DHCP 主机名」的顺序。

本模块不依赖 HA，可脱离设备单测。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

SCHEMA_VERSION = 1
IP_PLACEHOLDER = '0.0.0.0'


@dataclass
class Device:
    """一台设备的静态元数据。"""

    key: str                       # 主键：固定 IP 设备用 IP，其余用 MAC
    mac: str = ''
    ip: str = ''
    name: str = ''
    brand: str = ''
    dev_type: str = ''
    conn_type: str = ''            # WiFi / LAN（有线回程 agent 下的客户端 telnet 看不出来）
    band: str = ''
    alias: str = ''
    parent: str = ''
    is_guest: bool = False
    fixed_ip: bool = False
    shared_mac: bool = False
    name_source: str = 'web'       # web | manual | fallback
    source: str = 'web'
    seen: float = 0.0

    def display_name(self) -> str:
        return self.name or self.alias or self.mac or self.ip or 'unknown'


@dataclass
class DeviceMap:
    devices: dict[str, Device] = field(default_factory=dict)
    updated: float = 0.0

    # -- 索引 ---------------------------------------------------------
    def _index(self) -> tuple[dict[str, Device], dict[str, Device]]:
        by_mac: dict[str, Device] = {}
        by_ip: dict[str, Device] = {}
        for dev in self.devices.values():
            if dev.mac:
                by_mac[dev.mac.upper()] = dev
            if dev.ip and dev.ip != IP_PLACEHOLDER:
                by_ip[dev.ip] = dev
        return by_mac, by_ip

    # -- 匹配 ---------------------------------------------------------
    def lookup(self, mac: str | None = None, ip: str | None = None,
               hostname: str | None = None) -> Device | None:
        """按「固定 IP → MAC → IP → 主机名」顺序匹配。"""
        by_mac, by_ip = self._index()
        if ip and ip != IP_PLACEHOLDER:
            hit = by_ip.get(ip)
            if hit is not None and hit.fixed_ip:
                return hit
        if mac:
            hit = by_mac.get(mac.upper())
            if hit is not None:
                return hit
        if ip and ip != IP_PLACEHOLDER:
            hit = by_ip.get(ip)
            if hit is not None:
                return hit
        if hostname:
            lowered = hostname.strip().lower()
            for dev in self.devices.values():
                if dev.name and dev.name.strip().lower() == lowered:
                    return dev
        return None

    # -- 观测（telnet 每轮） -------------------------------------------
    def observe(self, clients: dict[str, dict[str, Any]], now: float | None = None) -> list[dict[str, Any]]:
        """用 telnet 快照刷新 seen，并返回冲突事件（不改写元数据）。"""
        now = now or time.time()
        events: list[dict[str, Any]] = []
        mac_ips: dict[str, set[str]] = {}
        ip_macs: dict[str, set[str]] = {}
        for mac, client in clients.items():
            ip = (client.get('ip') or '').strip()
            if ip and ip != IP_PLACEHOLDER:
                mac_ips.setdefault(mac.upper(), set()).add(ip)
                ip_macs.setdefault(ip, set()).add(mac.upper())

        # 一个 MAC 出现多个 IP：旁路由代持 / proxy ARP
        for mac, ips in mac_ips.items():
            if len(ips) > 1:
                events.append({'type': 'shared_mac', 'mac': mac, 'ips': sorted(ips)})

        # 一个 IP 出现多个 MAC：换了网卡（手机私有地址）或 NAT 后合并
        for ip, macs in ip_macs.items():
            if len(macs) > 1:
                events.append({'type': 'shared_ip', 'ip': ip, 'macs': sorted(macs)})

        names: dict[str, list[str]] = {}
        for mac, client in clients.items():
            mac = mac.upper()
            ip = (client.get('ip') or '').strip()
            entry = self.lookup(mac=mac, ip=ip, hostname=client.get('hostname') or None)
            if entry is None:
                events.append({'type': 'unknown_device', 'mac': mac, 'ip': ip})
                continue
            entry.seen = now
            if entry.fixed_ip and entry.ip and ip and ip != IP_PLACEHOLDER and entry.ip != ip:
                events.append({'type': 'ip_changed', 'mac': mac, 'expected': entry.ip, 'actual': ip})
            if entry.name:
                names.setdefault(entry.name.strip().lower(), []).append(mac)

        for name, macs in names.items():
            if len(set(macs)) > 1:
                events.append({'type': 'name_duplicate', 'name': name, 'macs': sorted(set(macs))})
        return events

    # -- 合并 Web 元数据（冷启动 / 手动同步） ---------------------------
    def merge_web(self, devices: Iterable[dict[str, Any]], dhcp_macs: Iterable[str] = (),
                  now: float | None = None, overwrite_names: bool = False) -> dict[str, int]:
        """把 Web `lan_info` 的元数据并入映射。返回 {added, updated, kept}。

        ``overwrite_names=False`` 时，手工命名（``name_source == 'manual'``）
        的条目不会被 Web 名字覆盖。
        """
        now = now or time.time()
        dhcp = {m.upper() for m in dhcp_macs}
        stats = {'added': 0, 'updated': 0, 'kept': 0}

        for item in devices:
            mac = (item.get('mac') or '').upper()
            if not mac:
                continue
            ip = (item.get('ip') or '').strip()
            if ip == IP_PLACEHOLDER:
                ip = ''
            fixed = bool(ip) and mac not in dhcp
            key = ip if fixed else mac

            entry = self.devices.get(key) or self.lookup(mac=mac, ip=ip or None)
            if entry is None:
                entry = Device(key=key, mac=mac, ip=ip, fixed_ip=fixed, seen=now)
                self.devices[key] = entry
                stats['added'] += 1
            else:
                stats['updated'] += 1
                entry.mac = entry.mac or mac
                entry.ip = entry.ip or ip
                entry.fixed_ip = entry.fixed_ip or fixed

            if entry.name_source != 'manual' or overwrite_names:
                name = (item.get('hostname') or '').strip()
                if name and name != 'unknown':
                    entry.name = name
                    entry.name_source = entry.name_source if entry.name_source == 'manual' else 'web'
            if not entry.name:
                stats['kept'] += 1

            entry.dev_type = entry.dev_type or (item.get('device_type') or '').strip()
            entry.conn_type = entry.conn_type or (item.get('connection_type') or '').strip()
            entry.band = entry.band or (item.get('band') or '').strip()
            entry.parent = entry.parent or (item.get('parent_device') or '').strip()
            entry.is_guest = entry.is_guest or bool(item.get('is_guest'))
            entry.alias = entry.alias or (item.get('alias') or '').strip()
            entry.source = 'web'
            entry.seen = entry.seen or now

        self.updated = now
        return stats

    # -- 序列化 -------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            'version': SCHEMA_VERSION,
            'updated': self.updated,
            'devices': {key: asdict(dev) for key, dev in sorted(self.devices.items())},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'DeviceMap':
        devices: dict[str, Device] = {}
        for key, raw in (data.get('devices') or {}).items():
            known = {f for f in Device.__dataclass_fields__}  # type: ignore[attr-defined]
            devices[key] = Device(**{k: v for k, v in raw.items() if k in known})
        return cls(devices=devices, updated=float(data.get('updated') or 0))

    @classmethod
    def load(cls, path: str) -> 'DeviceMap':
        if not os.path.exists(path):
            return cls()
        with open(path, encoding='utf-8') as handle:
            return cls.from_dict(json.load(handle))

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=1)

    def __len__(self) -> int:
        return len(self.devices)
