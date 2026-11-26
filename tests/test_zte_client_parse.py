#!/usr/bin/env python3
"""Fork 回归测试：zte_client 的纯函数（无需 HA / 路由器）。

运行：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import os
import unittest
from unittest.mock import patch

_HERE = os.path.dirname(os.path.abspath(__file__))
_CLIENT = os.path.join(
    _HERE, "..", "custom_components", "zte_router_hass", "zte_client.py"
)
_spec = importlib.util.spec_from_file_location("zte_client", _CLIENT)
zte_client = importlib.util.module_from_spec(_spec)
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
            host="192.168.1.2", username="admin", password="pw"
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


if __name__ == "__main__":
    unittest.main()
