#!/usr/bin/env python3
"""Fork 回归测试：zte_client 的纯函数（无需 HA / 路由器）。

运行：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
import types
import unittest
from unittest.mock import MagicMock, patch

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_DIR = os.path.abspath(
    os.path.join(_HERE, "..", "custom_components", "zte_router_hass")
)
_CLIENT = os.path.join(_PKG_DIR, "zte_client.py")
# 以包名加载，保证 zte_client 的 `from .const import ...` 可解析
_pkg = types.ModuleType("zte_router_hass")
_pkg.__path__ = [_PKG_DIR]
sys.modules.setdefault("zte_router_hass", _pkg)
_spec = importlib.util.spec_from_file_location(
    "zte_router_hass.zte_client", _CLIENT
)
zte_client = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = zte_client
_spec.loader.exec_module(zte_client)

SAMPLE_XML = """<?xml version="1.0" encoding="utf-8"?>
<ajax_response_xml_root>
  <IF_ERRORSTR>SUCC</IF_ERRORSTR>
  <IF_ERRORID>0</IF_ERRORID>
  <OBJ_LAN_INFO_ID>
    <Instance>
      <ParaName>MACAddress</ParaName><ParaValue>aa:bb:cc:dd:ee:01</ParaValue>
      <ParaName>HostName</ParaName><ParaValue>phone</ParaValue>
    </Instance>
    <Instance>
      <ParaName>MACAddress</ParaName><ParaValue>aa:bb:cc:dd:ee:02</ParaValue>
      <ParaName>HostName</ParaName><ParaValue>pc</ParaValue>
    </Instance>
  </OBJ_LAN_INFO_ID>
</ajax_response_xml_root>"""


class TestParseXml(unittest.TestCase):
    def test_single_and_multi_instances(self) -> None:
        parsed = zte_client.ZTERouterClient._parse_xml(SAMPLE_XML)
        self.assertEqual(parsed["IF_ERRORSTR"], "SUCC")
        instances = parsed["instances"]
        self.assertEqual(len(instances), 2)
        self.assertEqual(instances[0]["MACAddress"], "aa:bb:cc:dd:ee:01")
        self.assertEqual(instances[1]["HostName"], "pc")

    def test_malformed_xml_falls_back_to_raw(self) -> None:
        parsed = zte_client.ZTERouterClient._parse_xml(
            "<ajax_response_xml_root><broken"
        )
        self.assertIn("raw", parsed)
        self.assertIn("<broken", parsed["raw"])


class TestDecodeBody(unittest.TestCase):
    def setUp(self) -> None:
        self.client = zte_client.ZTERouterClient(
            host="192.168.2.1", username="admin", password="pw"
        )

    def tearDown(self) -> None:
        self.client.close()

    def test_json(self) -> None:
        self.assertEqual(
            self.client._decode_body('{"login_need_refresh": true}'),
            {"login_need_refresh": True},
        )

    def test_xml(self) -> None:
        parsed = self.client._decode_body(SAMPLE_XML)
        self.assertEqual(len(parsed["instances"]), 2)

    def test_raw_fallback(self) -> None:
        self.assertEqual(self.client._decode_body("garbage"), {"raw": "garbage"})

    def test_is_html(self) -> None:
        self.assertTrue(self.client._is_html("<!DOCTYPE html><html>login</html>"))
        self.assertTrue(self.client._is_html("  <html><body>x</body></html>"))
        self.assertFalse(self.client._is_html(SAMPLE_XML))
        self.assertFalse(self.client._is_html('{"ok": true}'))

    def test_close_releases_session(self) -> None:
        with patch.object(self.client._session, "close") as mock_close:
            self.client.close()
            mock_close.assert_called_once()


class TestReclaimGrace(unittest.TestCase):
    """回归测试：检测到别的客户端登录后自动避让，不和浏览器互踢。"""

    def setUp(self) -> None:
        self.client = zte_client.ZTERouterClient(
            host="192.168.2.1", username="admin", password="pw"
        )

    def tearDown(self) -> None:
        self.client.close()

    @staticmethod
    def _html_response() -> MagicMock:
        resp = MagicMock()
        resp.text = "<!DOCTYPE html><html>login page</html>"
        return resp

    @staticmethod
    def _ok_response() -> MagicMock:
        resp = MagicMock()
        resp.text = SAMPLE_XML
        return resp

    def test_yields_within_grace_without_relogin(self) -> None:
        self.client._last_login_at = time.monotonic()
        with patch.object(self.client._session, "get",
                          return_value=self._html_response()) as mock_get, \
             patch.object(self.client, "login",
                          side_effect=AssertionError("must NOT re-login")):
            with self.assertRaises(zte_client.ZTESessionYielded):
                self.client._get("vue_client_data")
        self.assertTrue(self.client._yield_active)
        self.assertEqual(mock_get.call_count, 1)  # 只试探一次，不重登重试

    def test_reclaims_after_grace(self) -> None:
        self.client._last_login_at = (
            time.monotonic() - zte_client.RECLAIM_GRACE - 1
        )
        self.client._yield_active = True
        with patch.object(
            self.client._session, "get",
            side_effect=[self._html_response(), self._ok_response()],
        ) as mock_get, patch.object(self.client, "login") as mock_login:
            parsed = self.client._get("vue_client_data")
        mock_login.assert_called_once()
        self.assertEqual(mock_get.call_count, 2)  # 登录页 → 重登 → 重试
        self.assertFalse(self.client._yield_active)
        self.assertEqual(len(parsed["instances"]), 2)

    def test_write_token_refresh_bypasses_grace(self) -> None:
        # 显式控制指令需要真实会话：即使处于宽限期，写前刷新 token 仍重登
        self.client._last_login_at = time.monotonic()
        with patch.object(
            self.client._session, "get",
            side_effect=[self._html_response(), self._ok_response()],
        ) as mock_get, patch.object(self.client, "login") as mock_login:
            self.client._refresh_token()
        mock_login.assert_called_once()
        self.assertEqual(mock_get.call_count, 2)


class TestDeviceDisplayName(unittest.TestCase):
    """设备显示名必须与路由器后台一致：DevName 优先，HostName 兜底。

    实测案例：旁路由 那台 DevName="旁路由"、HostName="设备D"（历史缓存），
    后台显示 旁路由，集成不能取 HostName。
    """

    def test_prefers_dev_name_over_host_name(self) -> None:
        self.assertEqual(
            zte_client._device_display_name(
                {"DevName": "旁路由", "HostName": "设备D"}
            ),
            "旁路由",
        )

    def test_falls_back_to_host_name(self) -> None:
        self.assertEqual(
            zte_client._device_display_name({"DevName": "", "HostName": "brand_model_xxxx"}),
            "brand_model_xxxx",
        )

    def test_falls_back_to_displayed_type(self) -> None:
        self.assertEqual(
            zte_client._device_display_name(
                {"DevName": "  ", "HostName": "", "DisplayedType": "router"}
            ),
            "router",
        )

    def test_unknown_when_nothing_present(self) -> None:
        self.assertEqual(zte_client._device_display_name({}), "unknown")


if __name__ == "__main__":
    unittest.main()
