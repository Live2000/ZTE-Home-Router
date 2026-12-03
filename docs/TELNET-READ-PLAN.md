# 路由器集成改造方案：读走 Telnet、写走 Web、元数据走映射

> 状态：设计稿（未实现）
> 实测环境：巡天 BE5100 Pro+（ZXSLC SR7110），固件 V1.0.0.4B8.8000，BusyBox 1.17.2，Linux 5.4.196 aarch64
> 对拍原型：`<主仓库>/tools/net_probe.py`（web / telnet / compare / extras）

> **公开仓库脱敏约定**：本文档中的 MAC、内网 IP、设备名、主机名一律用 `<占位符>` 或
> `aa:bb:cc:dd:ee:01` / `192.168.1.100` 这类示例值。**禁止写入真实环境数据**，
> 包括设备清单、旁路由地址、agent 型号与序列号、固件下载链接等。

## 1. 目标与原则

| 项 | 决策 |
|---|---|
| 写操作（13 个开关 + 重启按钮） | **继续走 Web**。厂商 apply 序列未公开，改 DB 风险远大于收益；Web 的 `-1452` 回读校验是现成的安全网 |
| 实时读（5s 级） | **改走 Telnet**。不占管理会话、不抢占、字段更细 |
| 设备元数据（名称/品牌/型号/图标/别名/父节点） | **静态映射 + 按需刷新**。你已手工命名且设备固定 IP，稳态不需要每轮读 Web |
| Web 的剩余职责 | 写操作 + 元数据冷启动/增量刷新 + 拓扑兜底 |

核心收益：稳态下 Web 请求从「每 5s 7 个 + 每 30s 20 个」降到「≈0」，彻底摆脱单管理会话抢占（现在的 360s 让出机制可以退役或只用于写操作前的预检）。

## 2. Telnet 能拿到什么（实测）

### 2.1 已实测可读

| 类别 | 命令 | 关键字段（样例） |
|---|---|---|
| 客户端清单 | `sendcmd 1 DB p AccessDev` | MACAddress / IPAddress / HostName / Interface / InterfaceType / Active / IPV6Address / LastConnection / OnlineTime / VendorClassID |
| 无线客户端明细 | `sendcmd 1 DB p WLANAD` | RSSI(-39) / SNR(60) / MCS / TXRate(13000) / RXRate(19000) / CurrentMode(11n) / DeviceName / AssocDate / LinkTime / WLANViewName(AP1..AP8) |
| DHCP 租约 | `sendcmd 1 DB p DHCPSHostInfo` | MacAddr / IpAddr / HostName / PhyPort / **PhyPortAliasName（SSID1 / LAN2）** |
| WAN 状态 | `sendcmd 1 DB p WANCPPPStatus` | LocalIPAddr / RemoteIP / DNS1/2 / PeerMAC / SessionID / MRU / OnLineTime / ConnStatus |
| 接口状态/协商速率 | `sendcmd 1 DB p InterfaceStatus` | Alias(ETH_WAN/LAN1..3) / IFName / Status / **UpCurrBitRate（kbps，2500000=2.5G）** |
| Wi-Fi 配置 | `sendcmd 1 DB p WLANCfg` + `WLANSSID` | 8 个 AP：ESSID / Enable / ESSIDHideEnable / BeaconType / IfName / SSIDReference |
| Wi-Fi 总设置 | `sendcmd 1 DB p WLANSetting` | DualBandSync / MLOEnable / MESHMLOEnable / ESSIDSuffix |
| 双 WAN | `sendcmd 1 DB p dualWan` | Enable / Mode / Bind* |
| 射频实时 | `hostapd_cli -i wlan0 status` | channel / freq / eht_oper_chwidth / max_txpower / ssid[n] / num_sta[n] |
| 每终端无线 | `hostapd_cli -i wlan0 all_sta` | flags / signal / rx_bytes / tx_bytes / rx_rate_info / tx_rate_info / connected_time / inactive_msec |
| 网桥转发表 | `brctl showmacs br0` | MAC → 端口（1=eth1 2=eth2 3=eth3 4=wlan0 5=wlan4 6=wlan3 7=wlan7） |
| 交换芯片端口 | `switchtst -gpstatics N` | in/out bytes、包数、广播、inerror/outerror/indiscard/outdiscard、帧长分布 |
| 端口链路 | `switchtst -gplinkstatus N` | link / speed 枚举(3=1G, 4=2.5G) / duplex |
| 系统 | `/proc/uptime`、`/proc/loadavg`、`/proc/cpuusage`、`/proc/meminfo`、`free` | uptime 2317s、每核 CPU 14.19%/0.1% |
| 接口计数/错误 | `/proc/net/dev` | wlan0 rx_errs **24524** / tx_errs 1226；wlan4 仅 89/126 |
| IPv6 | `/proc/net/if_inet6` + `ip -6 route` | br0 LLA fe80::…；本机无 GUA |
| ARP | `/proc/net/arp` | 完整 IP↔MAC（含未租约设备） |
| NAT 会话 | `wc -l /proc/net/nf_conntrack` | 1091～1124 |
| 版本 | `/proc/zte/verinfo/{softVersion,hardVersion,verdate}` | V1.0.0.4B8.8000 |
| agent 发现 | `sendcmd 1 DB p P1905DeviceInfo` | MacAddr=<agent-mac>（子节点），IP 由 ARP 反查 |
| 温度 | `/proc/tempsensor` | 67～68（慢变量，见 §8） |

