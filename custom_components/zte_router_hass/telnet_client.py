"""ZTE 路由器的 Telnet 只读采集客户端。

设计约束：
- 只依赖标准库（socket/re/time），不 import homeassistant，便于离线单测；
- 只读：所有命令都在白名单里，不做任何 ``sendcmd 1 DB set`` 之类的写操作；
- 单连接串行：一次轮询把所有命令拼成一行执行，用 echo 标记分段，
  避免多次往返（实测 8 条命令 <1s）。

解析函数都是纯函数，可脱离设备单测。
"""
from __future__ import annotations

import re
import socket
import time
from typing import Any, Iterable

IAC = 0xFF
SB = 0xFA
SE = 0xF0

DEFAULT_PORT = 23
DEFAULT_TIMEOUT = 10.0
READ_IDLE = 0.35


class TelnetError(Exception):
    """Telnet 连接/命令执行失败。"""


class TelnetAuthError(TelnetError):
    """登录被拒绝（口令错误或账号锁定）。"""


# ----------------------------------------------------------------- 纯函数 ----
def strip_iac(data: bytes) -> bytes:
    """剔除 Telnet 协商序列（IAC ...），只保留业务输出。"""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        byte = data[i]
        if byte != IAC:
            out.append(byte)
            i += 1
            continue
        if i + 1 >= n:
            break
        cmd = data[i + 1]
        if cmd in (0xFB, 0xFC, 0xFD, 0xFE):      # WILL/WONT/DO/DONT + option
            i += 3
        elif cmd == 0xF1:                        # NOP
            i += 2
        elif cmd == SB:                          # 子协商，读到 IAC SE
            i += 2
            while i < n:
                if data[i] == IAC and i + 1 < n and data[i + 1] == SE:
                    i += 2
                    break
                i += 1
        else:
            i += 2
    return bytes(out)


def clean(raw: bytes) -> str:
    """去掉 ANSI/回显噪声，统一换行。"""
    text = strip_iac(raw).decode('utf-8', 'replace')
    text = re.sub(r'\x1b\[[0-9;?]*[a-zA-Z]', '', text)
    text = re.sub(r'\x1b\][^\x07]*\x07', '', text)
    return text.replace('\r\r\n', '\n').replace('\r\n', '\n').replace('\r', '\n')


def parse_db_table(text: str) -> list[dict[str, str]]:
    """解析 ``sendcmd 1 DB p <table>`` 的 XML 表。"""
    rows: list[dict[str, str]] = []
    for block in re.findall(r'<Row No="\d+">(.*?)</Row>', text, re.S):
        rows.append(dict(re.findall(r'<DM name="([^"]+)" val="([^"]*)"', block)))
    return rows


def parse_hostapd(text: str) -> list[dict[str, str]]:
    """解析 ``hostapd_cli -i <iface> all_sta``。"""
    out: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for line in text.splitlines():
        line = line.strip()
        if re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', line, re.I):
            cur = {'mac': line.upper()}
            out.append(cur)
        elif cur is not None and '=' in line:
            key, value = line.split('=', 1)
            cur[key] = value.strip()
    return out


def parse_net_dev(text: str) -> dict[str, dict[str, int]]:
    """/proc/net/dev → {iface: {rx_bytes, rx_errs, rx_drop, tx_bytes, tx_errs, tx_drop}}。"""
    result: dict[str, dict[str, int]] = {}
    for line in text.splitlines():
        if ':' not in line:
            continue
        name, rest = line.split(':', 1)
        vals = rest.split()
        if len(vals) < 12:
            continue
        result[name.strip()] = {
            'rx_bytes': int(vals[0]), 'rx_errs': int(vals[2]), 'rx_drop': int(vals[3]),
            'tx_bytes': int(vals[8]), 'tx_errs': int(vals[10]), 'tx_drop': int(vals[11]),
        }
    return result


