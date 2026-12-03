#!/usr/bin/env python3
"""生成/更新设备元数据映射（devices.json）。

流程：
1. Web 登录，读 `localnet_lan_info_lua`（DevName / 类型 / 父节点 / 访客）；
2. Telnet 采集一轮，拿 DHCP 租约（判断固定 IP）与当前在线客户端；
3. 合并进映射，跑一次冲突检测（shared_ip / shared_mac / unknown_device）；
4. 写出 JSON 并打印统计。

用法（凭据走环境变量，避免落盘）：
    set ROUTER_USER=admin
    set ROUTER_PASS=***
    set ROUTER_TELNET_USER=root
    set ROUTER_TELNET_PASS=***
    python tools/sync_devices.py --host 192.168.2.1 --out devices.json

    --refresh-names  覆盖手工改过的名字（默认保留 name_source=manual 的条目）
    --dry-run        只打印，不写文件
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.join(_HERE, '..', 'custom_components', 'zte_router_hass')


def load_modules():
    """把集成里的纯 Python 模块当独立包加载（__init__.py 依赖 HA，不能直接 import）。"""
    pkg_name = 'zr_shim'
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [_PKG_DIR]
    sys.modules[pkg_name] = pkg
    modules = {}
    for name in ('const', 'zte_client', 'telnet_client', 'device_map', 'telnet_payload'):
        spec = importlib.util.spec_from_file_location(f'{pkg_name}.{name}',
                                                      os.path.join(_PKG_DIR, f'{name}.py'))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        modules[name] = module
    return modules


def main() -> int:
    ap = argparse.ArgumentParser(description='生成路由器设备元数据映射')
    ap.add_argument('--host', default='192.168.2.1')
    ap.add_argument('--out', default='devices.json')
    ap.add_argument('--refresh-names', action='store_true',
                    help='用 Web 名字覆盖手工命名（name_source=manual）')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    mods = load_modules()
    ZTERouterClient = mods['zte_client'].ZTERouterClient
    TelnetSession = mods['telnet_client'].TelnetSession
    telnet_client = mods['telnet_client']
    DeviceMap = mods['device_map'].DeviceMap

    web_user = os.environ.get('ROUTER_USER', 'admin')
    web_pass = os.environ.get('ROUTER_PASS', '')
    tn_user = os.environ.get('ROUTER_TELNET_USER', 'root')
    tn_pass = os.environ.get('ROUTER_TELNET_PASS', '')

    print(f'[1/4] Web 登录 {args.host} …')
    client = ZTERouterClient(args.host, web_user, web_pass, timeout=10)
    client.login()
    web_devices = client.get_lan_devices()
    client.close()
    print(f'      lan_info 设备 {len(web_devices)} 台')

    print(f'[2/4] Telnet 采集 …')
    with TelnetSession(args.host, tn_user, tn_pass) as session:
        caps = session.detect()
        print(f'      AP 接口 {caps["ap_ifaces"]}，DB 表 {len(caps["tables"])} 张')
        snapshot = telnet_client.collect(session, full=True)
    dhcp_macs = set(snapshot.get('dhcp', {}))
    # 过滤 WAN 侧产物（PPPoE 对端 MAC 会以 IP=0.0.0.0 出现在 AccessDev 里）
    clients = {mac: info for mac, info in snapshot['clients'].items()
               if (info.get('ip') or '0.0.0.0') != '0.0.0.0'}
    print(f'      Telnet 客户端 {len(clients)} 台，DHCP 租约 {len(dhcp_macs)} 条')

    print('[3/4] 合并与冲突检测 …')
    mapping = DeviceMap.load(args.out)
    before = len(mapping)
    stats = mapping.merge_web(web_devices, dhcp_macs=dhcp_macs,
                              overwrite_names=args.refresh_names)
    events = mapping.observe(clients)
    matched = sum(1 for mac, info in clients.items()
                  if mapping.lookup(mac=mac, ip=info.get('ip')) is not None)
    print(f'      映射 {before} → {len(mapping)}（新增 {stats["added"]}，更新 {stats["updated"]}）')
    print(f'      Telnet 客户端匹配率 {matched}/{len(clients)}')

    if events:
        print('      事件：')
        for event in events:
            print(f'        - {event}')
    else:
        print('      事件：无')

    print('[4/4] 输出')
    for key, dev in sorted(mapping.devices.items()):
        flag = '固定IP' if dev.fixed_ip else 'DHCP '
        guest = ' 访客' if dev.is_guest else ''
        print(f'      {dev.ip or "-":15} {dev.mac:18} {flag}  {dev.parent or "-":16} {dev.name}{guest}')

    if args.dry_run:
        print('      --dry-run，未写文件')
    else:
        mapping.save(args.out)
        print(f'      已写入 {args.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