### 2.2 实测拿不到 / 只能近似

| 项 | 原因 | 处理 |
|---|---|---|
| 品牌 / 型号 / 图标名（`DisplayedVendor/Type/PictureName`） | cspd 用厂商指纹库现算；该库不在 `/bin/cspd`、`/etc`、`/usr`、`/var` 任何可读文件里（大概率云端/加密资源包） | 进静态映射 |
| 用户别名（`AliasName`） | App/云端下发；`AccessAlias`、`P1905DeviceAlias`、`AdevGroupDevice.DevAlias` 三表全空 | 进静态映射 |
| 父节点归属（有线回程） | agent 有线接入时，其客户端与直连客户端同处一个物理口（eth2 上 15 个 MAC，其中 11 个在 agent 后）；`MultiAPTopo`/`MultiAPCacheMac`/`MultiAPStaCfg` 全 0 行，归属只在 multiapd 内存 | 进静态映射；无线回程时用 `brctl` 端口自动判定 |
| 信道占用率 | `iw dev wlan0 survey dump` 返回空（驱动不支持） | 放弃 |
| 每终端重传次数 | `iw ... station dump` 只返回 1 条（驱动缺陷） | 放弃 |
| 光模块参数 | 本机无 PON 模块 | 放弃 |

## 3. 现有 59 个传感器如何替换

图例：✅ telnet 直接可取（已实测）｜🟡 DB 有表/可推导，需逐项验证｜❌ 保持 Web 或进映射

### 3.1 系统与信息

| 实体 | 现来源 | Telnet 来源 | 结论 |
|---|---|---|---|
| `uptime` | device_info | `/proc/uptime` | ✅ |
| `model` / `software_version` / `hardware_version` | device_info | `/proc/zte/verinfo/*` | ✅ |
| `manufacturer` / `serial_number` | device_info | 常量 ZTE / 待查（`verinfo` 无序列号，可能在 DB） | 🟡 |
| `work_mode` | device_info | DB `ChangeWanMode` / `WLANSetting.SpecialMode` | 🟡 |
| `mesh` | device_info | `P1905DeviceInfo` 行数 + `WLANSetting` | ✅ |
| `led` / `auto_restart` | system_settings | LED 走 `ledkey_ctl`；`auto_restart` = `AutoReboot.Enable`（实测 0） | 🟡 / ✅ |
| `connected_devices` | lan_devices | `AccessDev` 中 Active=1 且 IP≠0.0.0.0 的计数 | ✅ |
| `access_device_num` | lan_devices | 映射表条数（含离线） | ✅ |