def parse_tempsensor(text: str) -> int | None:
    """``/proc/tempsensor`` 的 ``temper value``（摄氏，1℃ 粒度，慢变量）。"""
    match = re.search(r'temper\s+value:\s*(-?\d+)', text)
    return int(match.group(1)) if match else None


def parse_cpuusage(text: str) -> list[float]:
    """``/proc/cpuusage`` → 每核占用百分比。"""
    return [float(p) for _, p in re.findall(r'\[(\d+)\]Usage:\s*([\d.]+)%', text)]


def parse_free(text: str) -> dict[str, int | float | None]:
    """BusyBox ``free`` → 内存总量 / 已用 / 可用 / 使用率。"""
    for line in (text or '').splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == 'Mem:':
            try:
                total, used, free = (int(parts[1]), int(parts[2]), int(parts[3]))
            except ValueError:
                break
            return {
                'total_kb': total,
                'used_kb': used,
                'free_kb': free,
                'usage_percent': round(used / total * 100, 1) if total else None,
            }
    return {}


def parse_uptime(text: str) -> float | None:
    match = re.match(r'\s*([\d.]+)', text)
    return float(match.group(1)) if match else None


def parse_inet6_lla(text: str) -> str | None:
    """``/proc/net/if_inet6`` → 首个非回退 IPv6 链路本地地址。"""
    for line in (text or '').splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        raw = parts[0]
        if len(raw) != 32 or not re.fullmatch(r'[0-9a-f]{32}', raw, re.I):
            continue
        if raw == '0' * 32 or parts[1] == 'lo':
            continue
        return ':'.join(raw[i:i + 4] for i in range(0, 32, 4))
    return None


def parse_ppp_uptime(stat_text: str, uptime: float | None) -> float | None:
    """``pppd`` 的 ``/proc/<pid>/stat`` + ``/proc/uptime`` → PPPoE 会话秒数。

    固件的 ``WANCPPPStatus.OnLineTime`` 在本机给的是 42949443 这种假值，
    Web 又可能被其他管理客户端占用；``pppd`` 进程启动时间是稳定可算的。
    """
    if not uptime:
        return None
    tail = re.search(r'\)\s+([^\n]+)$', stat_text or '')
    if not tail:
        return None
    fields = tail.group(1).split()
    # /proc/<pid>/stat 第 22 个字段是 starttime（时钟滴答），去掉前 3 个字段
    if len(fields) < 20:
        return None
    try:
        start_ticks = int(fields[19])
    except ValueError:
        return None
    seconds = uptime - start_ticks / 100.0
    return round(seconds) if seconds > 0 else None


def parse_arp(text: str) -> dict[str, str]:
    """``/proc/net/arp`` → {mac: ip}。"""
    out: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4 and re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', parts[3], re.I):
            out[parts[3].upper()] = parts[0]
    return out


def parse_switch_ports(text: str) -> dict[str, int]:
    """``switchtst -gpstatics N`` → 关键计数器。"""
    keep = ('inbytes', 'outbytes', 'inpkts', 'outpkts', 'inerror', 'outerror',
            'indiscard', 'outdiscard')
    raw = dict(re.findall(r'Statistics\d\.(\w+)\s*=\s*(\d+)', text))
    return {k: int(v) for k, v in raw.items() if k in keep}


def parse_hostapd_status(text: str) -> dict[str, Any]:
    """``hostapd_cli -i <iface> status`` → 信道/带宽/各 BSSID 在线数。"""
    info = dict(re.findall(r'^(\w+)=(.*)$', text, re.M))
    ssids = {idx: name for idx, name in re.findall(r'ssid\[(\d+)\]=(.*)', text)}
    counts = {idx: int(v) for idx, v in re.findall(r'num_sta\[(\d+)\]=(\d+)', text)}
    return {
        'channel': info.get('channel'),
        'freq': info.get('freq'),
        'width': info.get('eht_oper_chwidth') or info.get('he_oper_chwidth'),
        'max_txpower': info.get('max_txpower'),
        'ssids': ssids,
        'stations': counts,
        'state': info.get('state'),
    }


