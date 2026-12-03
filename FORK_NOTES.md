# Fork 维护记录（Live2000）

- **上游**：MarcPolaris/ZTE-Home-Router（MIT License，版权归原作者）
- **基线**：`f1dcbdc` / v1.0.2（2026-11-08）
- **fork 原因**：同一台 ZTE 巡天 BE5100 Pro+ 的原生 HA 集成；协议与原仓库的
  `zte_collector`（另一套无头 webhook 方案）互补。上游较新，本 fork 自行维护并补测。

## v1.0.3（本地维护第一版）

| 项 | 内容 |
|---|---|
| Session 资源释放 | `ZTERouterClient.close()`；config-entry 卸载与 config-flow 校验后均关闭 requests Session |
| 工程化 | 新增 `tests/test_zte_client_parse.py`（纯函数测试：XML/JSON/HTML 解析、会话状态、close） |
| 元数据 | manifest/文档/issue 指向本 fork；版本号 1.0.3 |

## 已知但未修改（有意为之）

1. **部分端点失败时保留旧数据**：`poll_all` 省略失败 key，coordinator merge 旧值；
   这是上游有意设计（避免实体闪断）。整体不可达时 `requests` 异常仍会冒泡，
   HA 会把实体标记 unavailable。若后续出现「假在线」实际问题再处理。
2. **单管理会话互踢**：轮询遇到登录页会自动重登，可能踢掉浏览器；上游用手动
   「暂停跟踪器」开关缓解。我们原方案的 360s 宽限期策略可参考，暂不改动以保持与
   上游行为一致。
3. **访客 Wi-Fi 双频同密码**：上游把 2.4G/5G 访客网密码一起改，按本机固件语义
   属于正确行为（双频合一），不修改。

## v1.0.4（本地维护第二版，2026-11-26）

**自动避让（对应上游问题 3：单管理会话互踢）**

- 登录成功后 `RECLAIM_GRACE = 360s`（`const.py`）：
  - 宽限期内数据接口发现会话被顶（返回登录页）→ 抛 `ZTESessionYielded`，
    **不抢登**；coordinator 捕获后保留上次数据，实体不 unavailable
  - 宽限期结束 → 下次轮询自动重登接管，并重新开始一个新的 360s 宽限期
  - 日志：进入避让/结束避让各只打一条 info（不每 5 秒刷屏）
  - 显式写操作（Wi‑Fi 开关等）刷新 token 时绕过避让（`allow_yield=False`），
    保证用户主动下发指令仍能执行
- 新增 3 项回归测试：期内不抢登、期满重登、写操作绕过；现共 10 项全绿

这样即便用户打开路由器后台/手机 App，集成也会让出最多 6 分钟，
退出后自动恢复，而不是每 5 秒互踢一次。

## v1.0.5（本地维护第三版，2026-11-30）

**device_tracker 状态改为「在线 / 离线」**

- `ZTEDeviceTracker` 覆盖 `state` 属性（`BaseScannerEntity.state` 不是 `@final`），
  返回 `"在线"` / `"离线"`，不再使用基类的 `home` / `not_home`
- `is_connected`、`state_attributes`、`source_type`、unique_id 全部不动，
  连接判定和设备归属逻辑保持原样
- 原因：固定设备（路由器/光猫/电脑/家电）没有“位置”语义，显示“在家/离家”不准确；
  真正的位置判断由用户自动化负责，卡片只反映连接状态
- 已确认无自动化依赖这些 tracker 的 `home` 状态（仅 area 归属引用），
  但 HA 内置的 `device_tracker.is_on()` helper 按 `STATE_HOME` 判断，改后不再适用
- 历史记录中的状态文字从「在家/不在家」变为「在线/离线」

## v1.0.6（本地维护第四版，2026-11-30）

**WAN 流量传感器 state_class 修正**

- `wan_rx_bytes` / `wan_tx_bytes` 的 `state_class` 从 `TOTAL` 改为 `TOTAL_INCREASING`
- 原因：路由器重启后累计流量归零，`TOTAL` 语义下 HA 认为合法变化，`statistics-graph`
  的 `change` 统计会记成巨大的负数（日流量柱状图出现 -2GB 之类的假数据）
- `TOTAL_INCREASING` 让 HA 识别归零是重置而非真实下降，`change` 统计自动忽略
- 已有的历史负数柱子不会回改，随 7 天窗口滚出

