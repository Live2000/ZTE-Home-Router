#!/usr/bin/env python3
"""telnet_payload 转换测试：快照 → 与 Web 同形的数据结构。"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.abspath(os.path.join(_HERE, '..', 'custom_components', 'zte_router_hass'))

_pkg = types.ModuleType('zte_router_hass')
_pkg.__path__ = [_PKG_DIR]
sys.modules.setdefault('zte_router_hass', _pkg)

for _name in ('device_map', 'telnet_payload'):
    _spec = importlib.util.spec_from_file_location(f'zte_router_hass.{_name}',
                                                   os.path.join(_PKG_DIR, f'{_name}.py'))
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules[_spec.name] = _mod
    _spec.loader.exec_module(_mod)

device_map = sys.modules['zte_router_hass.device_map']
payload = sys.modules['zte_router_hass.telnet_payload']


def _snapshot(ts: float = 1000.0) -> dict:
    return {
        'ts': ts,
        'clients': {
            'AA:BB:CC:DD:EE:01': {
                'mac': 'AA:BB:CC:DD:EE:01', 'ip': '192.168.1.100',
                'hostname': '', 'interface': 'wlan4', 'ap_view': 'DEV.WIFI.AP4',
                'rssi': -39, 'snr': 60, 'online_time': 54,
                'ipv6': 'fe80::1', 'last_connection': '2026-12-03 08:29:22',
                'sta_rx_bytes': 1000, 'sta_tx_bytes': 2000,
            },
            'AA:BB:CC:DD:EE:02': {
                'mac': 'AA:BB:CC:DD:EE:02', 'ip': '192.168.1.101',
                'hostname': 'wired-host', 'interface': 'eth2', 'ap_view': '',
                'rssi': None, 'online_time': 10,
                'sta_rx_bytes': 0, 'sta_tx_bytes': 0,
            },
            'AA:BB:CC:DD:EE:03': {'mac': 'AA:BB:CC:DD:EE:03', 'ip': '0.0.0.0'},
        },
    }


def _mapping() -> 'device_map.DeviceMap':
    return device_map.DeviceMap(devices={
        '192.168.1.100': device_map.Device(
            key='192.168.1.100', mac='AA:BB:CC:DD:EE:01', ip='192.168.1.100',
            name='设备A', dev_type='socket', parent='子节点', fixed_ip=True),
    })


class TestToLanDevices(unittest.TestCase):
    def test_shapes_and_enrichment(self) -> None:
        devices = {d['mac']: d for d in payload.to_lan_devices(_snapshot(), _mapping())}
        wifi = devices['aa:bb:cc:dd:ee:01']
        self.assertEqual(wifi['ip'], '192.168.1.100')
        self.assertEqual(wifi['hostname'], '设备A')          # 来自映射
        self.assertEqual(wifi['connection_type'], 'WiFi')
        self.assertEqual(wifi['band'], '5G')                # AP4 → 5G
        self.assertEqual(wifi['rssi'], '-39')
        self.assertEqual(wifi['device_type'], 'socket')
        self.assertEqual(wifi['parent_device'], '子节点')

    def test_wired_client(self) -> None:
        devices = {d['mac']: d for d in payload.to_lan_devices(_snapshot(), _mapping())}
        wired = devices['aa:bb:cc:dd:ee:02']
        self.assertEqual(wired['connection_type'], 'LAN')
        self.assertEqual(wired['band'], '')
        self.assertEqual(wired['hostname'], 'wired-host')   # 无映射时回退 DHCP 名

    def test_skips_placeholder_ip(self) -> None:
        devices = payload.to_lan_devices(_snapshot(), _mapping())
        self.assertNotIn('aa:bb:cc:dd:ee:03', {d['mac'] for d in devices})

    def test_guest_ap_marks_guest(self) -> None:
        snap = _snapshot()
        snap['clients']['AA:BB:CC:DD:EE:01']['ap_view'] = 'DEV.WIFI.AP2'
        devices = {d['mac']: d for d in payload.to_lan_devices(snap)}
        self.assertTrue(devices['aa:bb:cc:dd:ee:01']['is_guest'])

    def test_speed_from_previous_snapshot(self) -> None:
        previous = _snapshot(ts=990.0)      # 10 秒前
        current = _snapshot(ts=1000.0)
        # 10 秒内多收 125000 字节 → 100 Kbps
        current['clients']['AA:BB:CC:DD:EE:01']['sta_rx_bytes'] = 126000
        devices = {d['mac']: d for d in payload.to_lan_devices(current, None, previous)}
        self.assertAlmostEqual(devices['aa:bb:cc:dd:ee:01']['down_speed'], 100.0, delta=1.0)

    def test_no_previous_gives_zero_speed(self) -> None:
        devices = payload.to_lan_devices(_snapshot(), None, None)
        self.assertEqual(devices[0]['down_speed'], 0.0)


class TestToClients(unittest.TestCase):
    def test_details_shape(self) -> None:
        details = payload.to_clients(_snapshot(), _mapping())
        wifi = details['aa:bb:cc:dd:ee:01']
        self.assertEqual(wifi['iface_type'], 'WiFi')
        self.assertEqual(wifi['ipv6'], 'fe80::1')
        self.assertEqual(wifi['last_connection'], '2026-12-03 08:29:22')
        wired = details['aa:bb:cc:dd:ee:02']
        self.assertEqual(wired['iface_type'], 'Ethernet')

    def test_rate_formatting(self) -> None:
        previous = _snapshot(ts=990.0)
        current = _snapshot(ts=1000.0)
        current['clients']['AA:BB:CC:DD:EE:01']['sta_tx_bytes'] = 125000
        details = payload.to_clients(current, None, previous)
        self.assertTrue(details['aa:bb:cc:dd:ee:01']['up_rate'].endswith('Kbps'))


if __name__ == '__main__':
    unittest.main()