def parse_iwconfig(text: str) -> dict[str, dict[str, str]]:
    """``iwconfig`` → {iface: {mode, essid, channel, bitrate}}，用于发现 AP 接口。"""
    out: dict[str, dict[str, str]] = {}
    cur = None
    for line in text.splitlines():
        head = re.match(r'^(\S+)\s+(?:IEEE|no wireless extensions)', line)
        if head:
            cur = head.group(1)
            if 'no wireless extensions' in line:
                cur = None
                continue
            out[cur] = {}
            mode = re.search(r'Mode:(\w+)', line)
            if mode:
                out[cur]['mode'] = mode.group(1)
            continue
        if cur is None:
            continue
        for key, pattern in (('mode', r'Mode:(\w+)'),
                             ('essid', r'ESSID:"([^"]*)"'),
                             ('channel', r'Channel:(\d+)'),
                             ('bitrate', r'Bit Rate[=:]\s*([\d.]+\s*[kKmMgG]?b/s)')):
            m = re.search(pattern, line)
            if m and key not in out[cur]:
                out[cur][key] = m.group(1)
    return out


# ------------------------------------------------------------------ 会话 ----
class TelnetSession:
    """一条 telnet 连接，串行执行只读命令。"""

    def __init__(self, host: str, username: str, password: str,
                 port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._buf = b''
        self.caps: dict[str, Any] = {}

    # -- 连接 ---------------------------------------------------------
    def connect(self) -> None:
        if self._sock is not None:
            return
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as err:
            raise TelnetError(f'无法连接 {self.host}:{self.port}: {err}') from err
        self._sock.settimeout(0.4)
        self._login()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def __enter__(self) -> 'TelnetSession':
        self.connect()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- 底层读写 -----------------------------------------------------
    def _read(self, idle: float = READ_IDLE, limit: float = 20.0) -> str:
        assert self._sock is not None
        start = last = time.time()
        while time.time() - start < limit:
            try:
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise TelnetError('连接被对端关闭')
                self._buf += chunk
                last = time.time()
            except socket.timeout:
                if time.time() - last > idle:
                    break
        raw, self._buf = self._buf, b''
        return clean(raw)

    def _wait_for(self, patterns: Iterable[bytes], timeout: float = 8.0) -> bytes | None:
        assert self._sock is not None
        start = time.time()
        while time.time() - start < timeout:
            try:
                chunk = self._sock.recv(65536)
                if not chunk:
                    break
                self._buf += chunk
            except socket.timeout:
                pass
            for pattern in patterns:
                if pattern in self._buf:
                    self._buf = b''
                    return pattern
        return None

    def _login(self) -> None:
        assert self._sock is not None
        self._wait_for([b'ogin:', b'login:'], timeout=8)
        self._send(self.username + '\n')
        got = self._wait_for([b'assword', b'Password'], timeout=8)
        if got is None:
            raise TelnetAuthError('未出现口令提示（登录流程与预期不符）')
        self._send(self.password + '\n')
        if self._wait_for([b'#', b'$'], timeout=8) is None:
            raise TelnetAuthError('登录失败：未获得 shell 提示符')
        self._read(idle=0.3)

    def _send(self, data: str) -> None:
        assert self._sock is not None
        try:
            self._sock.sendall(data.encode('utf-8'))
        except OSError as err:
            self.close()
            raise TelnetError(f'发送失败: {err}') from err

    # -- 命令 ---------------------------------------------------------
    def run(self, command: str) -> str:
        """执行单条命令，返回去掉回显的输出。"""
        return self.run_multi([command])[0]

    def run_multi(self, commands: list[str]) -> list[str]:
        """一次往返执行多条命令，按设备端 echo 标记切分。

        标记形如 ``M<idx>_<pid>``，在路由器上展开后才出现具体数字，
        因此不会与命令回显里的 ``M<idx>_$$`` 混淆。标记位于每条命令
        输出的**末尾**，所以第 idx 段是「上一个标记之后 ~ 本标记之前」。
        """
        if not commands:
            return []
        self.connect()
        script = '\n'.join(f'{cmd}; echo "M{idx}_$$"' for idx, cmd in enumerate(commands))
        self._send(script + '\n')
        text = self._read(idle=READ_IDLE, limit=max(20.0, 2.0 * len(commands)))
        self._buf = b''

        marks = list(re.finditer(r'M(\d+)_\d+', text))
        parts = [''] * len(commands)
        prev_end = 0
        for match in marks:
            idx = int(match.group(1))
            if idx < len(commands):
                parts[idx] = self._strip_echo(text[prev_end:match.start()])
            prev_end = match.end()
        return parts

    @staticmethod
    def _strip_echo(section: str) -> str:
        """去掉开头的提示符与命令回显行。"""
        lines = section.splitlines()
        while lines:
            head = lines[0].strip()
            if not head or '$$' in head or head.startswith('/ #') or re.fullmatch(r'[\w@:~/-]*#', head):
                lines.pop(0)
                continue
            break
        return '\n'.join(lines).strip('\n')

    # -- 能力探测 -----------------------------------------------------
    def detect(self) -> dict[str, Any]:
        """探测本固件支持哪些接口/表，结果缓存在 ``self.caps``。"""
        if self.caps:
            return self.caps
        iwconfig, tables, ports = self.run_multi([
            'iwconfig',
            'sendcmd 1 DB all',
            "ls /sys/class/net",
        ])
        ap_ifaces = [name for name, info in parse_iwconfig(iwconfig).items()
                     if info.get('mode', '').lower() == 'master']
        table_names = set(re.findall(r'^\s*\d+\s+(\S+)\s*$', tables, re.M))
        self.caps = {
            'ap_ifaces': ap_ifaces,
            'tables': table_names,
            'net_ifaces': [x.strip() for x in ports.splitlines() if x.strip()],
            'has_switchtst': 'switchtst' in self.run_multi(['which switchtst'])[0],
        }
        return self.caps


# ------------------------------------------------------------ 组合与采集 ----
def build_clients(access_dev: list[dict[str, str]],
                  wlan_ad: list[dict[str, str]],
                  sta_by_iface: dict[str, list[dict[str, str]]]) -> dict[str, dict[str, Any]]:
    """把三张表按 MAC 合并成一个客户端字典。"""
    clients: dict[str, dict[str, Any]] = {}

    for row in access_dev:
        mac = (row.get('MACAddress') or '').upper()
        if not mac or set(mac) == {'0', ':'}:
            continue
        clients[mac] = {
            'mac': mac,
            'ip': row.get('IPAddress') or '',
            'hostname': row.get('DevName') or row.get('HostName') or '',
            'interface': row.get('Interface') or '',
            'active': row.get('Active') == '1',
            'ipv6': row.get('IPV6Addr') or row.get('IPV6Address') or '',
            'last_connection': row.get('ActiveTime') or row.get('InactiveTime') or '',
            'online_time': int(row.get('OnlineTime') or 0),
            'vendor_class': row.get('VendorClassID') or '',
            # LaninfoDev 提供的设备画像 / 流量，作为 WLANAD / hostapd 的兜底
            'band': row.get('Band') or '',
            'rssi': _int(row.get('Rssi')),
            'snr': _int(row.get('snr')),
            'parent_device': row.get('ParentDeviceName') or '',
            'device_type': row.get('Type') or row.get('DevType') or '',
            'sta_rx_bytes': _int(row.get('BytesReceived')) or 0,
            'sta_tx_bytes': _int(row.get('ByetsSend')) or 0,
        }

    for row in wlan_ad:
        mac = (row.get('MACAddr') or '').upper()
        if not mac:
            continue
        entry = clients.setdefault(mac, {'mac': mac, 'ip': row.get('IPAddr') or '', 'active': True})
        entry.update({
            'ap_view': row.get('WLANViewName') or '',
            'rssi': _int(row.get('RSSI')),
            'snr': _int(row.get('SNR')),
            'mcs': _int(row.get('MCS')),
            'phy_tx_rate': _int(row.get('TXRate')),
            'phy_rx_rate': _int(row.get('RXRate')),
            'wifi_mode': row.get('CurrentMode') or '',
            'dev_name': row.get('DeviceName') or '',
            'ipv6': entry.get('ipv6') or row.get('IPV6Addr') or '',
        })

    for iface, stations in sta_by_iface.items():
        for station in stations:
            mac = station.get('mac', '').upper()
            if not mac:
                continue
            entry = clients.setdefault(mac, {'mac': mac, 'ip': '', 'active': True})
            entry.update({
                'interface': entry.get('interface') or iface,
                'sta_signal': _int(station.get('signal')),
                'sta_rx_bytes': _int(station.get('rx_bytes')),
                'sta_tx_bytes': _int(station.get('tx_bytes')),
                'sta_rx_rate': station.get('rx_rate_info') or '',
                'sta_tx_rate': station.get('tx_rate_info') or '',
                'connected_time': _int(station.get('connected_time')),
                'inactive_ms': _int(station.get('inactive_msec')),
            })
    return clients


CONFIG_TABLES = (
    'FWDMZ', 'DDNSClient', 'QOSBasic', 'WlanTimeCfg', 'LedTimerCfg',
    'AutoReboot', 'MultiAPMaster', 'ParentControlGroup', 'PortControl',
    'P1905DeviceInfo', 'dualWan',
)

# 这些表可以直接替代一部分 Web 慢周期数据
TELNET_INFO_TABLES = (
    'DevInfo', 'NatPtMapping', 'MultiAPDomain', 'MultiAPMaster',
    'SNTP', 'TimeSynInfo',
)


def parse_dev_info(rows: list[dict[str, str]]) -> dict[str, Any]:
    """``DevInfo`` → 设备基础信息（型号 / 厂商 / 序列号 / 固件版本）。"""
    row = rows[0] if rows else {}
    out: dict[str, Any] = {}
    for key, target in (
        ('ModelName', 'model'),
        ('ManuFacturer', 'manufacturer'),
        ('SerialNumber', 'serial_number'),
        ('SoftwareVer', 'software_version'),
        ('HardwareVer', 'hardware_version'),
        ('BootVer', 'boot_version'),
        ('VerDate', 'firmware_date'),
    ):
        value = (row.get(key) or '').strip()
        if value:
            out[target] = value
    raw = out.get('firmware_date', '')
    if isinstance(raw, str) and len(raw) >= 8 and raw[:8].isdigit():
        out['firmware_date'] = f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"
    return out


def parse_roam_thresholds(domain_rows: list[dict[str, str]],
                          master_rows: list[dict[str, str]]) -> dict[str, Any]:
    """``MultiAPDomain`` + ``MultiAPMaster`` → 漫游阈值与开关。"""
    # 有多个 SSID 域时，只取当前生效的域，避免误读访客网络的阈值
    domain = next((row for row in domain_rows
                   if (row.get('DomainUsed') or '') == '1'), None)
    if domain is None:
        domain = domain_rows[0] if domain_rows else {}
    master = master_rows[0] if master_rows else {}
    return {
        'rssi_24g': _int(domain.get('RoamRssiLmt24G')) or 0,
        'rssi_5g': _int(domain.get('RoamRssiLmt5G')) or 0,
        'legacy_roam': domain.get('EnLegacyStaRoam') == '1',
        'btm_kickoff': master.get('EnBtmKickoff') == '1',
        'roam_kick': master.get('EnRoamKick') == '1',
    }


def parse_ntp_status(rows: list[dict[str, str]],
                     time_rows: list[dict[str, str]],
                     local_time: str | None = None) -> dict[str, Any]:
    """``SNTP`` / ``TimeSynInfo`` → NTP 同步状态与本地时间。"""
    row = rows[0] if rows else {}
    sync = (row.get('SynStatus') or row.get('SynStatusCode') or '').strip()
    if not sync:
        for entry in time_rows:
            if (entry.get('isSynchronized') or '') == '1':
                sync = '1'
                break
    return {
        'sync_status_code': sync,
        'local_time': local_time or '',
    }


def _first_line(text: str | None) -> str | None:
    for line in (text or '').splitlines():
        line = line.strip()
        if line:
            return line
    return None


WIFI_ROLES = {
    'DEV.WIFI.AP1': ('wifi', '2.4ghz'),
    'DEV.WIFI.AP2': ('guest_wifi', '2.4ghz'),
    'DEV.WIFI.AP3': ('wifi_compat', '2.4ghz'),
    'DEV.WIFI.AP5': ('wifi', '5ghz'),
    'DEV.WIFI.AP6': ('guest_wifi', '5ghz'),
    'DEV.WIFI.AP7': ('wifi_compat', '5ghz'),
}


def parse_wifi(text: str) -> dict[str, Any]:
    """``sendcmd 1 DB pf WLANCfg`` 导出内容 → 与 Web 同形的 wifi/guest/compat。"""
    out: dict[str, Any] = {'wifi': {'main': {}}, 'guest_wifi': {}, 'wifi_compat': {}}
    for block in re.findall(r'<Row No="\d+">(.*?)</Row>', text, re.S):
        row = dict(re.findall(r'<DM name="([^"]+)" val="([^"]*)"', block))
        role = WIFI_ROLES.get(row.get('ViewName', ''))
        if not role:
            continue
        section, band = role
        entry = {
            'ssid': row.get('ESSID') or '',
            'enabled': (row.get('Enable') or '0') == '1',
            'hidden': (row.get('ESSIDHideEnable') or '0') == '1',
            'inst_id': row.get('ViewName') or '',
        }
        if section == 'wifi':
            out['wifi']['main'][band] = entry
        else:
            out[section][band] = entry
    return out


def parse_config(outputs: dict[str, str]) -> dict[str, Any]:
    """把配置类 DB 表解析成集成内部使用的形状（与 Web 的 key 对齐）。"""
    def table(name: str) -> list[dict[str, str]]:
        return parse_db_table(outputs.get(f'sendcmd 1 DB p {name}', ''))

    def flag(rows: list[dict[str, str]], key: str) -> bool:
        return bool(rows) and (rows[0].get(key) or '0') == '1'

    def clock(hour: Any, minute: Any) -> str | None:
        try:
            return f"{int(str(hour).strip()):02d}:{int(str(minute).strip()):02d}"
        except (TypeError, ValueError):
            return None

    dmz = table('FWDMZ')
    ddns = table('DDNSClient')
    qos = table('QOSBasic')
    timer = table('WlanTimeCfg')
    led = table('LedTimerCfg')
    autoboot = table('AutoReboot')
    p1905 = table('P1905DeviceInfo')
    dual = table('dualWan')

    timer_row = timer[0] if timer else {}
    wifi_timer: dict[str, Any] = {'enabled': flag(timer, 'TimerEnable')}
    start = (clock(timer_row.get('TimeStartHour'), timer_row.get('TimeStartMin'))
             or clock(timer_row.get('StartHour'), timer_row.get('StartMin')))
    end = (clock(timer_row.get('TimeEndHour'), timer_row.get('TimeEndMin'))
           or clock(timer_row.get('EndHour'), timer_row.get('EndMin')))
    if not (start and end):
        match = re.search(
            r'(\d{1,2}):(\d{2})\s*[-~]\s*(\d{1,2}):(\d{2})',
            str(timer_row.get('TimeSetRule') or ''),
        )
        if match:
            start = start or clock(match.group(1), match.group(2))
            end = end or clock(match.group(3), match.group(4))
    if start:
        wifi_timer['start'] = start
    if end:
        wifi_timer['end'] = end

    return {
        'dmz': {'enable': flag(dmz, 'Enable')},
        'ddns': {
            'enable': flag(ddns, 'Enable'),
            'status': (ddns[0].get('Status') if ddns else '') or 'Disconnected',
        },
        'qos': {'enable': flag(qos, 'Enable')},
        'wifi_timer': wifi_timer,
        'system': {
            'led': {'schedule_enabled': flag(led, 'LedSchedule')},
            'auto_restart': {'enabled': flag(autoboot, 'Enable')},
        },
        # 注意：漫游阈值（RoamRssiLmt*）、端口转发数、家长控制数这三项
        # Web 读的是运行时结构，DB 里查不到一致的值（实测 -110 vs -60、
        # 3 vs 6、0 vs 1），因此仍由 Web 提供，这里不输出。
        'device': {'mesh_enabled': bool(p1905)},
        'dual_wan': {'enable': flag(dual, 'Enable')},
    }


def _int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def collect(session: TelnetSession, full: bool = False,
            switch_ports: Iterable[int] = (1, 2, 3)) -> dict[str, Any]:
    """采集一轮数据。``full=False`` 只取 5s 级的快变量。"""
    caps = session.detect()
    ap_ifaces: list[str] = caps.get('ap_ifaces') or ['wlan0', 'wlan4']
    tables: set[str] = caps.get('tables') or set()

    commands = [
        'sendcmd 1 DB p LaninfoDev',
        'sendcmd 1 DB p WLANAD',
        'sendcmd 1 DB p WANCPPPStatus',
        *[f'hostapd_cli -i {iface} all_sta' for iface in ap_ifaces],
        'cat /proc/net/dev',
        'cat /proc/uptime',
        'cat /proc/cpuusage',
        'free',
        'cat /proc/net/arp',
        'cat /proc/net/nf_conntrack | wc -l',
        'cat /proc/tempsensor',
        'sendcmd 1 DB p InterfaceStatus',
        *[f'hostapd_cli -i {iface} status' for iface in ap_ifaces],
        'iwconfig',
        "pid=$(ps | grep pppd | awk '{print $1}' | sed -n '1p'); echo PID=$pid; cat /proc/$pid/stat",
    ]
    extra: list[str] = []
    if full:
        if 'DHCPSHostInfo' in tables:
            extra.append('sendcmd 1 DB p DHCPSHostInfo')

        if 'WLANCfg' in tables:
            extra.append('sendcmd 1 DB p WLANCfg')
        extra.extend(f'sendcmd 1 DB p {table}' for table in CONFIG_TABLES)
        extra.extend(f'sendcmd 1 DB p {table}' for table in TELNET_INFO_TABLES)
        # WLANCfg 用 pf 导出：p 输出会把 ESSID 掩码成 ***
        extra.extend(['sendcmd 1 DB pf WLANCfg', 'cat /var/tmp/dbtable'])
        extra.extend(['cat /proc/zte/verinfo/softVersion',
                      'cat /proc/zte/verinfo/hardVersion',
                      'cat /proc/zte/verinfo/verdate',
                      'cat /proc/net/if_inet6', 'date'])
        if caps.get('has_switchtst'):
            extra.extend(f'switchtst -gpstatics {port}' for port in switch_ports)

    outputs = dict(zip(commands + extra, session.run_multi(commands + extra)))

    sta_by_iface = {iface: parse_hostapd(outputs.get(f'hostapd_cli -i {iface} all_sta', ''))
                    for iface in ap_ifaces}
    clients = build_clients(parse_db_table(outputs['sendcmd 1 DB p LaninfoDev']),
                            parse_db_table(outputs['sendcmd 1 DB p WLANAD']),
                            sta_by_iface)

    wan_rows = parse_db_table(outputs['sendcmd 1 DB p WANCPPPStatus'])
    wan = wan_rows[0] if wan_rows else {}
    snapshot: dict[str, Any] = {
        'ts': time.time(),
        'caps': caps,
        'clients': clients,
        'wan': {k: wan.get(k) for k in ('LocalIPAddr', 'RemoteIP', 'DNS1', 'DNS2', 'PeerMAC',
                                        'SessionID', 'MRU', 'OnLineTime', 'ConnStatus',
                                        'IF_ID', 'ConnStatus6')} if wan else {},
        'counters': parse_net_dev(outputs['cat /proc/net/dev']),
        'arp': parse_arp(outputs['cat /proc/net/arp']),
        'uptime': parse_uptime(outputs['cat /proc/uptime']),
        'cpu': parse_cpuusage(outputs['cat /proc/cpuusage']),
        'memory': parse_free(outputs.get('free', '')),
        'temperature': parse_tempsensor(outputs['cat /proc/tempsensor']),
        'conntrack': _int(re.sub(r'\D', '', outputs['cat /proc/net/nf_conntrack | wc -l'] or '')),
    }

    snapshot['if_status'] = parse_db_table(outputs.get('sendcmd 1 DB p InterfaceStatus', ''))
    snapshot['ipv6_lla'] = parse_inet6_lla(outputs.get('cat /proc/net/if_inet6', ''))
    snapshot['iwconfig'] = parse_iwconfig(outputs.get('iwconfig', ''))
    snapshot['ppp_uptime'] = parse_ppp_uptime(
        outputs.get("pid=$(ps | grep pppd | awk '{print $1}' | sed -n '1p'); echo PID=$pid; cat /proc/$pid/stat", ''),
        snapshot.get('uptime'),
    )
    snapshot['radios'] = {iface: parse_hostapd_status(outputs.get(f'hostapd_cli -i {iface} status', ''))
                          for iface in ap_ifaces}
    snapshot['radio'] = {iface: {'channel': (snapshot['radios'].get(iface) or {}).get('channel')}
                         for iface in ap_ifaces}

    if full:
        snapshot['dhcp'] = {row.get('MacAddr', '').upper(): row
                            for row in parse_db_table(outputs.get('sendcmd 1 DB p DHCPSHostInfo', ''))}
        snapshot['wlan_cfg'] = parse_db_table(outputs.get('sendcmd 1 DB p WLANCfg', ''))
        snapshot['config'] = parse_config(outputs)
        snapshot['wifi'] = parse_wifi(outputs.get('cat /var/tmp/dbtable', ''))
        snapshot['device_info'] = {
            'software_version': _first_line(outputs.get('cat /proc/zte/verinfo/softVersion')),
            'hardware_version': _first_line(outputs.get('cat /proc/zte/verinfo/hardVersion')),
            'firmware_date': _first_line(outputs.get('cat /proc/zte/verinfo/verdate')),
            'local_time': _first_line(outputs.get('date')),
        }
        snapshot['dev_info'] = parse_dev_info(
            parse_db_table(outputs.get('sendcmd 1 DB p DevInfo', ''))
        )
        snapshot['portfw_count'] = len(
            parse_db_table(outputs.get('sendcmd 1 DB p NatPtMapping', ''))
        )
        snapshot['roam'] = parse_roam_thresholds(
            parse_db_table(outputs.get('sendcmd 1 DB p MultiAPDomain', '')),
            parse_db_table(outputs.get('sendcmd 1 DB p MultiAPMaster', '')),
        )
        snapshot['ntp'] = parse_ntp_status(
            parse_db_table(outputs.get('sendcmd 1 DB p SNTP', '')),
            parse_db_table(outputs.get('sendcmd 1 DB p TimeSynInfo', '')),
            snapshot['device_info'].get('local_time'),
        )
        snapshot['switch_ports'] = {
            str(port): parse_switch_ports(outputs.get(f'switchtst -gpstatics {port}', ''))
            for port in switch_ports
        }
    return snapshot
