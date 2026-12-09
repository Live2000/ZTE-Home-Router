<div align="center">

# ZTE Home Router

**中兴家用路由器 Home Assistant 集成 · 自用版**

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.10%2B-41BDF5.svg)](https://www.home-assistant.io/)
[![Version](https://img.shields.io/badge/version-1.0.41-brightgreen.svg)](https://github.com/Live2000/ZTE-Home-Router/releases)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Live2000&repository=ZTE-Home-Router&category=integration)

[简介](#简介) · [本仓库改了什么](#本仓库改了什么) · [Telnet 增强](#相比上游telnet-增加了什么) · [安装](#安装) · [中文文档](#简体中文) · [English](#english)

</div>

## 简介

把中兴家用路由器接进 Home Assistant。与上游版本最大的不同：**读取通道换成了 Telnet**。

| 数据 | 通道 | 频率 |
| :-- | :-- | :-- |
| 设备列表、连接类型、频段、RSSI、实时速率、在线状态 | **Telnet** | 5 秒 |
| Wi-Fi 配置、WAN 状态、DMZ / DDNS / QoS / 定时任务、版本信息 | **Telnet** | 5–300 秒 |
| Wi-Fi 开关、隐藏 SSID、重启等写操作 | Web | 触发式 |
| 型号、序列号、工作模式、漫游阈值、端口转发数、拓扑 | Web | 默认 3600 秒，可设 0（仅启动 / 手动同步） |
| 设备名 / 类型 / 父节点 / 备注名 | 本地映射文件 | 新设备或手动同步时更新 |

这样稳态下几乎不占用路由器的管理会话，不会再和浏览器、中兴智慧生活 App 互踢；数据也比 Web 接口更细（每个终端的 SNR、MCS、PHY 速率、NIC 错误计数等）。

**Telnet 怎么开**：思路来自 [mkst/zte-config-utility](https://github.com/mkst/zte-config-utility)。大致流程是——在路由器后台备份配置 → 用该工具解密 `config.bin` → 把 `TelnetCfg` 里的 `TS_Enable` / `Lan_Enable` 置 1、设置 `TS_UPwd` → 重新加密并恢复配置 → 重启后用 `root` 登录。本集成**不包含**任何开启 Telnet 的代码，需要你事先自行开通（固件升级可能重置，注意备份原始配置）。

已实测：**巡天 BE5100 Pro+（ZXSLC SR7110）** 与 **晴天 BE5100 Pro+（ZXSLC SR7115）**，固件 V1.0.0.4B8.8000，Mesh 主机 + 从机。

> **本仓库是自用版，源自上游 fork。**
> 基于 [MarcPolaris/ZTE-Home-Router](https://github.com/MarcPolaris/ZTE-Home-Router)（MIT License，版权归原作者），基线 `f1dcbdc`（上游 v1.0.2，2026-11-08）。上游仍在正常更新，本仓库在自己的节奏上独立维护：从 v1.0.9 起把读取通道改为 Telnet 优先——这一点与上游的纯 Web 实现有实质差别，但实体 ID、命名与配置方式保持兼容。
> 安装、提 issue、看版本都以本仓库为准；本仓库不会向上游提交 PR 或 issue。

*This is a self-maintained fork of [MarcPolaris/ZTE-Home-Router](https://github.com/MarcPolaris/ZTE-Home-Router) (MIT). Reads are served by Telnet (see above), writes still use the router web API; entities and configuration stay compatible with upstream.*

## 本仓库改了什么

| 版本 | 改动 |
| :-- | :-- |
| **v1.0.41**（当前） | **新增设备在线 `binary_sensor`**：与 `device_tracker` 并存，状态 `on/off`，避免 HA tile 卡自动渲染小房子 badge。 |
| **v1.0.40** | **新增 CPU 总占用与内存使用率**：CPU 总占用取各核平均；内存使用率来自 Telnet `free`。 |
| **v1.0.39** | **关闭无意义告警**：移除 NAT 3000 会话告警与 Wi-Fi 接口错误增速告警；NAT 仅在接近 20000 表上限时提醒。 |
| **v1.0.38** | **修复慢周期字段被快周期置空**：`portfw` / `roam` / `ntp` 仅在慢周期写入，快周期不再覆盖为 `None`。 |
| **v1.0.37** | **慢周期字段防抖**：Telnet 快周期不再把 `portfw` / `roam` / `ntp` 置空，避免覆盖上一轮数据导致实体短暂 unknown。 |
| **v1.0.36** | **LAN 设备画像增强**：从 `LaninfoDev` 补充频段 / RSSI / SNR / 父设备 / 终端类型 / 上下行流量，作为 `WLANAD` 与 `hostapd` 的兜底；漫游阈值优先取 `DomainUsed=1` 的域。 |
| **v1.0.35** | **更多字段下沉到 Telnet**：`DevInfo` 提供型号 / 厂商 / 序列号 / 固件版本；`NatPtMapping` 提供端口转发数；`MultiAPDomain` + `MultiAPMaster` 提供漫游阈值；`SNTP` / `TimeSynInfo` 提供 NTP 状态。 |
| **v1.0.34** | **LAN 设备在线状态改用 `LaninfoDev` 表**：Web 的 `localnet_lan_info_lua` 实际来源是 `DEV.Hosts.LaninfoDev`，Telnet 侧也有同名表，`Active` 更准确，不再受 `AccessDev.Active` 滞后影响。 |
| **v1.0.33** | **离线判定回退到 AccessDev.Active**：`AccessDev.Active` 重新生效；`ip neigh FAILED` 需连续两轮才判定离线，避免内核探测引起的在线-离线抖动。 |
| **v1.0.31** | **设备映射写入移出事件循环**：避免 Web 慢周期写 `zte_router_hass.devices.json` 时阻塞事件循环。 |
| **v1.0.30** | **告警事件从事件循环发出**：修复从 executor 线程调用 `hass.bus.async_fire` 导致的线程安全报错。 |
| **v1.0.29** | **LAN 设备离线判定更及时**：Telnet 快周期读取 `ip neigh`，对应 IP `FAILED` 时直接置为离线；MU-MIMO 开关重新可用（Web 慢周期补齐）。 |
| **v1.0.28** | **Web 设备元数据自动并入本地映射**：慢周期拿到 `lan_devices` 后自动 `merge_web`，新设备会写入 `zte_router_hass.devices.json`，后续 Telnet 周期就能用名字/类型/父设备，不再显示成 MAC。 |
| **v1.0.27** | **IPv6 LLA 改由 Telnet 直接算**：从 `/proc/net/if_inet6` 取首个非回退链路本地地址，替代 Web 在 IPv6 未配置时的 unknown。 |
| **v1.0.26** | **WAN 连接时长改由 Telnet 直接算**：从 `pppd` 进程 `/proc/<pid>/stat` 推导 PPPoE 会话秒数，绕开固件假 `OnLineTime` 和 Web 会话占用；Web 仍只作为兜底。 |
| **v1.0.25** | **修掉两个实测残留**：`device_tracker` 恢复实体注册表里以 MAC 作为 `unique_id` 的旧终端；WAN 定点补数不再被 `get_wan_status` 的数字解析异常打断，异常也会写入 `web_debug`。 |
| **v1.0.24** | **把 WAN 补数路径做成可观测**：`WAN 连接时长` 属性增加 `missing_web_fields` / `monotonic` / `last_targeted_probe`，直接显示定点补数代码是否进入、为什么没进入。 |
| **v1.0.23** | **兜底恢复旧终端实体并暴露 WAN 诊断**：设备跟踪器从 HA 实体注册表恢复设备映射里已不存在的旧终端，显示「离线」；WAN 连接时长实体增加 `raw_wan_uptime_seconds` / `web_debug` 属性，便于直接定位 Web 补数失败原因。 |
| **v1.0.22** | **定点补 WAN 时长 / 固件日期**：`poll_all` 里单个 reader 失败会让这两个字段长期缺失；现在缺失时限频直接调用 `get_wan_status()` / `get_firmware_date()` 补齐，不再依赖整批 Web 轮询。 |
| **v1.0.21** | **修掉两个实测残留**：Telnet 快周期不再用 `None` 覆盖 Web 补上的 `fwver.ver_date`，固件发布日期可以保持；离线终端补齐不再要求 `seen` 时间戳，设备映射里的旧/手工记录也会生成 `device_tracker`，显示「离线」。 |
| **v1.0.20** | **修复 v1.0.19 遗留的三处问题**：`iwconfig` 的 Bit Rate 正则原来只取数字不取单位，Wi-Fi 理论速率仍 `unknown`；把 `fwver` 加入 Web 配置白名单，并对缺失的 WAN 时长 / 固件日期做 60 秒限频补偿；把设备映射里「曾见过但当前离线」的终端补回 `lan_devices`，这些终端的 `device_tracker` 重启后显示「离线」而不是「不可用」。 |
| **v1.0.19** | **修正 v1.0.18 的字段归类**：实测确认 DNS1/2、IPv6 连接状态、接入设备数、Wi-Fi 理论速率（`iwconfig` 的 `Bit Rate`，与 Web `MaxRate` 一致）Telnet 都能取到，改为快周期直接生成，不再等 Web；WAN MAC 本机 Web/Telnet 都拿不到（Web `MacAddr` 为空、`WANCPPPStatus.LLAddr=::`），继续由 Web 白名单补；Wi-Fi 定时时段在本固件的 `WlanTimeCfg` 里只有 `TimeSetRule=0` / `TimeMode=0`，数值语义未解码，仍由 Web 提供。 |
| **v1.0.18** | **修复一批 `unknown` 与假 WAN 时长**：WAN 状态/连接类型/实时速率改由 Telnet 快周期计算；固件虚高 `OnLineTime`（实测 497 天）不再被当成 WAN 运行时长，避免「去年」，并改由 Web 补有效值；WAN 协商速率、2.4G/5G 信道纳入快周期；当时把若干实际可由 Telnet 取得的字段暂归为 Web-only，v1.0.19 已按实测改正。 |
| **v1.0.17** | **修复轮询合并崩溃**（`'int' object has no attribute 'items'`，端口转发数/家长控制数为整数时触发）；**选项页可直接修改路由器 IP、用户名、密码**（原先只能删掉集成重新添加）。 |
| **v1.0.16** | **修复配置页默认值**：Telnet 模式下「Web 配置刷新间隔」表单原来预填 30（Web 模式的默认值），点保存会覆盖掉 3600 的默认；现在按模式预填，并会把旧版误存的 30 纠正为 3600。 |
| **v1.0.15** | **终端属性增强**：`device_tracker` 新增 `snr` / `mcs` / `phy_tx_rate` / `phy_rx_rate` / `connected_time` 五个 Telnet 独有属性；README 新增「相比上游，Telnet 增加了什么」章节，列全新实体与修正项。 |
| **v1.0.14** | **Web 访问改为按需**：Telnet 模式下「Web 配置刷新间隔」默认改为 **3600 秒**，可设为 **0**（只在启动与手动同步时访问 Web）。新增服务 `zte_router_hass.refresh_web` 与同名按钮，随时手动拉一次 Web 数据。 |
| **v1.0.13** | **WAN 协商速率改由 Telnet 读取**（`InterfaceStatus` 的 `ETH_WAN.UpCurrBitRate`，实测 2500 Mbps）；原先 Web 的 `ports` 接口在本机型返回空，这个实体一直是 `unknown`。 |
| **v1.0.12** | **Wi-Fi 配置与版本信息改由 Telnet 读取**：主网/访客/兼容网的 SSID、开关、隐藏状态，2.4G/5G 信道，软硬件版本与固件日期，全部从设备本地取（`sendcmd 1 DB pf` 导出的表未做掩码）。同时修正 AP↔频段映射（AP4 是 Mesh 2.4G，AP5 才是 5G 主网）。 |
| **v1.0.11** | **配置类数据也下沉 Telnet**：DMZ、DDNS、QoS、LED 定时、自动重启、Wi-Fi 定时、双 WAN、Mesh 开关改由 Telnet 每 300 秒读取（与 Web 逐项对拍过）；新增**阈值告警**（NAT 会话数、2.4G/5G 错误增速、板温），发出事件 `zte_router_hass_alert` 与持久通知；Telnet 专有实体在固件缺能力时显示 `unavailable` 而不是 0。 |
| **v1.0.10** | **Telnet 专有实体 + WAN 数据下沉**：新增 NAT 会话数、每核 CPU、2.4G/5G 接口错误数、板温（默认关闭）、LAN1-3 每口收发流量（默认关闭）；WAN IP / 网关 / 收发字节 / 实时速率 / 运行时间改由 Telnet 每 5 秒刷新，Web 只在 300 秒的配置刷新与写操作时访问。 |
| **v1.0.9** | **Telnet 改为主数据源**：设备列表、连接类型、频段、实时速率、在线状态全部由 Telnet 每 5 秒采集，**Web 只在写操作和「Web 配置刷新间隔」（默认 300 秒）时访问**，用来更新 DMZ / QoS / 家长控制这类 telnet 取不到的配置实体。默认关闭，开启后管理会话几乎不再被抢占。 |
| **v1.0.8** | 引入 Telnet 采集（当时作为 Web 失败时的兜底），新增设备映射与对应配置项。 |
| **v1.0.7** | **设备名与后台对齐**：`localnet_lan_info_lua` 同时返回 `DevName`（后台显示名）与 `HostName`（DHCP 主机名），原实现优先取 `HostName`，导致 HA 里设备名与路由器后台不一致（实测：后台名字被 DHCP 主机名覆盖）。改为 `DevName` 优先，新增 4 项回归测试，现共 14 项。 |
| **v1.0.6** | WAN 接收/发送流量改为 `TOTAL_INCREASING`，修复路由器重启后计数器归零导致的负增量。 |
| **v1.0.5** | `device_tracker` 状态改为「在线 / 离线」（固定设备没有位置语义），不再用基类的 `home` / `not_home`。 |
| **v1.0.4** | **自动避让**：登录成功后有 360 秒宽限期，期间发现管理会话被浏览器 / 手机 App 顶掉就主动让出、保留上一轮数据（实体不再刷 `unavailable`），宽限期结束自动重登接管；Wi-Fi 开关等显式写操作不受宽限期限制。新增 3 项回归测试，现共 10 项。 |
| **v1.0.3** | 本地维护第一版：`ZTERouterClient.close()` 释放 requests Session（卸载集成、配置校验后不再泄漏连接）；新增 `tests/test_zte_client_parse.py`（XML/JSON/HTML 解析、会话状态、close）；manifest 与文档指向本仓库。 |
| v1.0.2 | 上游基线 `f1dcbdc`（MarcPolaris），本仓库起点，代码未改动。 |

改动明细与已知限制记录在维护者的本地笔记中（不随仓库发布）。

## 相比上游，Telnet 增加了什么

上游只用 Web 接口（`?_type=vueData&_tag=...`），拿不到的运行数据这里由 Telnet 补齐。

### 新增实体（12 个，上游没有）

| 实体 | 数据来源 | 默认 |
| :-- | :-- | :-- |
| NAT 会话数 | `/proc/net/nf_conntrack` 行数 | 启用 |
| CPU 核心 1 / 2 占用 | `/proc/cpuusage`（每核） | 启用 |
| 2.4GHz 接口错误数 | `/proc/net/dev` 的 `wlan0` errs | 启用 |
| 5GHz 接口错误数 | `/proc/net/dev` 的 `wlan4` errs | 启用 |
| 板温 | `/proc/tempsensor` | 诊断，**默认关闭** |
| LAN1 / LAN2 / LAN3 接收/发送流量 | `switchtst -gpstatics` 端口计数 | 诊断，**默认关闭** |

### 终端属性增强（`device_tracker`）

每个无线终端多出 4 个上游没有的属性：

| 属性 | 含义 | 示例 |
| :-- | :-- | :-- |
| `snr` | 信噪比 | 60 |
| `mcs` | 当前 MCS 档位 | 7 |
| `phy_tx_rate` / `phy_rx_rate` | 物理层速率（kbps） | 13000 / 19000 |
| `connected_time` | 本次关联时长（秒） | 2411 |

### 修正上游拿不到的实体

| 实体 | 上游表现 | 本版 |
| :-- | :-- | :-- |
| WAN 协商速率 | `unknown`（Web `ports` 接口在本机型返回空） | 2500 Mbps（`InterfaceStatus.ETH_WAN.UpCurrBitRate`） |
| 实时上/下行速率 | 依赖 App 侧接口，会话被占用时更新不了 | 由设备计数器差值计算，5 秒刷新 |
| 设备名 | 取 DHCP 主机名，与后台显示名不一致 | 取后台 `DevName` |
| 板温/错误数类实体 | 不存在 | 取不到数据时显示 `unavailable`，不是 0 |

### 运行方式上的差别

- **不抢管理会话**：读全部走 Telnet（独立服务），不再和浏览器 / 中兴智慧生活 App 争那唯一的 Web 管理会话；
- **Web 按需**：默认 3600 秒刷一次配置类数据，可设 0（仅启动与手动同步）；
- **阈值告警**：NAT 会话数、无线错误增速、板温超限时发出 `zte_router_hass_alert` 事件 + 持久通知（上游没有）。

## 安装

**HACS（推荐）**

1. HACS → ⋮ → **自定义存储库**（Custom repositories）
2. 填入 `https://github.com/Live2000/ZTE-Home-Router`，类别选 **集成**（Integration）
3. 搜索 **ZTE Home Router** 并安装
4. 重启 Home Assistant

**手动安装**：把 `custom_components/zte_router_hass` 复制到 HA 的 `config/custom_components/` 下，重启 HA。

配置项（主机地址 / 用户名 / 密码 / 轮询间隔）、实体清单、自动化示例、协议要点与排障，见下方 [中文文档](#简体中文)。

### 启用 Telnet 读取（推荐）

1. 先在路由器上开通 Telnet（做法见顶部 [简介](#简介)），确认能用 `root` 登录；
2. 集成 → **配置** → 勾选「Telnet 作为主数据源」，填写端口（默认 23）、用户名、密码；
3. 设备映射文件 `devices.json` 用于记录设备名 / 类型 / 父节点 / 固定 IP，放在 HA 配置目录，选项里填文件名。不提供也能跑，只是设备名会退回 DHCP 主机名；
4. 「Web 配置刷新间隔」默认 **3600 秒**，填 **0** 表示只在启动与手动同步时访问 Web（设备页按钮「同步 Web 数据」，或服务 `zte_router_hass.refresh_web`）。

不开启 Telnet 时集成会退回纯 Web 模式（5 秒快速轮询 + 30 秒完整轮询），功能与上游一致。

## 简体中文

> 本节是上游 README 的中文原文，描述的是**上游的纯 Web 实现**（协议来自 Vue 管理界面的 `?_type=...&_tag=...` 接口）。本自用版已把读取通道换成 Telnet，实体清单与使用方式仍然适用，但「工作原理 / 协议要点」两节反映的是上游行为。

让一台中兴家用路由器在 Home Assistant 里成为功能完备的设备：每个连网终端变成跟踪实体，每个射频和 SSID 变成开关，WAN / Wi-Fi 健康状况变成传感器。全程走局域网，不经过云端，不搭 MQTT 桥，也不改路由器固件。

协议逆向自中兴 Vue Web 管理界面的 `?_type=...&_tag=...` 接口。已在 **ZTE 巡天 BE5100 Pro+（ZXSLC SR7110）** 和 **ZTE 晴天 BE5100 Pro+（ZXSLC SR7115）**、固件 **V1.0.0.4B8.8000**（Mesh 主机 + 从机）上实测通过。

### 亮点

- **靠谱的在网状态** —— 每个 LAN / Wi-Fi 终端一个 `device_tracker`，带 IP、主机名、接入方式、频段、RSSI、是否访客、上级 Mesh 节点和上下行流量。
- **完整的 Wi-Fi 控制** —— 双频合一、MLO、分频开关、隐藏 SSID、访客网络，以及 Wi-Fi 5 兼容网络（总开关 + 分频）。
- **两档轮询** —— Wi-Fi / WAN 状态 5 秒一次，设备列表与拓扑 30 秒一次，两档都可调。
- **随时零打扰** —— *暂停跟踪器* 是纯本地开关，打开后完全停止访问路由器，不会和你的浏览器抢管理会话。

### 适用范围与支持机型

> **适用范围**：本集成针对中兴**家用 Wi-Fi 路由器**，理论上支持所有**双频 / Wi-Fi 6 / Wi-Fi 7 消费级路由**，如问天 BE7200 MAX、问天 BE7200 Pro+、问天 BE6800 Pro+、晴天 BE5100 Pro+、巡天 BE5100 Pro+、晴天 BE5100、巡天 BE5100、巡天 BE3600 Pro、巡天 BE3600 Pro 青云版、AX5400 Pro+、巡天 AX3000 Pro+、巡天 AX3000、晴天 AX3000 等，**需自行测试**。
>
> 中兴 **5G CPE** 机型（MC801A / MC888 / MC889 / G5 Ultra）请使用另一个项目 [Kajkac/ZTE-MC-Home-assistant-repo](https://github.com/Kajkac/ZTE-MC-Home-assistant-repo)。

| 状态 | 机型 |
| :-- | :-- |
| ✅ **已实测** | 巡天 BE5100 Pro+（ZXSLC SR7110）、晴天 BE5100 Pro+（ZXSLC SR7115），固件 V1.0.0.4B8.8000，Mesh 主机 + 从机 · 问天 BE6800 Pro+（ZXSLC SR7310），固件 V1.0.0.4B8.8000 |
| 🧪 **理论支持，待验证** | 问天 BE7200 MAX · 问天 BE7200 Pro+ · 晴天 BE5100 · 巡天 BE5100 · 巡天 BE3600 Pro · 巡天 BE3600 Pro 青云版 · AX5400 Pro+ · 巡天 AX3000 Pro+ · 巡天 AX3000 · 晴天 AX3000 |

判断标准很简单：只要路由器管理页面是 Vue 架构、接口形如 `?_type=vueData|hiddenData|vuejsonData&_tag=...`，基本都能用（2022 年之后的 Wi-Fi 6 / Wi-Fi 7 机型大多如此）。部分功能会按机型自动降级——例如 MU-MIMO 开关只在路由器提供 Wi-Fi 7 高级特性接口时才创建。**测过能用欢迎[提 issue](https://github.com/Live2000/ZTE-Home-Router/issues)告诉我型号，我把表补上。**

### 实体清单

#### 开关（13 个）

| 开关 | 对应字段 | 说明 |
| :-- | :-- | :-- |
| Wi-Fi 双频合一 | `DualBandSync` | 2.4 / 5GHz 合并为同一 SSID |
| Wi-Fi 频段聚合 (MLO) | `MLOEnable` | Wi-Fi 7 多链路聚合；与双频合一**互斥** |
| 2.4GHz Wi-Fi / 5GHz Wi-Fi | `AP1` / `AP5` 的 `Enable` | 主网络射频开关 |
| 隐藏 2.4GHz / 5GHz SSID | `ESSIDHideEnable` | |
| 访客 2.4GHz / 5GHz Wi-Fi | 访客 `Enable` | |
| Wi-Fi 5 兼容网络 | `ForceWiFi` | 兼容网络**总开关** |
| Wi-Fi 5 兼容网络 2.4GHz / 5GHz | `AP3` / `AP7` 的 `Enable` | 分频开关，与总开关相互独立 |
| MU-MIMO | Wi-Fi 7 高级特性 | 仅当接口存在时创建 |
| 暂停跟踪器 | *纯本地* | 停止全部轮询，实体保持最后状态 |

> **兼容网络的显示逻辑**：路由器页面上是「1 个总开关 + 2 个频段开关」，三者互相独立。固件有个特性：总开关关掉后，两个频段的 `Enable` 在底层仍是开的（只是不广播 SSID），重新打开总开关即原样恢复。为避免 HA 里出现「总开关关了、频段还显示开」的误导，两个频段开关显示的是**生效状态**（总开关开 **且** 该频段开）：总开关关闭时频段开关显示为关；此时打开任一频段会自动把总开关一起打开；总开关打开时若两个频段都关着，会自动把两个频段一起打开。

#### 传感器（71 个）

| 分组 | 实体 |
| :-- | :-- |
| **系统** | 运行时间 · 工作模式 · Mesh 组网 · 指示灯 · 自动重启 · 连接设备数 · 接入设备总数 |
| **WAN** | 连接状态 · 连接类型 · IP 地址 · 网关 · MAC · DNS 服务器 · 连接时长 · 双 WAN · 接收 / 发送流量 · IPv6 状态 / 地址 / LLA / 网关 · **实时上行 / 下行速率** · **协商速率** |
| **主 Wi-Fi** | 2.4GHz SSID + 状态 + 信道 + 理论速率 · 5GHz SSID + 状态 + 信道 + 理论速率 · Wi-Fi 频段优选 |
| **访客 Wi-Fi** | 访客 2.4GHz SSID + 状态 · 访客 5GHz SSID + 状态 |
| **兼容网络** | Wi-Fi 5 兼容网络 2.4GHz / 5GHz 名称 |
| **定时** | Wi-Fi 定时关闭 · 定时关闭时段（只读） |
| **流量统计** | 总接收流量 · 总发送流量 |
| **Mesh 漫游** | 漫游阈值 2.4GHz / 5GHz（dBm）· 老旧设备漫游 |
| **网络服务** | DMZ 主机 · DDNS 状态 · 智能 QoS · 端口转发规则数 · 家长控制设备数 |
| **诊断** | 设备型号 · 软件版本 · 硬件版本 · 制造商 · 序列号 · 固件发布日期 · NTP 同步 · 路由器本地时间 |

> `Wi-Fi 定时关闭` 该固件只提供读写接口 `vue_internet_advanced_rftimer_data`（hiddenData），当前做成了**只读传感器**；`Wi-Fi 中继`（`wlan_link_data`）与 `Preamble Puncturing` 在下发的固件里没有可用写接口，故未做成开关。

#### 按钮（1 个）

| 按钮 | 动作 |
| :-- | :-- |
| 重启路由器 | 重启路由器 |

#### 设备跟踪（每个终端一个）

`在家` / `离家`，属性含 `mac`、`ip`、`hostname`、`connection_type`（LAN / 2.4GHz / 5GHz）、`interface`、`band`、`rssi`、`is_guest`、`parent_device`（上级 Mesh 节点）、`device_type`、`rx_bytes`、`tx_bytes`，以及来自 App 端客户端表（`vue_client_data`）的：`alias`（在中兴智慧生活 App 里设置的备注名）、`ipv6` / `ipv6_gua`、`iface_type`、`last_connection`、`up_rate` / `down_rate`（实时速率）。

### 安装

**HACS（推荐）**

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Live2000&repository=ZTE-Home-Router&category=integration)

1. HACS → 右上角 ⋮ → **自定义存储库** → 填入 `https://github.com/Live2000/ZTE-Home-Router`，类别选 **集成**。
2. 搜索 **ZTE Home Router** 并安装。
3. 重启 Home Assistant。

**手动安装**

将 `custom_components/zte_router_hass` 复制到 HA 的 `config/custom_components/` 目录并重启。

### 配置

**设置 → 设备与服务 → 添加集成 → ZTE Home Router**

| 配置项 | 默认值 | 说明 |
| :-- | :-- | :-- |
| 主机地址 | `192.168.2.1` | 路由器 IP |
| 用户名 | `admin` | Web 管理用户名 |
| 密码 | `admin` | Web 管理密码 |
| 设备名称 | *型号 + IP* | 留空则自动生成 |

配置完成后可在集成的 **配置** 中调整轮询：

| 选项 | 默认值 | 范围 | 刷新内容 |
| :-- | :-- | :-- | :-- |
| 状态刷新间隔 | 5 秒 | 3–600 秒 | Wi-Fi、WAN、MU-MIMO——在路由器 Web 界面或手机 App 上改的开关，几秒内同步到 HA |
| 完整刷新间隔 | 30 秒 | — | 设备列表、Mesh 拓扑、指示灯 / 自动重启 |

所有实体都挂在配置流程中注册的同一个设备下（唯一 ID = 路由器序列号），集成自带品牌图标，设备卡片显示 ZTE 标志。

### 自动化示例

夜里关访客 Wi-Fi，早上再开：

```yaml
automation:
  - alias: "路由器：夜间关闭访客 Wi-Fi"
    triggers:
      - trigger: time
        at: "23:30:00"
    actions:
      - action: switch.turn_off
        target:
          entity_id: switch.guest_wifi_2g
```

连网设备数异常时提醒（有新设备涌入）：

```yaml
automation:
  - alias: "路由器：连接设备数过多"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.connected_devices
        above: 20
    actions:
      - action: notify.persistent_notification
        data:
          message: >-
            当前有 {{ states('sensor.connected_devices') }}
            台设备连接路由器。
```

打开路由器 Web 界面之前先让出管理会话：

```yaml
script:
  router_maintenance:
    alias: "路由器：暂停轮询 10 分钟"
    sequence:
      - action: switch.turn_on
        target:
          entity_id: switch.pause_tracker
      - delay: "00:10:00"
      - action: switch.turn_off
        target:
          entity_id: switch.pause_tracker
```

> 实体 ID 取决于你的设备名称，请到 **开发者工具 → 状态** 里核对真实值。

### 工作原理与注意事项

| 主题 | 说明 |
| :-- | :-- |
| **管理员会话抢占** | 中兴路由器允许的并发管理会话很少。会话占满时，集成会自动**踢掉最旧的会话**完成登录——这可能导致已登录路由器的浏览器标签页被登出。介意就用*暂停跟踪器*。 |
| **开关会提交完整表单** | 切换任意主 Wi-Fi 开关都会重新提交整个 Wi-Fi 配置（SSID、加密、功率等）。请勿同时在 Web 界面和 HA 里改 Wi-Fi 设置。 |
| **`-1452`「页面过期」是正常的** | 对射频重启类变更，该固件**先写入新配置、再返回 `-1452`**（射频重启让页面会话失效）。集成因此会回读真实状态，只要生效就判定为成功。 |
| **双频合一的权威数据源** | 双频合一与 MLO 读的是 `dualband_lua`——Web 界面同款接口。`wifi_advancedssid_data` 里同名字段是过期副本，直接忽略。 |
| **MLO 与双频合一互斥** | 固件行为：打开 MLO 会自动关闭双频合一（Web 界面同样如此）。 |
| **兼容网络** | 总开关 `ForceWiFi` 与分频 `Enable`（AP3 / AP7）相互独立，分频开关显示生效状态，详见上方开关表。 |
| **重启** | `POST ?_type=vueData&_tag=vue_derestart_data`，`IF_ACTION=Restart`——与 Web 界面完全同一调用。路由器会立刻重启，HTTP 响应经常被截断或根本收不到，因此集成以「路由器从网络上消失」作为成功判据，只有确认掉线才返回成功。 |
| **隐私** | 所有通信仅发生在局域网内；凭据只由 Home Assistant 存储，不会发送到任何其他地方。 |

### 常见问题

| 现象 | 原因 | 处理 |
| :-- | :-- | :-- |
| 实体偶尔显示*不可用* | 某一轮轮询失败（会话被 Web 界面或手机 App 占用） | 把状态刷新间隔调到 10–30 秒，或用网页端时打开*暂停跟踪器* |
| 开关操作报 `-1452` | 会话 / 页面过期，或射频重启让写操作后失效 | 重试一次即可（集成会回读校验）；持续失败就先暂停轮询再操作 |
| 浏览器里的管理页面总被登出 | 管理员会话抢占 | 打开路由器界面前先打开*暂停跟踪器* |
| Wi-Fi 设置会被改回去 | HA 和 Web 界面两个写入方 | 同一时间只在一个地方改 Wi-Fi |
| 没有 MU-MIMO 开关 | 路由器未提供 Wi-Fi 7 高级特性接口 | 属正常情况，并非所有机型都有 |

<details>
<summary><b>协议要点（供开发者参考）</b></summary>

客户端 `zte_client.py` 实现了逆向出的完整协议：

1. `GET /?_type=loginsceneData&_tag=login_token_json` → 获取 `logintoken` + `_sessionToken`。
2. `POST /?_type=loginData&_tag=login_entry`，`Password = sha256(密码 + logintoken)`。
3. 若返回 `loginErrType == e_exceed_max_user_preempt`：执行 `preempt_cancel` + `login_preempt` 抢占登录。
4. 每个响应的 `X_XSRF_TOKEN` 头会轮换 CSRF token；所有写操作 POST 必须在 body 中携带最新 token 作为 `_sessionTOKEN`，否则返回 `-1452`。
5. 数据接口：`?_type=vueData|hiddenData|vuejsonData&_tag=<tag>`，返回 XML（`ParaName` / `ParaValue` 对）或 JSON。
6. Wi-Fi 密码读写：`IF_ACTION=GetPassword` 取回密文（AES-256-CBC 解密，key=`sha256(token)`，iv=`sha256(reverse(token))[:16]`）；写入时用随机密钥 AES 加密 + RSA 加密密钥（`encode` 字段）。
7. 配置写入走 UI 提交通道 `wiazrdAuthor_data`（前端拼写如此）：AP1 字段**不带数字后缀**，AP5 用 `5` 后缀，密码字段用哨兵值 `false` 表示"不变"。

</details>

### 调试日志

```yaml
logger:
  logs:
    custom_components.zte_router_hass: debug
```

### 致谢与免责

- 灵感来自 [juacas/zte_tracker](https://github.com/juacas/zte_tracker)（中兴路由器设备跟踪）。本项目最初只是想在其基础上补上 Wi-Fi 控制与 WAN 监控。
- 5G CPE 用户请看 [Kajkac/ZTE-MC-Home-assistant-repo](https://github.com/Kajkac/ZTE-MC-Home-assistant-repo)。
- 本项目为非官方项目，与中兴通讯无关。协议未公开，可能随固件升级失效，使用风险自负。

---

## English

> This section is the upstream README kept as-is. Entity tables, protocol notes and troubleshooting are unchanged out of respect for the original author; only install URLs, badges and issue links point at this fork.

Turn a ZTE consumer router into a first-class Home Assistant device: every connected client becomes a tracker, every radio and SSID becomes a switch, and WAN/Wi-Fi health is exposed as sensors — all over the local network, no cloud, no MQTT bridge, no router firmware modification.

The protocol was reverse-engineered from the ZTE Vue web console (`?_type=...&_tag=...` endpoints). Verified on **ZTE 巡天 BE5100 Pro+ (ZXSLC SR7110)** and **ZTE 晴天 BE5100 Pro+ (ZXSLC SR7115)**, firmware **V1.0.0.4B8.8000**, in a Mesh setup with a master and a slave node.

### Highlights

- **Presence that actually works** — one `device_tracker` per LAN/Wi-Fi client, with IP, hostname, link type, band, RSSI, guest flag, parent mesh node and per-device traffic.
- **Full Wi-Fi control** — dual-band sync, MLO, per-band on/off, SSID hiding, guest networks, and the Wi-Fi 5 compatibility network (master + per-band).
- **Two-speed polling** — Wi-Fi/WAN state every 5 s, device list and topology every 30 s; both configurable.
- **Zero router traffic on demand** — a local-only *Pause tracker* switch stops polling completely so the integration never fights your browser session.

### Supported models

> **Scope**: this integration targets ZTE **home Wi-Fi routers** — dual-band, Wi-Fi 6 / Wi-Fi 7 consumer routers. ZTE **5G CPE** models (MC801A / MC888 / MC889 / G5 Ultra) are covered by a different project, [Kajkac/ZTE-MC-Home-assistant-repo](https://github.com/Kajkac/ZTE-MC-Home-assistant-repo).

| Status | Models |
| :-- | :-- |
| ✅ **Verified** | 巡天 BE5100 Pro+ (ZXSLC SR7110) · 晴天 BE5100 Pro+ (ZXSLC SR7115) · 问天 BE6800 Pro+ (ZXSLC SR7310), firmware V1.0.0.4B8.8000 |
| 🧪 **Expected to work** (community testing needed) | 问天 BE7200 MAX · 问天 BE7200 Pro+ · 晴天 BE5100 · 巡天 BE5100 · 巡天 BE3600 Pro · 巡天 BE3600 Pro 青云版 · AX5400 Pro+ · 巡天 AX3000 Pro+ · 巡天 AX3000 · 晴天 AX3000 |

Any ZTE router whose web console speaks the same `?_type=vueData|hiddenData|vuejsonData&_tag=...` API (Vue-based admin page) should work — that covers most Wi-Fi 6/7 models from 2022 onwards. Some features degrade gracefully: the MU-MIMO switch only appears when the router exposes the Wi-Fi 7 special-features endpoint. If your model works, please [open an issue](https://github.com/Live2000/ZTE-Home-Router/issues) and report it — the table grows from user reports.

### Entities

#### Switches (13)

| Switch | Underlying field | Notes |
| :-- | :-- | :-- |
| Wi-Fi dual band sync | `DualBandSync` | Merges 2.4 / 5 GHz into one SSID |
| Wi-Fi MLO aggregation | `MLOEnable` | Wi-Fi 7 multi-link operation; **mutually exclusive** with dual-band sync |
| 2.4GHz Wi-Fi / 5GHz Wi-Fi | `AP1` / `AP5` `Enable` | Main radios on/off |
| Hide 2.4GHz / 5GHz SSID | `ESSIDHideEnable` | |
| Guest 2.4GHz / 5GHz Wi-Fi | guest `Enable` | |
| Wi-Fi 5 compatibility network | `ForceWiFi` | Master switch of the compatibility network |
| Wi-Fi 5 compatibility network 2.4GHz / 5GHz | `AP3` / `AP7` `Enable` | Per-band switches, independent of the master switch |
| MU-MIMO | Wi-Fi 7 special features | Created only when the endpoint exists |
| Pause tracker | *local only* | Stops all polling; entities freeze at their last state |

> **How the compatibility network behaves.** On the router page there is one master switch and two band switches, all independent. A firmware quirk: after the master switch is turned off, both band switches stay "on" internally (the SSIDs are simply not broadcast), and turning the master back on restores them. To avoid a misleading "master off, bands still on" state, the two band switches in Home Assistant show the **effective** state (`master on AND band on`): with the master off they read *off*, and turning either band on automatically turns the master on. Turning the master on while both bands are off turns both bands on.

#### Sensors (71)

| Group | Entities |
| :-- | :-- |
| **System** | Uptime · Working mode · Mesh status · LED indicator · Auto restart · Connected devices · Access devices total |
| **WAN** | Connection status · Connection type · IP address · Gateway · MAC · DNS servers · Uptime · Dual WAN · Received / Sent traffic · IPv6 status / address / LLA / gateway · **Live up / down rate** · **Negotiated speed** |
| **Wi-Fi main** | 2.4GHz SSID + status + channel + max rate · 5GHz SSID + status + channel + max rate · Band preference |
| **Guest Wi-Fi** | Guest 2.4GHz SSID + status · Guest 5GHz SSID + status |
| **Compatibility network** | Wi-Fi 5 compat 2.4GHz / 5GHz SSID |
| **Schedule** | Wi-Fi schedule · Wi-Fi schedule window (read-only) |
| **Traffic totals** | Total received · Total sent |
| **Mesh roaming** | Roaming threshold 2.4GHz / 5GHz (dBm) · Legacy device roaming |
| **Network services** | DMZ host · DDNS status · Smart QoS · Port forwarding rules · Parental control devices |
| **Diagnostic** | Model · Firmware version · Hardware version · Manufacturer · Serial number · Firmware release date · NTP sync · Router local time |

#### Button (1)

| Button | Action |
| :-- | :-- |
| Reboot | Reboots the router |

#### Device tracker (one per client)

`home` / `not_home`, with attributes: `mac`, `ip`, `hostname`, `connection_type` (LAN / 2.4GHz / 5GHz), `interface`, `band`, `rssi`, `is_guest`, `parent_device` (upstream mesh node), `device_type`, `rx_bytes`, `tx_bytes`, plus from the app-side client table: `alias` (name set in the ZTE app), `ipv6` / `ipv6_gua`, `iface_type`, `last_connection`, `up_rate` / `down_rate` (live).

### Installation

**HACS (recommended)**

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Live2000&repository=ZTE-Home-Router&category=integration)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/Live2000/ZTE-Home-Router`, category **Integration**.
2. Search for **ZTE Home Router** and install it.
3. Restart Home Assistant.

**Manual**

Copy `custom_components/zte_router_hass` into your HA `config/custom_components/` directory and restart.

### Configuration

**Settings → Devices & Services → Add Integration → ZTE Home Router**

| Option | Default | Description |
| :-- | :-- | :-- |
| Host | `192.168.2.1` | Router IP address |
| Username | `admin` | Web console username |
| Password | `admin` | Web console password |
| Name | *model + IP* | Device name, leave empty to auto-generate |

After setup, open **Configure** on the integration to tune polling:

| Option | Default | Range | What it refreshes |
| :-- | :-- | :-- | :-- |
| Status interval | 5 s | 3–600 s | Wi-Fi, WAN, MU-MIMO, client detail (rates/IPv6) — state changed in the router UI or the ZTE app shows up here within seconds |
| Full interval | 30 s | — | Device list, mesh topology, LED / auto-restart, mesh roaming thresholds, DMZ / DDNS / QoS / NTP status |

All entities hang off one device registered during the config flow (unique id = router serial number). The integration ships its own brand icon, so the device is rendered with the ZTE logo.

### Automation examples

Turn guest Wi-Fi off at night and back on in the morning:

```yaml
automation:
  - alias: "Router: guest Wi-Fi off at night"
    triggers:
      - trigger: time
        at: "23:30:00"
    actions:
      - action: switch.turn_off
        target:
          entity_id: switch.guest_wifi_2g
```

Notify when the number of connected clients jumps (new device joined):

```yaml
automation:
  - alias: "Router: many new clients"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.connected_devices
        above: 20
    actions:
      - action: notify.persistent_notification
        data:
          message: >-
            {{ states('sensor.connected_devices') }}
            clients are connected to the router.
```

Script to free the admin session before you open the router web UI:

```yaml
script:
  router_maintenance:
    alias: "Router: pause polling for 10 minutes"
    sequence:
      - action: switch.turn_on
        target:
          entity_id: switch.pause_tracker
      - delay: "00:10:00"
      - action: switch.turn_off
        target:
          entity_id: switch.pause_tracker
```

> Entity IDs depend on your device name — check **Developer Tools → States** for the exact values.

### How it works

| Topic | Behaviour |
| :-- | :-- |
| **Admin session preemption** | ZTE routers allow very few concurrent admin sessions. When all are taken, the integration *kicks the oldest* session to log in — this can sign out a browser tab that is logged into the router. Use *Pause tracker* if that is a problem. |
| **Switches submit the whole form** | Toggling any main Wi-Fi switch re-submits the complete Wi-Fi configuration (SSIDs, security, power). Do not edit Wi-Fi settings in the web console and in HA at the same time. |
| **`-1452` "page expired" is expected** | For radio-restarting changes this firmware writes the new configuration *first* and only then answers `-1452`, because restarting the radio invalidates the page session. The integration re-reads the real state and treats the change as successful when it took effect. |
| **Dual-band state source** | Dual-band sync and MLO are read from `dualband_lua` — the same endpoint the web console uses. `wifi_advancedssid_data` keeps a stale copy of those two flags, so it is ignored. |
| **MLO vs dual-band sync** | Mutually exclusive in firmware: enabling MLO turns dual-band sync off automatically (the web UI does the same). |
| **Compatibility network** | Master switch `ForceWiFi` and per-band `Enable` (AP3 / AP7) are independent; band switches report the effective state. See the switch table above. |
| **Reboot** | `POST ?_type=vueData&_tag=vue_derestart_data` with `IF_ACTION=Restart` — exactly what the web console sends. The router restarts immediately, so the HTTP reply is often cut off or never arrives; the integration therefore confirms the reboot by watching the router *leave the network* and only reports success once it is gone. |
| **Privacy** | All traffic stays on your LAN. Credentials are stored by Home Assistant only and are never sent anywhere else. |

### Troubleshooting

| Symptom | Cause | Fix |
| :-- | :-- | :-- |
| Entities intermittently show *unavailable* | A poll round failed (session taken by the router UI or the app) | Raise the status interval to 10–30 s, or turn on *Pause tracker* while you use the web console |
| A switch action fails with `-1452` | Session/page expired, or the radio restart invalidated it after a write | Retry once — the integration verifies by re-reading state. If it persists, pause polling and retry |
| A browser tab keeps getting logged out of the router | Admin session preemption | Turn on *Pause tracker* before opening the router UI |
| Wi-Fi settings revert unexpectedly | Two writers: HA and the web console | Edit Wi-Fi only from one place at a time |
| MU-MIMO switch missing | Router does not expose the Wi-Fi 7 special-features endpoint | Expected; not every model has it |

<details>
<summary><b>Protocol notes (for developers)</b></summary>

`zte_client.py` implements the reversed protocol:

1. `GET /?_type=loginsceneData&_tag=login_token_json` → `logintoken` + `_sessionToken`.
2. `POST /?_type=loginData&_tag=login_entry` with `Password = sha256(password + logintoken)`.
3. If `loginErrType == e_exceed_max_user_preempt`: `preempt_cancel` then `login_preempt`.
4. Every response may rotate the CSRF token in the `X_XSRF_TOKEN` header; every mutating POST must carry the latest token as `_sessionTOKEN` in the body, otherwise the router answers `-1452`.
5. Data endpoints: `?_type=vueData|hiddenData|vuejsonData&_tag=<tag>`, returning XML (`ParaName` / `ParaValue` pairs) or JSON.
6. Wi-Fi passwords: `IF_ACTION=GetPassword`, decrypted with AES-256-CBC (key `sha256(token)`, iv `sha256(reverse(token))[:16]`); write-back encrypts with AES + RSA (`encode` field).
7. Config writes go through the UI channel `wiazrdAuthor_data` — AP1 fields have **no** numeric suffix, AP5 uses the `5` suffix, and the password field uses the sentinel `false` to mean "unchanged".

</details>

### Debug logging

```yaml
logger:
  logs:
    custom_components.zte_router_hass: debug
```

### Credits & disclaimer

- Inspired by [juacas/zte_tracker](https://github.com/juacas/zte_tracker) (device tracking for ZTE routers). This project started when I wanted Wi-Fi control and WAN monitoring on top of tracking.
- 5G CPE owners: see [Kajkac/ZTE-MC-Home-assistant-repo](https://github.com/Kajkac/ZTE-MC-Home-assistant-repo).
- Unofficial and not affiliated with ZTE. The protocol is undocumented and may change with firmware updates — use at your own risk.

---

## License / 许可

[MIT](LICENSE)