### 3.2 WAN 与 IPv6

| 实体 | 现来源 | Telnet 来源 | 结论 |
|---|---|---|---|
| `wan_status` / `wan_connection_type` | wan | `WANCPPPStatus.ConnStatus` / `IF_ID` + `ip route` | ✅ |
| `wan_ip` / `wan_gateway` / `dns` | wan | `LocalIPAddr` / `RemoteIP` / `DNS1,DNS2` | ✅ |
| `wan_uptime` | wan | `OnLineTime` | ✅ |
| `wan_mac` | wan | `/sys/class/net/eth0/address` | ✅ |
| `wan_rx_bytes` / `wan_tx_bytes` | wan | `/proc/net/dev` 的 `ppp0` | ✅ |
| `wan_down_rate` / `wan_up_rate` | wan | 同上两次采样差值 | ✅ |
| `wan_negotiated_speed` | wan | `InterfaceStatus` 中 `Alias=ETH_WAN` 的 `UpCurrBitRate`（kbps） | ✅ |
| `dual_wan` | wan | `dualWan.Enable` | ✅ |
| `ipv6_status` / `ipv6_address` / `ipv6_lla` / `ipv6_gateway` | wan | `/proc/net/if_inet6` + `ip -6 route` | ✅（本机无 GUA，只有 LLA） |

### 3.3 Wi-Fi 主网 / 访客 / 兼容网

| 实体 | 现来源 | Telnet 来源 | 结论 |
|---|---|---|---|
| `ssid_2g` / `ssid_5g` | wifi | `WLANCfg.ESSID`（AP1/AP4）或 `hostapd status` | ✅ |
| `wifi_2g_status` / `wifi_5g_status` | wifi | `WLANCfg.Enable` + `num_sta` | ✅ |
| `wifi_2g_channel` / `wifi_5g_channel` | wifi_radio | `hostapd status.channel`（3 / 44） | ✅ |
| `wifi_2g_rate` / `wifi_5g_rate` | wifi_radio | `iwconfig` Bit Rate 或 `hostapd` 带宽×MCS 推算 | 🟡 |
| `guest_ssid_2g/5g` + `guest_wifi_*_status` | guest_wifi | `WLANCfg` AP2/AP6 | ✅（需 AP→角色映射，见 §5.3） |
| `compat_ssid_2g/5g` | wifi_compat | `WLANCfg` AP3/AP7 | ✅ |
| `wifi_timer` / `wifi_timer_window` | wifi_timer | `WlanTimeCfg` / `WLANScheduler`（本机为空） | 🟡（本机未启用） |
| `band_choice` | band | `WLANSetting` 相关字段 | 🟡 |

### 3.4 安全与其它配置

`dmz_status`、`ddns_status`、`qos_status`、`port_forward_rules`、`parental_devices`、`ntp_sync`、`roam_rssi_24g`、`roam_rssi_5g`、`roam_legacy_sta`：DB 里都有对应表（`PortControl`、`PortBinding`、`ParentControlGroup`、`MultiAPMaster` 等），但字段语义未逐项验证 —— 这一组建议**第一版仍走 Web 的 30s 慢轮询**，验证后再搬。

### 3.5 流量/时间/版本

| 实体 | 结论 |
|---|---|
| `total_rx` / `total_tx` | ✅ `br0` 计数（或各口求和） |
| `router_local_time` | ✅ `date`（注意返回的是 **UTC**，需按 HA 时区换算） |
| `firmware_date` | ✅ `/proc/zte/verinfo/verdate`（实测 `20260520154407`，需按 `%Y%m%d%H%M%S` 解析） |
| `wan_connection_type` 的 PPPoE 细节 | ✅ `SessionID` / `MRU` 可额外暴露 |

### 3.6 开关（13）与按钮（1）

