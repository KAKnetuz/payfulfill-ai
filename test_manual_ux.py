"""Guest UX business regressions, isolated SQLite and no provider requests."""
import os
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


class ManualUXTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, {"PF_MODE": "fake", "PF_DB": os.path.join(temp.name, "guest.db")}))
        self.enterContext(patch("domain.Store.touch"))
        self.enterContext(patch("requests.Session.request", side_effect=AssertionError("Offline UX only")))
        self.app = AppTest.from_file("app.py", default_timeout=15).run()

    def radio(self, label):
        return next(r for r in self.app.radio if r.label == label)

    def button(self, label):
        return next(b for b in self.app.button if b.label == label)

    def number(self, label):
        return next(n for n in self.app.number_input if n.label == label)

    def manual(self, text="Нужно 5 карточек и 2 адаптации"):
        next(t for t in self.app.text_area if t.label == "Заявка").set_value(text).run()
        self.radio("Как составить смету").set_value("Ручная форма").run()
        self.assertEqual(self.app.text_area[0].value, text)

    def amount(self, value):
        self.assertTrue(any(value in m.value for m in self.app.markdown), value)
        self.assertFalse(self.app.exception)

    def test_explicit_scope_and_preview_before_save(self):
        self.manual()
        self.number("Карточки").set_value(5).run()
        self.number("Адаптации").set_value(2).run()
        self.assertIsNone(self.radio("Как считать адаптации").value)
        self.assertTrue(self.button("Сохранить смету из формы").disabled)
        self.assertFalse(any("pf-summary" in m.value for m in self.app.markdown))
        self.radio("Как считать адаптации").set_value("Всего").run()
        self.amount("8 100,00")
        self.assertFalse(self.button("Сохранить смету из формы").disabled)
        self.radio("Как считать адаптации").set_value("На каждую карточку").run()
        self.amount("10 500,00")
        self.assertTrue(any("Итоговое число адаптаций: 10" in c.value for c in self.app.caption))
        self.assertFalse(any('class="pf-quote-head"' in m.value for m in self.app.markdown))

    def test_three_cards_each_preview(self):
        self.manual("3 макета, 2 ресайза на каждый")
        self.number("Карточки").set_value(3).run()
        self.number("Адаптации").set_value(2).run()
        self.radio("Как считать адаптации").set_value("На каждую карточку").run()
        self.amount("6 300,00")
        self.assertTrue(any("Итоговое число адаптаций: 6" in c.value for c in self.app.caption))

    def test_zero_adaptations_save_reset_without_widget_warning(self):
        self.manual("Нужно 5 карточек без адаптаций")
        self.number("Карточки").set_value(5).run()
        self.assertFalse(any(r.label == "Как считать адаптации" for r in self.app.radio))
        self.amount("7 500,00")
        self.assertFalse(self.button("Сохранить смету из формы").disabled)
        self.button("Сохранить смету из формы").click().run()
        self.assertIsNone(self.number("Карточки").value)
        self.assertEqual(self.number("Адаптации").value, 0)
        self.assertEqual(self.app.text_area[0].value, "")
        self.assertFalse(self.app.exception)
        self.assertFalse(any("default value" in w.value or "Session State" in w.value for w in self.app.warning))

    def test_save_and_clear_do_not_reuse_scope(self):
        self.manual()
        self.number("Карточки").set_value(5).run()
        self.number("Адаптации").set_value(2).run()
        self.radio("Как считать адаптации").set_value("Всего").run()
        self.button("Сохранить смету из формы").click().run()
        self.number("Карточки").set_value(3).run()
        self.number("Адаптации").set_value(2).run()
        self.assertIsNone(self.radio("Как считать адаптации").value)
        self.radio("Как считать адаптации").set_value("На каждую карточку").run()
        self.button("Очистить черновик").click().run()
        self.number("Адаптации").set_value(2).run()
        self.assertIsNone(self.radio("Как считать адаптации").value)
        self.assertTrue(self.button("Сохранить смету из формы").disabled)

    def test_profile_prices_and_source_are_isolated(self):
        self.manual("Студия: 5 карточек")
        self.number("Карточки").set_value(5).run()
        self.amount("7 500,00")
        self.app.selectbox[0].set_value("agency").run()
        self.assertEqual(self.app.text_area[0].value, "")
        self.app.text_area[0].set_value("Агентство: 5 карточек").run()
        self.number("Карточки").set_value(5).run()
        self.number("Адаптации").set_value(2).run()
        self.radio("Как считать адаптации").set_value("Всего").run()
        self.amount("9 800,00")
        self.app.selectbox[0].set_value("studio").run()
        self.assertEqual(self.app.text_area[0].value, "Студия: 5 карточек")
        self.assertIsNone(self.number("Карточки").value)

    def test_expanded_quantity_limit_disables_save(self):
        self.manual()
        self.number("Карточки").set_value(100).run()
        self.number("Адаптации").set_value(11).run()
        self.radio("Как считать адаптации").set_value("На каждую карточку").run()
        self.assertTrue(self.button("Сохранить смету из формы").disabled)
        self.assertTrue(any("1000 адаптаций" in w.value for w in self.app.warning))
        self.assertFalse(self.app.exception)

    def test_six_report_requests_and_fallback_text_transfer(self):
        requests = [
            ("Нужно 5 карточек и 2 адаптации", "clarify"),
            ("3 макета, 2 ресайза на каждый", "draft"),
            ("Для набора органайзеров нужны 4 карточки и логотип", "off_catalog"),
            ("Нужны 4 карточки и 2 адаптации", "fallback"),
            ("Для Ozon сделайте 6 карточек для органайзеров, адаптации не нужны", "fallback"),
            ("Для набора свечей Wildberries нужен логотип", "off_catalog"),
        ]
        for source, expected in requests:
            with self.subTest(source=source):
                self.app = AppTest.from_file("app.py", default_timeout=15).run()
                self.app.text_area[0].set_value(source).run()
                self.button("Разобрать заявку").click().run()
                self.assertFalse(self.app.exception)
                self.assertTrue(any("Офлайн-симуляция разбора" in c.value for c in self.app.caption))
                if expected == "clarify":
                    self.assertTrue(any(b.label == "Всего" for b in self.app.button))
                elif expected == "draft":
                    self.amount("6 300,00")
                else:
                    self.assertFalse(any(b.label == "Сохранить смету" for b in self.app.button))
                    if expected == "off_catalog":
                        self.assertTrue(any("Логотипа нет в прайсе" in w.value for w in self.app.warning))
                    else:
                        self.assertTrue(any("ограничение набора примеров" in i.value for i in self.app.info))
                        self.assertFalse(any("нет в прайсе" in w.value for w in self.app.warning))
                    self.radio("Как составить смету").set_value("Ручная форма").run()
                    self.assertEqual(self.app.text_area[0].value, source)
                    if expected == "off_catalog":
                        self.assertTrue(any("сохранить эту заявку нельзя" in w.value for w in self.app.warning))
                        self.assertTrue(self.button("Сохранить смету из формы").disabled)
                    self.radio("Как составить смету").set_value("Заявка с разбором").run()
                    self.assertEqual(self.app.text_area[0].value, source)

    def test_mixed_request_cannot_be_saved_or_paid(self):
        self.manual("Для набора органайзеров нужны 4 карточки и логотип")
        self.number("Карточки").set_value(4).run()
        self.amount("6 000,00")
        self.assertTrue(self.button("Сохранить смету из формы").disabled)
        self.assertFalse(any('class="pf-quote-head"' in m.value for m in self.app.markdown))
        from domain import Store
        store = Store(os.environ["PF_DB"])
        self.assertEqual(store.list_ids(self.app.session_state["owner"], "studio"), [])
        self.assertFalse(any(b.label.startswith("К оплате") for b in self.app.button))
        self.app.text_area[0].set_value("Нужны 4 карточки").run()
        self.assertFalse(self.button("Сохранить смету из формы").disabled)
        self.assertFalse(self.app.exception)

    def test_explicit_no_logo_is_not_an_off_catalog_request(self):
        self.manual("Нужны 4 карточки, логотип не нужен")
        self.number("Карточки").set_value(4).run()
        self.assertFalse(self.button("Сохранить смету из формы").disabled)
        self.assertFalse(any("Логотипа нет в прайсе" in w.value for w in self.app.warning))
        self.amount("6 000,00")

    def test_changed_text_cannot_save_stale_preview(self):
        from domain import Store
        from extraction import extract
        for switch_modes in (False, True):
            with self.subTest(switch_modes=switch_modes):
                self.app = AppTest.from_file("app.py", default_timeout=15).run()
                original = "Нужно 5 карточек и 2 адаптации"
                replacement = "Нужны 4 карточки и логотип"
                self.app.text_area[0].set_value(original).run()
                self.button("Разобрать заявку").click().run()
                self.button("На каждую").click().run()
                self.amount("10 500,00")
                if switch_modes:
                    self.radio("Как составить смету").set_value("Ручная форма").run()
                self.app.text_area[0].set_value(replacement).run()
                if switch_modes:
                    self.radio("Как составить смету").set_value("Заявка с разбором").run()
                self.assertEqual(self.app.text_area[0].value, replacement)
                self.assertFalse(any(b.label == "Сохранить смету" for b in self.app.button))
                self.assertFalse(any("10 500,00" in m.value for m in self.app.markdown))
                self.assertNotIn("draft_studio", self.app.session_state)
                self.assertFalse(self.app.exception)
                store = Store(os.environ["PF_DB"])
                self.assertEqual(store.list_ids(self.app.session_state["owner"], "studio"), [])
                with patch("extraction.extract", wraps=extract) as extractor:
                    self.button("Разобрать заявку").click().run()
                extractor.assert_called_once_with(replacement, "fake")
                self.assertTrue(any("Логотипа нет в прайсе" in w.value for w in self.app.warning))
                self.assertFalse(any(b.label == "Сохранить смету" for b in self.app.button))

    def test_assisted_expanded_quantity_limit_preserves_order_list(self):
        from domain import Store
        from extraction import validate
        owner = self.app.session_state["owner"]
        store = Store(os.environ["PF_DB"])
        existing = store.save(owner, "studio", "5 карточек без адаптаций", 5, 0)
        source = "100 карточек, 11 адаптаций на каждую"
        result = validate(
            {
                "status": "draft", "card": 100, "adaptation": 11, "scope": "each",
                "evidence": [
                    {"code": "card", "quote": "100 карточек"},
                    {"code": "adaptation", "quote": "11 адаптаций"},
                ],
            },
            source,
        )
        self.app.text_area[0].set_value(source).run()
        with patch("extraction.extract", return_value=result):
            self.button("Разобрать заявку").click().run()
        self.assertTrue(any("0–1000 адаптаций" in w.value for w in self.app.warning))
        self.assertTrue(any(h.value == "Мои сметы" for h in self.app.header))
        self.amount("7 500,00")
        self.assertFalse(any(b.label == "Сохранить смету" for b in self.app.button))
        self.assertEqual(store.list_ids(owner, "studio"), [existing])
