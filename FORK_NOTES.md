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

## 后续维护要点

- HA 大版本升级时检查 config entry / entity / coordinator / translations API 的 breaking changes
- 上游若有新提交，评估后 cherry-pick；本地改动保持最小以便合并
- 运行测试：`python -m unittest discover -s tests -v`（仅需要 requests + cryptography，无需 HA / pytest）