全部保留 Web 通道，不迁移。理由：`sendcmd 1 DB set` 没有公开的 apply 序列，Wi-Fi 类改动需要重启 radio，写错会导致断网且需要重启路由器。

其中 `pause_tracker` 在 Telnet 读模式下语义变为"暂停 Telnet 轮询"，实现更简单。

### 3.7 device_tracker（每终端）

| 属性 | 现来源 | Telnet 来源 | 结论 |
|---|---|---|---|
| `mac` / `ip` | lan_devices | `AccessDev` 或 `ARP` | ✅ |
| `hostname` | lan_devices（App 显示名） | DHCP 主机名（`uplus-haier-…`）≠ 显示名 | ❌ 用映射里的显示名 |
| `connection_type` / `interface` / `band` | lan_devices | `Interface`（eth*/wlan*）+ `WLANAD.WLANViewName` | ✅ |
| `rssi` | lan_devices | `WLANAD.RSSI`（-39）/ `hostapd.signal` | ✅ |
| `is_guest` | lan_devices | AP 编号映射（AP2/AP6） | ✅ |
| `parent_device` | lan_devices（`ParentDeviceName`/`ParentDeviceMac`，**逐台自带**） | 无线回程：`brctl` 端口 6/7；有线回程：映射表 | 🟡 |
| `device_type` / `alias` | lan_devices / clients | 无 | ❌ 映射表 |
| `rx_bytes` / `tx_bytes` | lan_devices | `hostapd rx_bytes/tx_bytes`（仅无线）、`switchtst -gpstatics`（有线按口） | 🟡 |
| `up_rate` / `down_rate` | clients | 计数差值 | ✅ |
| `ipv6` / `ipv6_gua` | clients | `AccessDev.IPV6Address` / `WLANAD.IPV6Addr` | ✅ |
| `last_connection` | clients | `AccessDev.LastConnection` | ✅ |
| 新增：`snr` / `mcs` / `phy_tx_rate` / `phy_rx_rate` / `connected_time` / `inactive_ms` | — | `WLANAD` + `hostapd all_sta` | ➕ 见 §4 |

## 4. 新增实体（Telnet 独有，现有集成没有）

| 建议 key | 名称 | 来源 | 类型/单位 | 默认 |
|---|---|---|---|---|
| `lan1_rx_bytes` ~ `lan3_*` | LAN1-3 接收/发送流量 | `switchtst -gpstatics 1..3` | sensor，字节（total_increasing） | 启用 |
| `lan1_err` ~ `lan3_err` | LAN1-3 错误/丢弃 | 同上 `inerror/outerror/indiscard/outdiscard` | sensor，个 | 启用 |
| `lan1_link` ~ `lan3_link` | LAN1-3 链路 | `switchtst -gplinkstatus 1..3` + `InterfaceStatus.CurrBitRate` | binary_sensor + 速率属性 | 启用 |
| `wifi_2g_err_rate` / `wifi_5g_err_rate` | 无线错误率 | `/proc/net/dev` wlan0/wlan4 的 errs 差值 ÷ 包数 | sensor，% | 启用（2.4G 实测 24524 errs，很有价值） |
| `wifi_2g_clients` / `wifi_5g_clients` | 各频段在线数 | `hostapd status` 的 `num_sta` | sensor，个 | 启用 |
| `wifi_2g_bandwidth` / `wifi_5g_bandwidth` | 信道带宽 | `hostapd status` 的 `eht_oper_chwidth` | sensor，MHz | 诊断 |
| `wifi_txpower` | 发射功率 | `max_txpower` | sensor，dBm | 诊断 |
| `nat_sessions` | NAT 会话数 | `nf_conntrack` 行数 | sensor，个 | 启用 |
| `cpu_core1` / `cpu_core2` | 每核 CPU | `/proc/cpuusage` | sensor，% | 启用 |
| `wan_pppoe_session` | PPPoE 会话 | `SessionID` / `MRU` | sensor，诊断 | 诊断 |
| `board_temperature` | 板温 | `/proc/tempsensor` | sensor，℃，entity_category=diagnostic | 默认关闭 |
| `dhcp_leases` | DHCP 租约数 | `DHCPSHostInfo` 行数 | sensor，个 | 诊断 |

