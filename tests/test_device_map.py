#!/usr/bin/env python3
"""device_map 的匹配 / 冲突 / 序列化测试（不需要路由器）。"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import types
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.abspath(os.path.join(_HERE, '..', 'custom_components', 'zte_router_hass'))
_MODULE = os.path.join(_PKG_DIR, 'device_map.py')

_pkg = types.ModuleType('zte_router_hass')
_pkg.__path__ = [_PKG_DIR]
sys.modules.setdefault('zte_router_hass', _pkg)
_spec = importlib.util.spec_from_file_location('zte_router_hass.device_map', _MODULE)
device_map = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = device_map
_spec.loader.exec_module(device_map)

Device = device_map.Device
DeviceMap = device_map.DeviceMap


def _map_with(*devices: Device) -> DeviceMap:
    return DeviceMap(devices={d.key: d for d in devices})


class TestLookup(unittest.TestCase):
    def test_fixed_ip_wins_over_mac(self) -> None:
        entry = Device(key='192.168.1.100', mac='aa:bb:cc:dd:ee:01', ip='192.168.1.100',
                       name='冰箱', fixed_ip=True)
        mapping = _map_with(entry)
        # MAC 变了（手机随机地址/代理代持），但固定 IP 还在 -> 应该命中
        hit = mapping.lookup(mac='AA:BB:CC:DD:EE:FF', ip='192.168.1.100')
        self.assertIs(hit, entry)

    def test_mac_match_when_ip_changed(self) -> None:
        entry = Device(key='aa:bb:cc:dd:ee:01', mac='aa:bb:cc:dd:ee:01', ip='192.168.1.100')
        mapping = _map_with(entry)
        self.assertIs(mapping.lookup(mac='AA:BB:CC:DD:EE:01', ip='192.168.1.102'), entry)

    def test_hostname_fallback(self) -> None:
        entry = Device(key='aa:bb:cc:dd:ee:01', mac='aa:bb:cc:dd:ee:01', name='设备C')
        mapping = _map_with(entry)
        self.assertIs(mapping.lookup(mac='', ip='', hostname='设备C'), entry)

    def test_no_match(self) -> None:
        self.assertIsNone(_map_with(Device(key='x')).lookup(mac='zz', ip='1.2.3.4'))


class TestMergeWeb(unittest.TestCase):
    def test_adds_new_device_with_fixed_ip_detection(self) -> None:
        mapping = DeviceMap()
        stats = mapping.merge_web(
            [{'mac': 'aa:bb:cc:dd:ee:01', 'ip': '192.168.1.100', 'hostname': '设备B',
              'device_type': 'kitchenhood', 'parent_device': '子节点 ', 'is_guest': False}],
            dhcp_macs=[], now=1000.0,
        )
        self.assertEqual(stats['added'], 1)
        entry = mapping.devices['192.168.1.100']
        self.assertTrue(entry.fixed_ip)
        self.assertEqual(entry.name, '设备B')
        self.assertEqual(entry.parent, '子节点')   # merge 时 strip
        self.assertEqual(entry.name_source, 'web')

    def test_dhcp_device_is_not_fixed(self) -> None:
        mapping = DeviceMap()
        mapping.merge_web([{'mac': 'aa:bb:cc:dd:ee:01', 'ip': '192.168.1.103',
                            'hostname': 'phone'}], dhcp_macs=['aa:bb:cc:dd:ee:01'])
        self.assertIn('AA:BB:CC:DD:EE:01', mapping.devices)
        self.assertFalse(mapping.devices['AA:BB:CC:DD:EE:01'].fixed_ip)

    def test_does_not_overwrite_manual_name(self) -> None:
        mapping = _map_with(Device(key='192.168.1.100', mac='aa:bb:cc:dd:ee:01',
                                   ip='192.168.1.100', name='我起的名字',
                                   name_source='manual', fixed_ip=True))
        mapping.merge_web([{'mac': 'aa:bb:cc:dd:ee:01', 'ip': '192.168.1.100',
                            'hostname': 'web 名字'}])
        self.assertEqual(mapping.devices['192.168.1.100'].name, '我起的名字')

    def test_overwrite_names_flag(self) -> None:
        mapping = _map_with(Device(key='192.168.1.100', mac='aa:bb:cc:dd:ee:01',
                                   ip='192.168.1.100', name='旧名', name_source='manual',
                                   fixed_ip=True))
        mapping.merge_web([{'mac': 'aa:bb:cc:dd:ee:01', 'ip': '192.168.1.100',
                            'hostname': '新名'}], overwrite_names=True)
        self.assertEqual(mapping.devices['192.168.1.100'].name, '新名')


class TestObserve(unittest.TestCase):
    def test_shared_mac_detected(self) -> None:
        """一个 IP 出现两个 MAC（换网卡/代理代持）要报 shared_ip。"""
        mapping = _map_with(Device(key='aa:bb:cc:dd:ee:02', mac='aa:bb:cc:dd:ee:02',
                                   ip='192.168.1.101', name='旁路由'))
        events = mapping.observe({
            'aa:bb:cc:dd:ee:02': {'ip': '192.168.1.101'},
            'aa:bb:cc:dd:ee:03': {'ip': '192.168.1.101'},
        })
        shared = [e for e in events if e['type'] == 'shared_ip']
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]['ip'], '192.168.1.101')
        self.assertEqual(shared[0]['macs'],
                         ['AA:BB:CC:DD:EE:02', 'AA:BB:CC:DD:EE:03'])

    def test_unknown_device_reported(self) -> None:
        mapping = DeviceMap()
        events = mapping.observe({'AA:BB:CC:DD:EE:99': {'ip': '192.168.1.104'}})
        self.assertTrue(any(e['type'] == 'unknown_device' for e in events))

    def test_one_mac_many_ips_reported(self) -> None:
        mapping = _map_with(Device(key='AA:BB:CC:DD:EE:01', mac='AA:BB:CC:DD:EE:01'))
        events = mapping.observe({'AA:BB:CC:DD:EE:01': {'ip': '192.168.1.106'}})
        # 同一轮里一个 MAC 只有一个 IP，不报 shared_mac
        self.assertFalse(any(e['type'] == 'shared_mac' for e in events))

    def test_ip_changed_for_fixed_device(self) -> None:
        mapping = _map_with(Device(key='192.168.1.100', mac='aa:bb:cc:dd:ee:01',
                                   ip='192.168.1.100', fixed_ip=True, name='冰箱'))
        events = mapping.observe({'AA:BB:CC:DD:EE:01': {'ip': '192.168.1.105'}})
        self.assertTrue(any(e['type'] == 'ip_changed' and e['actual'] == '192.168.1.105'
                            for e in events))

    def test_seen_is_refreshed(self) -> None:
        entry = Device(key='aa:bb:cc:dd:ee:01', mac='aa:bb:cc:dd:ee:01', ip='192.168.1.100')
        mapping = _map_with(entry)
        mapping.observe({'AA:BB:CC:DD:EE:01': {'ip': '192.168.1.100'}}, now=555.0)
        self.assertEqual(entry.seen, 555.0)

    def test_duplicate_name_reported(self) -> None:
        mapping = _map_with(
            Device(key='a1', mac='AA:AA:AA:AA:AA:01', name='设备D'),
            Device(key='a2', mac='AA:AA:AA:AA:AA:02', name='设备D'),
        )
        events = mapping.observe({
            'AA:AA:AA:AA:AA:01': {'ip': ''},
            'AA:AA:AA:AA:AA:02': {'ip': ''},
        })
        self.assertTrue(any(e['type'] == 'name_duplicate' for e in events))


class TestPersistence(unittest.TestCase):
    def test_roundtrip(self) -> None:
        mapping = _map_with(Device(key='192.168.1.100', mac='AA:BB:CC:DD:EE:01',
                                   ip='192.168.1.100', name='设备B', fixed_ip=True,
                                   parent='子节点'))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'devices.json')
            mapping.save(path)
            loaded = DeviceMap.load(path)
        self.assertEqual(len(loaded), 1)
        entry = loaded.devices['192.168.1.100']
        self.assertEqual(entry.name, '设备B')
        self.assertTrue(entry.fixed_ip)

    def test_load_missing_file(self) -> None:
        self.assertEqual(len(DeviceMap.load('/nonexistent/devices.json')), 0)


if __name__ == '__main__':
    unittest.main()
