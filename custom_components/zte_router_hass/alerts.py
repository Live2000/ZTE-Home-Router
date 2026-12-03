"""阈值告警：从 Telnet 快照里判断是否需要提醒。

设计成纯函数，方便离线单测；由 coordinator 负责调用与派发
（事件 ``zte_router_hass_alert`` + 持久通知）。
"""
from __future__ import annotations

from typing import Any

NAT_WARN = 3000            # NAT 会话数告警线
NAT_CRITICAL = 6000        # 接近表满
WIFI_ERR_PER_MIN = 300     # 无线接口错误增速（个/分钟）
TEMP_WARN = 95             # 板温
COOLDOWN = 1800            # 同一告警的冷却时间（秒）

ALERT_EVENT = "zte_router_hass_alert"


def _rate(prev: int | None, cur: int | None, seconds: float) -> float:
    if prev is None or cur is None or seconds <= 0 or cur < prev:
        return 0.0
    return (cur - prev) / seconds * 60


def evaluate(previous: dict[str, Any] | None, current: dict[str, Any],
             now: float, fired: dict[str, float]) -> list[dict[str, Any]]:
    """返回本轮需要发出的告警（已按冷却时间过滤，并就地更新 ``fired``）。"""
    alerts: list[dict[str, Any]] = []
    previous = previous or {}
    seconds = now - (previous.get('ts') or 0)

    def add(kind: str, message: str, **extra: Any) -> None:
        last = fired.get(kind)
        if last is not None and now - last < COOLDOWN:
            return
        fired[kind] = now
        alerts.append({'type': kind, 'message': message, **extra})

    conntrack = current.get('conntrack')
    if isinstance(conntrack, int):
        if conntrack >= NAT_CRITICAL:
            add('nat_critical', f'NAT 会话数已达 {conntrack}，接近路由器表上限', value=conntrack)
        elif conntrack >= NAT_WARN:
            add('nat_high', f'NAT 会话数 {conntrack}，超过告警线 {NAT_WARN}', value=conntrack)

    temp = current.get('temperature')
    if isinstance(temp, int) and temp >= TEMP_WARN:
        add('temperature', f'路由器板温 {temp}℃', value=temp)

    prev_counters = previous.get('counters') or {}
    cur_counters = current.get('counters') or {}
    for iface, label in (('wlan0', '2.4GHz'), ('wlan4', '5GHz')):
        cur = cur_counters.get(iface) or {}
        old = prev_counters.get(iface) or {}
        delta = _rate(old.get('rx_errs'), cur.get('rx_errs'), seconds) + \
            _rate(old.get('tx_errs'), cur.get('tx_errs'), seconds)
        if delta >= WIFI_ERR_PER_MIN:
            add(f'wifi_errors_{iface}',
                f'{label} 接口错误增速 {int(delta)}/分钟（阈值 {WIFI_ERR_PER_MIN}）',
                iface=iface, rate=round(delta, 1))

    return alerts