tracker 属性新增：`snr`、`mcs`、`phy_tx_rate`、`phy_rx_rate`、`connected_time`、`inactive_ms`、`lan_port`（有线时来自 `switchtst -showmac`）、`ssid`。

## 5. 架构

### 5.1 数据流

```
HA 实体
  ↑
Coordinator（单一）
  ├─ telnet_reader（5s，单连接串行）
  │    ├─ 客户端：AccessDev + WLANAD + DHCPSHostInfo（3 条 sendcmd）
  │    ├─ 无线：hostapd_cli status ×2 + all_sta ×2
  │    ├─ 计数：/proc/net/dev、/proc/uptime、/proc/cpuusage、nf_conntrack
  │    └─ 端口：switchtst -gpstatics 1..3（可 30s 一次）
  ├─ web_client（写操作 + 慢轮询；可配置为仅写）
  └─ device_map（JSON，读本地，按需刷新）
```

### 5.2 周期

| 内容 | 周期 | 通道 |
|---|---|---|
| 客户端/无线/计数 | 5s（可配 3–600） | telnet |
| 端口统计、射频状态、DHCP 租约 | 30s | telnet |
| 安全类配置（DMZ/DDNS/QoS/端口转发/家长控制） | 60s | web（保留） |
| 元数据映射校验 | 24h 或手动 | web（1 次全量） |
| 写操作 | 触发式 | web |

单次 telnet 批处理串成一行 `cmd1; cmd2; …`，实测 6 条命令 <1s，开销远低于 7 次 HTTP。

### 5.3 AP → 角色映射

`WLANCfg` 的 8 个 AP 与 `WLANSSID` 的 `Alias`（SSID1..SSID8）对应关系需要**每型号校准一次**，映射结果写进配置（默认按 ZTE 常见约定：AP1=2.4G 主、AP4=5G 主、AP2/AP6=访客、AP3/AP7=兼容网、AP5=MLO 或 5G 备）。启动时把 `WLANCfg.ESSID` 与 `hostapd status` 的 `ssid[n]` 对齐校验，不一致则自动推断并记 warning。

### 5.4 设备映射文件

位置：`config/.storage/zte_router_hass.devices.json`（或实体选项里的 JSON），结构：

```json
{
  "version": 1,
  "updated": "2026-12-03T09:20:00+08:00",
  "devices": {
    "aa:bb:cc:dd:ee:01": {
      "name": "示例设备",
      "brand": "haier",
      "type": "fridge",
      "alias": "",
      "parent": "巡天BE5100 Pro+",
      "ip": "192.168.1.100",
      "fixed_ip": true,
      "shared_mac": false,
      "name_source": "manual",
      "source": "web",
      "seen": "2026-12-03T09:20:00+08:00"
    }
  }
}
```

匹配优先级：**固定 IP → MAC → DHCP hostname**。理由见 §5.4.1：本网络里存在"一个 MAC 代表多台设备"的旁路由场景，也存在手机随机 MAC，单纯以 MAC 为主键会错配。

刷新触发：
1. Telnet 发现映射中不存在的 MAC/IP → 单台 `localnet_lan_detailinfo_lua`（1 次请求）；
2. 映射的 IP 与 Telnet 实际 IP 不一致 → 标记冲突，不自动覆盖（见 §5.4.1）；
3. 每日一次全量校验（Web `lan` 列表 vs 映射）→ 只报告新增/消失/改名，**名称不自动改写**；
4. 手动：重载集成或服务调用 `zte_router_hass.sync_devices`。

### 5.4.1 共享 MAC（旁路由/代理）与随机 MAC

**旁路由场景**：网络中有一台旁路由（MAC `<旁路由MAC>`、IP `<旁路由IP>`），同时充当网关和代理，部分设备的流量会经它转发。

