#!/usr/bin/env python3
"""telnet_client 的纯函数测试（不需要路由器）。

运行：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.abspath(os.path.join(_HERE, '..', 'custom_components', 'zte_router_hass'))
_MODULE = os.path.join(_PKG_DIR, 'telnet_client.py')

_pkg = types.ModuleType('zte_router_hass')
_pkg.__path__ = [_PKG_DIR]
sys.modules.setdefault('zte_router_hass', _pkg)
_spec = importlib.util.spec_from_file_location('zte_router_hass.telnet_client', _MODULE)
telnet_client = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = telnet_client
_spec.loader.exec_module(telnet_client)


class TestTcpNoise(unittest.TestCase):
    def test_strip_iac_removes_negotiation(self) -> None:
        raw = b'\xff\xfd\x01\xff\xfb\x03#!/bin/sh\n'
        self.assertEqual(telnet_client.strip_iac(raw), b'#!/bin/sh\n')

    def test_strip_iac_removes_subnegotiation(self) -> None:
        raw = b'A\xff\xfa\x18\x01\xff\xf0B'
        self.assertEqual(telnet_client.strip_iac(raw), b'AB')

    def test_clean_normalises_newlines_and_ansi(self) -> None:
        raw = b'\x1b[1mline1\r\r\nline2\r\n'
        self.assertEqual(telnet_client.clean(raw), 'line1\nline2\n')


class TestParsers(unittest.TestCase):
    XML = '''<Tbl name="AccessDev" RowCount="2">
        <Row No="0">
                <DM name="MACAddress" val="aa:bb:cc:dd:ee:02" isSave="0"/>
                <DM name="IPAddress" val="192.168.1.101" isSave="0"/>
                <DM name="OnlineTime" val="42" isSave="0"/>
        </Row>
        <Row No="1">
                <DM name="MACAddress" val="aa:bb:cc:dd:ee:01" isSave="0"/>
                <DM name="IPAddress" val="192.168.1.100" isSave="0"/>
        </Row>
</Tbl>'''

    def test_parse_db_table(self) -> None:
        rows = telnet_client.parse_db_table(self.XML)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['MACAddress'], 'aa:bb:cc:dd:ee:02')
        self.assertEqual(rows[1]['IPAddress'], '192.168.1.100')

    def test_parse_hostapd(self) -> None:
        text = (
            'aa:bb:cc:dd:ee:10\n'
            'flags=[AUTH][ASSOC]\n'
            'signal=-42\n'
            'rx_bytes=195486\n'
            'tx_rate_info=650 mcs 7\n'
            'aa:bb:cc:dd:ee:11\n'
            'signal=-50\n'
        )
        rows = telnet_client.parse_hostapd(text)
        self.assertEqual([r['mac'] for r in rows],
                         ['AA:BB:CC:DD:EE:10', 'AA:BB:CC:DD:EE:11'])
        self.assertEqual(rows[0]['signal'], '-42')
        self.assertEqual(rows[0]['tx_rate_info'], '650 mcs 7')

    def test_parse_net_dev(self) -> None:
        text = (
            'Inter-|   Receive ...\n'
            '   br0: 1038369808  862051    0  204    0     0          0       506 68860584  288533    0    0    0     0       0          0\n'
            '  wlan0: 2775840 35893 24524 24524 0 0 0 7 774592 7889 1226 1226 0 0 0 0\n'
        )
        counters = telnet_client.parse_net_dev(text)
        self.assertEqual(counters['wlan0']['rx_bytes'], 2775840)
        self.assertEqual(counters['wlan0']['rx_errs'], 24524)
        self.assertEqual(counters['wlan0']['tx_errs'], 1226)

    def test_parse_tempsensor(self) -> None:
        text = 'power:on\n\nvoltage:874 (mV)\n\ntemper value: 67\ntemper dout: 521 (0x209)\n'
        self.assertEqual(telnet_client.parse_tempsensor(text), 67)

    def test_parse_tempsensor_missing(self) -> None:
        self.assertIsNone(telnet_client.parse_tempsensor('power:on\n'))

    def test_parse_cpuusage(self) -> None:
        self.assertEqual(
            telnet_client.parse_cpuusage('[0]Usage: 10.19%\n[1]Usage: 0.1%\n'),
            [10.19, 0.1],
        )

    def test_parse_arp(self) -> None:
        text = (
            'IP address       HW type     Flags       HW address            Mask     Device\n'
            '192.168.1.100     0x1         0x2         aa:bb:cc:dd:ee:01     *        br0\n'
        )
        self.assertEqual(telnet_client.parse_arp(text), {'AA:BB:CC:DD:EE:01': '192.168.1.100'})

    def test_parse_switch_ports(self) -> None:
        text = (
            'Statistics1.inbytes = 109618720\n'
            'Statistics1.inpkts = 491542\n'
            'Statistics1.inerror = 0\n'
            'Statistics2.inundersize = 0\n'
        )
        self.assertEqual(telnet_client.parse_switch_ports(text)['inbytes'], 109618720)
        self.assertNotIn('inundersize', telnet_client.parse_switch_ports(text))

    def test_parse_hostapd_status(self) -> None:
        text = (
            'state=ENABLED\nchannel=3\nfreq=2422\nmax_txpower=20\n'
            'bss[0]=wlan0\nssid[0]=Six6Six\nnum_sta[0]=8\n'
            'bss[1]=wlan3\nssid[1]=MESH-3CBE31\nnum_sta[1]=0\n'
        )
        status = telnet_client.parse_hostapd_status(text)
        self.assertEqual(status['channel'], '3')
        self.assertEqual(status['ssids']['0'], 'Six6Six')
        self.assertEqual(status['stations']['0'], 8)

    def test_parse_iwconfig(self) -> None:
        text = (
            'wlan0     IEEE 802.11be  ESSID:"Six6Six"\n'
            '          Mode:Master  Channel:3  Access Point: aa:bb:cc:dd:ee:12\n'
            '          Bit Rate:344 Mb/s\n'
            'eth0      no wireless extensions.\n'
        )
        parsed = telnet_client.parse_iwconfig(text)
        self.assertEqual(parsed['wlan0']['mode'], 'Master')
        self.assertEqual(parsed['wlan0']['channel'], '3')
        self.assertNotIn('eth0', parsed)


class TestStripEcho(unittest.TestCase):
    def test_drops_prompt_and_command_echo(self) -> None:
        section = "/ # cat /proc/uptime; echo \"M1_$$\"\n4781.34 8754.36\n"
        self.assertEqual(telnet_client.TelnetSession._strip_echo(section), '4781.34 8754.36')

    def test_keeps_plain_output(self) -> None:
        self.assertEqual(telnet_client.TelnetSession._strip_echo('<Tbl name=\"X\"/>\n'),
                         '<Tbl name="X"/>')


class TestBuildClients(unittest.TestCase):
    def test_merges_three_sources(self) -> None:
        access = [{'MACAddress': 'aa:bb:cc:dd:ee:01', 'IPAddress': '192.168.1.100',
                   'HostName': '', 'Interface': 'wlan0', 'Active': '1',
                   'OnlineTime': '54', 'IPV6Address': 'fe80::1'}]
        wlan = [{'MACAddr': 'aa:bb:cc:dd:ee:01', 'IPAddr': '192.168.1.100',
                 'RSSI': '-39', 'SNR': '60', 'MCS': '1', 'TXRate': '13000',
                 'RXRate': '19000', 'CurrentMode': '11n', 'WLANViewName': 'DEV.WIFI.AP1'}]
        sta = {'wlan0': [{'mac': 'AA:BB:CC:DD:EE:01', 'signal': '-39',
                          'rx_bytes': '307586', 'tx_bytes': '92800',
                          'connected_time': '2411', 'inactive_msec': '1000'}]}
        clients = telnet_client.build_clients(access, wlan, sta)
        client = clients['AA:BB:CC:DD:EE:01']
        self.assertEqual(client['ip'], '192.168.1.100')
        self.assertEqual(client['rssi'], -39)
        self.assertEqual(client['snr'], 60)
        self.assertEqual(client['phy_tx_rate'], 13000)
        self.assertEqual(client['sta_rx_bytes'], 307586)
        self.assertEqual(client['interface'], 'wlan0')
        self.assertTrue(client['active'])

    def test_skips_placeholder_mac(self) -> None:
        clients = telnet_client.build_clients(
            [{'MACAddress': '00:00:00:00:00:00', 'IPAddress': '0.0.0.0'}], [], {})
        self.assertEqual(clients, {})


if __name__ == '__main__':
    unittest.main()
