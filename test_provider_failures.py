"""Offline app-boundary regressions; no real binding, token, or network."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests
from streamlit import config
from streamlit.testing.v1 import AppTest

from domain import Store
from payments import MCP_URL, ContestMCP


SOURCE = "Нужно 5 карточек и 2 адаптации"
TOKEN = "offline-mcp-token"
BINDING = {
    "endpoint": MCP_URL,
    "shop_id": "offline-shop",
    "test_store_confirmed": True,
    "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
}
TOOLS = [
    {"name": name, "inputSchema": {"properties": dict.fromkeys(fields, {})}}
    for name, fields in (
        ("create_payment", ("amount", "description")),
        ("get_payment", ("id",)),
    )
]


def response(payload, status=200):
    result = requests.Response()
    result.status_code = status
    result.headers["Content-Type"] = "application/json"
    result._content = json.dumps(payload).encode()
    return result


class ProviderFailuresTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = os.path.join(temp.name, "offline.db")
        self.enterContext(patch.dict(os.environ, {
            "PF_MODE": "contest_local",
            "PF_CONTEST_OPT_IN": "1",
            "PF_CONTEST_MCP_TOKEN": TOKEN,
            "PF_DB": self.db,
            "YANDEX_API_KEY": "offline-model-key",
            "YANDEX_MODEL_URI": "gpt://offline/model",
        }))
        self.enterContext(patch("domain.Store.touch"))
        original_read_text = Path.read_text

        def read_text(path, *args, **kwargs):
            if path.name == "contest-binding.json":
                return json.dumps(BINDING)
            return original_read_text(path, *args, **kwargs)

        self.enterContext(patch.object(Path, "read_text", read_text))
        get_option = config.get_option
        self.enterContext(patch("streamlit.get_option", side_effect=lambda name:
            "127.0.0.1" if name == "server.address" else get_option(name)))
        self.yandex = self.enterContext(patch("requests.post", side_effect=AssertionError("Unplanned model call")))
        self.mcp = self.enterContext(patch("requests.Session.post", side_effect=AssertionError("Unplanned MCP call")))
        self.network = self.enterContext(patch("requests.Session.request", side_effect=AssertionError("Network disabled")))
        self.store = Store(self.db)

    def tearDown(self):
        self.network.assert_not_called()

    def start(self):
        return AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=15).run()

    def click(self, app, label):
        next(b for b in app.button if b.label == label).click().run()
        self.assertFalse(app.exception)

    def view(self, app, oid):
        return self.store.view(app.session_state["owner"], "studio", oid)

    def approved(self):
        app = self.start()
        self.assertFalse(app.exception)
        owner = app.session_state["owner"]
        oid = self.store.save(owner, "studio", SOURCE, 5, 2)
        self.store.approve(owner, "studio", oid, 1, "demo_seller")
        app.run()
        return app, oid

    def assert_no_replay_or_brief(self, app, oid):
        self.assertFalse(self.view(app, oid)["brief"])
        self.assertFalse(any(b.label.startswith("К оплате") for b in app.button))
        self.assertFalse(any("Бриф •" in t.value for t in app.text))

    def test_yandex_failures_leave_source_for_manual_form_without_quote(self):
        failures = {
            "timeout": requests.Timeout(),
            "http_error": response({}, 503),
            "malformed": response({"result": {"alternatives": [{"message": {"text": "not-json"}}]}}),
            "empty_alternatives": response({"result": {"alternatives": []}}),
        }
        for scenario, failure in failures.items():
            with self.subTest(scenario=scenario):
                self.yandex.reset_mock()
                self.yandex.side_effect = [failure]
                app = self.start()
                next(t for t in app.text_area if t.label == "Заявка").set_value(SOURCE).run()
                self.click(app, "Разобрать заявку")
                self.assertTrue(any("Разбор не подтверждён" in m.value for m in app.info))
                self.assertFalse(any(b.label == "Сохранить смету" for b in app.button))
                mode = next(r for r in app.radio if r.label == "Как составить смету")
                mode.set_value("Ручная форма").run()
                self.assertFalse(app.exception)
                self.assertEqual(next(t for t in app.text_area if t.label == "Исходное сообщение клиента").value, SOURCE)
                self.assertEqual(self.store.list_ids(app.session_state["owner"], "studio"), [])
                self.yandex.assert_called_once()
                self.mcp.assert_not_called()

    def test_mcp_create_timeout_keeps_one_unknown_attempt_and_blocks_retry(self):
        app, oid = self.approved()
        self.mcp.side_effect = [
            response({"result": {}}), response({"result": {"tools": TOOLS}}), requests.Timeout(),
        ]
        self.click(app, next(b.label for b in app.button if b.label.startswith("К оплате")))
        self.assertTrue(any("Создание не подтверждено" in m.value for m in app.error))
        attempts = self.view(app, oid)["attempts"]
        self.assertEqual(len(attempts), 1)
        self.assertEqual((attempts[0]["state"], attempts[0]["external"]), ("unknown", None))
        app.run()
        self.assert_no_replay_or_brief(app, oid)
        self.click(app, "Проверить статус")
        self.assertTrue(any("Внешний ID неизвестен" in m.value for m in app.error))
        self.assertEqual(self.view(app, oid)["attempts"], attempts)
        self.assertEqual([call.kwargs["json"]["method"] for call in self.mcp.call_args_list],
                         ["initialize", "tools/list", "tools/call"])
        self.assertEqual(self.mcp.call_args.kwargs["json"]["params"]["name"], "create_payment")

    def test_pending_checkout_preserves_link_only_for_omitted_confirmation(self):
        app, oid = self.approved()
        total = self.view(app, oid)["versions"][-1]["total"]
        data = {
            "id": "43728807-47c2-48bc-8239-60907412724e", "status": "pending", "test": True,
            "amount": {"value": f"{total // 100}.{total % 100:02d}", "currency": "RUB"},
            "description": f"PF:{oid}:v1",
        }
        link = "https://yoomoney.ru/checkout/payments/v2/contract?orderId=" + data["id"]
        wrong = "https://yoomoney.ru/checkout/payments/v2/contract?orderId=other"
        create = dict(data, confirmation_url=link)
        def payment(data):
            return response({"result": {"structuredContent": data}})
        self.mcp.side_effect = [
            response({"result": {}}), response({"result": {"tools": TOOLS}}), payment(create),
            payment(data), payment(dict(data, confirmation_url=wrong)),
            payment(create), payment(dict(data, status="succeeded", confirmation_url=link)),
        ]
        self.click(app, next(b.label for b in app.button if b.label.startswith("К оплате")))
        attempt = self.view(app, oid)["attempts"][0]
        self.assertEqual(app.session_state["confirmation_" + attempt["id"]], link)
        self.assertEqual(app.get("link_button")[0].proto.url, link)
        self.click(app, "Проверить статус")
        self.assertEqual(app.get("link_button")[0].proto.url, link)
        self.click(app, "Проверить статус")
        self.assertFalse(app.get("link_button"))
        self.assert_no_replay_or_brief(app, oid)
        self.click(app, "Проверить статус")
        self.assertEqual(app.get("link_button")[0].proto.url, link)
        self.click(app, "Проверить статус")
        self.assertFalse(app.get("link_button"))
        self.assertIsNone(app.session_state["confirmation_" + attempt["id"]])
        self.assertTrue(self.view(app, oid)["brief"])

    def test_mcp_read_timeout_then_success_recovers_without_duplicate_brief(self):
        app, oid = self.approved()
        before = self.view(app, oid)
        total = before["versions"][-1]["total"]
        data = {
            "id": "43728807-47c2-48bc-8239-60907412724e", "status": "pending", "test": True,
            "amount": {"value": f"{total // 100}.{total % 100:02d}", "currency": "RUB"},
            "description": f"PF:{oid}:v1",
        }
        pending = response({"result": {"structuredContent": data}})
        paid = dict(data, status="succeeded")
        succeeded = response({"result": {"structuredContent": paid}})
        self.mcp.side_effect = [
            response({"result": {}}), response({"result": {"tools": TOOLS}}), pending,
            requests.Timeout(), succeeded, succeeded,
        ]
        self.click(app, next(b.label for b in app.button if b.label.startswith("К оплате")))
        attempts = self.view(app, oid)["attempts"]
        self.assertEqual(len(attempts), 1)
        self.assertEqual((attempts[0]["state"], attempts[0]["external"]), ("pending", data["id"]))
        self.click(app, "Проверить статус")
        self.assertTrue(any("MCP недоступен" in m.value for m in app.error))
        self.assertEqual(self.view(app, oid)["attempts"], attempts)
        self.assert_no_replay_or_brief(app, oid)
        self.click(app, "Проверить статус")
        self.assertTrue(any("Оплата подтверждена" in m.value for m in app.success))
        self.assertEqual(sum("Бриф •" in t.value for t in app.text), 1)
        self.assertFalse(any(b.label == "Проверить статус" for b in app.button))
        brief = self.view(app, oid)["brief"]

        # The UI no longer offers the operation; replay at the same reconciliation boundary.
        provider = ContestMCP(TOKEN, BINDING, opt_in=True)
        fact = provider.verified_fact(provider.read(data["id"]))
        self.assertEqual(self.store.reconcile(app.session_state["owner"], "studio", oid,
                                             attempts[0]["id"], fact), "succeeded")
        self.assertEqual(self.view(app, oid)["brief"], brief)
        app.run()
        self.assertEqual(sum("Бриф •" in t.value for t in app.text), 1)
        calls = [call.kwargs["json"]["params"] for call in self.mcp.call_args_list
                 if call.kwargs["json"]["method"] == "tools/call"]
        self.assertEqual([call["name"] for call in calls],
                         ["create_payment", "get_payment", "get_payment", "get_payment"])
        for call in calls[1:]:
            self.assertEqual(call["arguments"], {"id": data["id"]})