## v1.0.7（本地维护第五版，2026-12-03）

**设备显示名与路由器后台对齐**

- 现象：路由器后台"在线设备"显示的名字，与 HA 里显示的不一致。
- 根因：`localnet_lan_info_lua` 每台设备同时返回 `DevName`（后台显示名）和
  `HostName`（设备自报的 DHCP 主机名，可能被历史缓存污染）；上游实现是
  `HostName or DevName`，优先级反了。
- 修复：新增 `_device_display_name()`，按 `DevName → HostName → DisplayedType`
  取第一个非空值；`get_lan_devices()` 改用该函数。
- 回归测试：+4 项（优先 DevName、回退 HostName、回退 DisplayedType、全部为空）。
- 顺带确认：`localnet_lan_info_lua` 还逐台提供 `ParentDeviceName` /
  `ParentDeviceMac` / `isGuestAcessDev`，父节点归属无需拓扑接口（见
  `docs/TELNET-READ-PLAN.md` 附录 C）。

## v1.0.8（本地维护第六版，2026-12-03）

**可选 Telnet 只读兜底（默认关闭）**

- 新增 `telnet_client.py`：单连接串行执行只读命令，一次往返跑多条（设备端
  `echo "M<idx>_$$"` 标记切分，避免被命令回显误命中）；解析 DB 表、hostapd、
  `/proc` 等；`collect(full=False/True)` 输出统一快照。
- 新增 `telnet_payload.py`：把快照转成与 `get_lan_devices()` /
  `get_client_details()` 同形的数据，device_tracker 与传感器无需改动。
- 新增 `device_map.py`：设备元数据映射（名称/类型/父节点/访客/固定 IP），
  匹配顺序「固定 IP → MAC → IP → 主机名」；`observe()` 只报冲突不改写。
- `coordinator`：Web 抛出 `ZTESessionYielded` / 认证 / 连接错误时，用 Telnet
  快照兜底 `lan_devices` 与 `clients`；未开启 Telnet 时行为完全不变。
- 选项新增：`telnet_enabled`、`telnet_port`、`telnet_username`、`telnet_password`、
  `devices_file`。密码留空表示沿用已保存值。
- `tools/sync_devices.py`：Web 元数据 + Telnet 校验，一次生成 `devices.json`
  （含 25 台固定 IP 判定）。文件已在 `.gitignore` 中，不进公开仓库。
- 测试：+12 项（telnet_client / device_map / telnet_payload），共 55 项全绿。

**已知限制**：挂在线回程（ETH）agent 后面的客户端，Telnet 侧只会看到 `eth*`，
Wi-Fi/RSSI 取不到；连接类型与频段用映射里缓存的值兜底，RSSI 保持 0。

## v1.0.9（本地维护第七版，2026-12-03）

**Telnet 改为主数据源（默认仍关闭）**

- 协调器新增 `_telnet_primary_update()`：每轮（默认 5s）只走 Telnet，产出
  `lan_devices` / `clients`；Web 仅在慢周期（默认 **300s**，可配）访问一次，
  且只合并配置类 key（DMZ/QoS/家长控制/NTP/拓扑等 telnet 取不到的数据）。
- Web 频率对比：原 5s×7 + 30s×20 次 HTTP → 现在 300s×20 次，约降 98%。
- Telnet 失败时自动退回 Web 轮询（`_web_update`），实体不 unavailable。
- 选项 `full_interval` 在 Telnet 模式下语义变为「Web 配置刷新间隔」，默认 300s；
  未开启 Telnet 时仍为 30s。
- 补齐选项翻译（中/英），避免 UI 显示原始 key。
- 测试仍 55 项全绿（协调器逻辑依赖 HA，未加单测）。

## 维护规则

- **永不向上游提交 Pull Request**（用户 2026-11-26 明确指示）。上游提交只作为参考，
  需要时由我们自行 cherry-pick 到本 fork，不回灌、不提 PR、不开上游 issue。
- HA 大版本升级时检查 config entry / entity / coordinator / translations API 的 breaking changes
- 上游若有新提交，评估后 cherry-pick；本地改动保持最小以便合并
- 运行测试：`python -m unittest discover -s tests -v`（仅需要 requests + cryptography，无需 HA / pytest）