先澄清字段语义（实测，见附录 C）：`localnet_lan_info_lua` 里同一台设备有两个名字 —— `DevName` 是后台显示名（用户命名或指纹结果），`HostName` 是设备自报的 DHCP 主机名（形如 `brand_model_xxxx`），后者可能被历史缓存污染（实测出现过同一 MAC 挂着别的设备名的情况）。**后台 UI 显示 `DevName`，所以 UI 是对的**；旧实现 `get_lan_devices()` 取的是 `HostName or DevName`，导致 HA 里显示的设备和后台不一致——该缺陷已在 **v1.0.7** 修复（`_device_display_name()`，`DevName` 优先）。

处理策略：

- 映射条目支持 `shared_mac: true` / `proxy: true` 标记；命中这类 MAC 时不按 MAC 建独立条目，改用 IP 区分；
- 一致性检测：同一 MAC 在 N 分钟内出现多个 IP，或同一 IP 换了 MAC → 记一条 `mac_conflict` 事件，**不自动改映射**，由用户确认；
- 显示名以用户手工命名为准（`name_source: manual`）。Web 的名称只在"用户点重新同步"时写入，避免被代理/缓存污染。

**手机随机 MAC**：iOS/Android 的私有地址会导致同一台设备换 MAC。这类设备优先按"固定 IP"或"DHCP hostname + 品牌"匹配，实在匹配不上时新建条目并在 UI 里标 `new`，不静默合并。

### 5.5 降级

| 情况 | 行为 |
|---|---|
| telnet 不可用 | 退回现有 Web 全量轮询（保留旧路径），实体不 unavailable |
| telnet 超时/断线 | 重连退避（5s→15s→60s），期间实体保持旧值 |
| Web 不可用 | 实体照常更新；仅写操作失败、元数据不刷新 |
| 映射缺该设备 | 用 DHCP 主机名 + MAC 兜底显示，后台补查一次 |

## 6. 安全与配置

- 新增配置项：`enable_telnet`（默认关）、`telnet_host`（默认同 host）、`telnet_port`（23）、`telnet_username`、`telnet_password`；口令存 HA config entry（HA 加密存储），不写入日志（日志只打长度）。
- 强烈建议路由器侧限制来源：`iptables -I INPUT -p tcp --dport 23 ! -s <HA 主机 IP> -j DROP`（只允许 HA 主机）。
- 登录失败不做无限重试（避免触发锁定）：连续 3 次失败后进入 5 分钟冷却。

## 7. 实施步骤

| 阶段 | 内容 | 验收 |
|---|---|---|
| M1 ✅ | 固化只读采集模块（`telnet_client.py`，从原型移植）+ 能力探测 | 在 3 种固件上能正确识别支持/不支持的项 |
| M2 ✅ | 设备映射（`device_map.py` + `tools/sync_devices.py`）：全量生成 + 增量刷新 + IP/MAC 兜底 | 与 Web `lan` 列表逐台一致，新设备自动入表 |
| M3 ✅ | **Telnet 主力**：每 5s 走 Telnet；Web 仅 300s 刷一次配置类数据 + 写操作 | 同刻对拍：`ip`/`connection_type`/`band`/`parent` 零差异；Web 请求量降约 98% |
| M4 | 替换静态传感器（系统/WAN/Wi-Fi 配置类） | 59 个实体逐个核对 |
| M5 | 新增实体（§4） | 数值与 `switchtst`/`hostapd` 原始输出一致 |
| M6 | 降级路径 + 文档 + 测试 | 拔掉 telnet / 停 Web 各自可用 |

## 8. 已知风险

