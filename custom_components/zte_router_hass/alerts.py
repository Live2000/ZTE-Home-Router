"""阈值告警：从 Telnet 快照里判断是否需要提醒。

设计成纯函数，方便离线单测；由 coordinator 负责调用与派发
（事件 ``zte_router_hass_alert`` + 持久通知）。
"""
from __future__ import annotations

from typing import Any

# 本机 nf_conntrack_max = 20000；3000 属于日常水位，不告警。
NAT_CRITICAL = 18000       # 接近表满才提醒
TEMP_WARN = 95             # 板温
COOLDOWN = 1800            # 同一告警的冷却时间（秒）

ALERT_EVENT = "zte_router_hass_alert"


def evaluate(previous: dict[str, Any] | None, current: dict[str, Any],
             now: float, fired: dict[str, float]) -> list[dict[str, Any]]:
    """返回本轮需要发出的告警（已按冷却时间过滤，并就地更新 ``fired``）。"""
    alerts: list[dict[str, Any]] = []

    def add(kind: str, message: str, **extra: Any) -> None:
        last = fired.get(kind)
        if last is not None and now - last < COOLDOWN:
            return
        fired[kind] = now
        alerts.append({'type': kind, 'message': message, **extra})

    conntrack = current.get('conntrack')
    if isinstance(conntrack, int) and conntrack >= NAT_CRITICAL:
        add('nat_critical', f'NAT 会话数已达 {conntrack}，接近路由器表上限', value=conntrack)

    temp = current.get('temperature')
    if isinstance(temp, int) and temp >= TEMP_WARN:
        add('temperature', f'路由器板温 {temp}℃', value=temp)

    return alerts