1. **固件差异**：`sendcmd` 表名、`switchtst` 端口编号、`hostapd` 的 `num_sta[n]` 编号都随型号变，必须能力探测 + 失败降级，不能硬编码。
2. **温度不可信**：`/proc/tempsensor` 实测 45s 满载只涨 1℃，停载立即回落，判断为板级/强滤波值，只宜作趋势，默认关闭。
3. **父节点（有线回程）**：L2 无法区分，只能靠映射或逐 agent telnet（agent 的 23 端口实测开放，`P1905DeviceInfo` 可发现 agent MAC）。逐 agent 方案作为可选增强。
4. **写完的即时性**：开关仍走 Web，写后需要一次 telnet 回读确认（现有 `-1452` 逻辑保留）。
5. **telnet 单连接**：所有命令串行化；并发请求排队，超时 10s。
6. **MAC 不能当唯一身份**：旁路由/代理会让多台设备共用同一个 MAC，手机私有地址会换 MAC。另外 `HostName` 字段存在历史缓存（可能串成别的设备名），命名一律以 `DevName`/手工映射为准。

## 9. 与现状的差异（一句话）

- 现在：每 5s 7 次 + 每 30s 20 次 HTTP，单管理会话，随时可能与浏览器/App 互踢。
- 改后：每 5s 1 次 telnet 批处理（<1s），Web 只在写操作和"有新设备"时出现；实体数量 59 → 约 75，且每个无线终端多出 SNR/MCS/PHY 速率。

---

## 附录 A：首次对拍实测记录（2026-12-03）

`tools/net_probe.py web` 与 `telnet` 各取一次快照（间隔 4s），按 MAC 对拍：

- Web `lan` 列表 31 台（其中 6 台 `IP=0.0.0.0`、`active=false` 的离线缓存），Telnet `AccessDev` 27 行，**共同 26 台**；
- 仅 Telnet 有 1 台：`<PPPoE 对端 MAC>`，是 WAN 侧产物，需过滤；
- 字段结论：`ip` / `interface` / `connection_type` / `band` / `rssi` / `online_time` 完全一致；`active` 仅类型差异；`hostname` / `device_type` / `up_speed` / `down_speed` 语义不同（显示名 vs DHCP 名、分类 vs VendorClassID、吞吐 vs PHY 速率）。

同刻数值示例（某 2.4G 设备）：Web `rssi=-39`，Telnet `WLANAD.RSSI=-39`；Web `connection_type=WiFi/band=2.4G`，Telnet `interface=wlan0` 推出同值。

## 附录 B：拓扑实测

- Controller：`<controller-mac>`（本机）。
- Agent：`<agent-mac>`（子节点机型，`<agent-ip>`），**access_type=ETH**，带若干设备；`P1905DeviceInfo` 恰好一行，可用它发现 agent。
- `brctl showmacs br0` 端口分布：eth2 上 agent 的客户端与直连客户端混在一起，wlan0/wlan4 各若干；`wlan3/wlan7` 回传口只有本机 BSSID，无客户端。
- `MultiAPTopo` / `MultiAPCacheMac` / `MultiAPStaCfg` 均为 0 行 —— 归属数据只在 multiapd 内存。

## 附录 C：`DevName` vs `HostName`（2026-12-03 实测）

`localnet_lan_info_lua` 每台设备同时带 `DevName`、`HostName`、`ParentDeviceName`、`isGuestAcessDev` 等字段：

| IP | DevName（后台显示名） | HostName（DHCP 主机名） | ParentDeviceName |
|---|---|---|---|
| 192.168.1.100 | **旁路由** | 旧缓存里的错误名字 | 主节点 |
| 192.168.1.101 | 空调A | `brand_model_xxxx` | 子节点 |
| 192.168.1.102 | 设备B | `brand_model_yyyy` | 主节点 |
| 192.168.1.103 | 音箱 | `brand_model_zzzz` | 子节点 |

结论：
1. 后台 UI 用 `DevName`，所以 UI 显示正确；集成旧版用 `HostName or DevName`，导致 HA 里名字与后台不一致。**已在 v1.0.7 修复**。
2. `parent_device` 不需要拓扑接口，`ParentDeviceName` 逐台就有（有线回程的 agent 客户端也能正确归属，这点比 L2 推断可靠）。
3. `is_guest` 直接取 `isGuestAcessDev`。
