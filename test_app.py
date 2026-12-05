import os
import tempfile
import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

SOURCE = "Нужно 5 карточек и 2 адаптации"

class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"PF_MODE":"fake","PF_DB":os.path.join(self.temp.name,"ui.db")})
        self.env.start()
        self.app=AppTest.from_file("app.py",default_timeout=15).run()
    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()
    def button(self,label):
        return next(b for b in self.app.button if b.label==label)
    def role(self,value):
        next(r for r in self.app.radio if r.label=="Роль в демо").set_value(value).run()
    def parse(self):
        next(t for t in self.app.text_area if t.label=="Заявка").set_value(SOURCE).run()
        self.button("Разобрать заявку").click().run()
    def has_amount(self,amount):
        return any(amount in m.value for m in self.app.markdown)
    def approve(self,n):
        self.role("Продавец в демо")
        self.button("Утвердить v"+str(n)).click().run()
        self.role("Клиент")
    def demo_app(self, demo_values):
        app = AppTest.from_file("app.py", default_timeout=15)
        app.query_params["demo"] = demo_values
        return app.run()

    def test_demo_link_uses_placeholder_and_explicit_example(self):
        app = self.demo_app(["1"])
        field = next(t for t in app.text_area if t.label == "Заявка")
        self.assertEqual(field.value, "")
        self.assertEqual(field.proto.placeholder, f"Например: {SOURCE}")
        self.assertTrue(next(b for b in app.button if b.label == "Разобрать заявку").disabled)
        next(r for r in app.radio if r.label == "Как составить смету").set_value("Ручная форма").run()
        manual = next(t for t in app.text_area if t.label == "Исходное сообщение клиента")
        self.assertEqual(manual.value, "")
        self.assertEqual(manual.proto.placeholder, f"Например: {SOURCE}")
        next(r for r in app.radio if r.label == "Как составить смету").set_value("Заявка с разбором").run()
        next(b for b in app.button if b.label == "5 карточек и 2 адаптации").click().run()
        field = next(t for t in app.text_area if t.label == "Заявка")
        self.assertEqual(field.value, SOURCE)
        self.assertFalse(next(b for b in app.button if b.label == "Разобрать заявку").disabled)
        self.assertFalse(any(b.label.startswith("К оплате") for b in app.button))
        self.assertFalse(any(b.label == "Сохранить смету" for b in app.button))
        field.set_value("Нужны 3 карточки").run()
        self.assertEqual(next(t for t in app.text_area if t.label == "Заявка").value, "Нужны 3 карточки")
        next(b for b in app.button if b.label == "Очистить черновик").click().run()
        self.assertEqual(next(t for t in app.text_area if t.label == "Заявка").value, "")
        new_session = self.demo_app(["1"])
        self.assertNotEqual(app.session_state["owner"], new_session.session_state["owner"])
        self.assertEqual(next(t for t in new_session.text_area if t.label == "Заявка").value, "")

    def test_regular_start_and_other_demo_values_leave_input_empty(self):
        for app in (self.app, self.demo_app(["not-a-preset"]), self.demo_app(["1", "1"])):
            self.assertEqual(next(t for t in app.text_area if t.label == "Заявка").value, "")

    def test_entry_to_brief(self):
        a=self.app
        self.assertEqual(len(a.exception),0)
        with patch("domain.Store.touch"):
            self.parse()
            self.button("Всего").click().run()
            self.button("Сохранить смету").click().run()
            self.assertTrue(self.has_amount("8 100,00 ₽"))
            self.approve(1)
            self.button("К оплате · 8 100,00 ₽").click().run()
            self.assertFalse(any(b.label.startswith("К оплате") for b in a.button))
            self.button("Имитировать оплату").click().run()
            self.assertFalse(any("Бриф •" in t.value for t in a.text))
            self.button("Проверить статус").click().run()
        self.assertEqual(len(a.exception),0)
        self.assertTrue(any("Оплата подтверждена" in s.value for s in a.success))
        self.assertEqual(sum("Бриф •" in t.value for t in a.text),1)
    def test_no_quote_until_clarification(self):
        self.parse()
        self.assertFalse(any(b.label=="Сохранить смету" for b in self.app.button))
        self.assertTrue(any(b.label=="Всего" for b in self.app.button))
        self.assertTrue(any(b.label=="На каждую" for b in self.app.button))
        self.assertFalse(any('class="pf-quote-head"' in m.value for m in self.app.markdown))
    def test_profiles_do_not_share_order(self):
        with patch("domain.Store.touch"):
            self.parse()
            self.button("Всего").click().run()
            self.button("Сохранить смету").click().run()
        self.app.selectbox[0].set_value("agency").run()
        self.assertFalse(any('class="pf-quote-head"' in m.value for m in self.app.markdown))
        self.assertEqual(len(self.app.exception),0)
    def test_theme_preserves_clarification_and_quote(self):
        a=self.app
        self.parse()
        next(r for r in a.radio if r.label=="Тема").set_value("Тёмная").run()
        self.assertTrue(any(b.label=="Всего" for b in a.button))
        self.assertFalse(any(b.label=="Сохранить смету" for b in a.button))
        self.button("Всего").click().run()
        with patch("domain.Store.touch"):
            self.button("Сохранить смету").click().run()
        next(r for r in a.radio if r.label=="Тема").set_value("Светлая").run()
        self.assertTrue(self.has_amount("8 100,00 ₽"))
        self.assertIn("light",str(a.query_params["theme"]))
        self.assertTrue(any("Из сообщения клиента в смету" in m.value for m in a.markdown))
        self.assertEqual(len(a.exception),0)
    def test_full_recomposition_shows_and_fulfills_new_request(self):
        a = self.app
        updated = "3 макета, 2 ресайза на каждый"
        with patch("domain.Store.touch"):
            self.parse()
            self.button("Всего").click().run()
            self.button("Сохранить смету").click().run()
            self.button("Ввести полный состав заново").click().run()
            next(t for t in a.text_area if t.label == "Заявка").set_value(updated).run()
            self.button("Разобрать заявку").click().run()
            self.button("Сохранить смету").click().run()
            self.role("Продавец в демо")
            self.assertIn(updated,[t.value for t in a.text])
            self.assertNotIn(SOURCE,[t.value for t in a.text])
            self.button("Утвердить v2").click().run()
            self.role("Клиент")
            self.button("К оплате · 6 300,00 ₽").click().run()
            self.button("Имитировать оплату").click().run()
            self.button("Проверить статус").click().run()
        self.assertFalse(a.exception)
        briefs = [t.value for t in a.text if "Бриф •" in t.value]
        self.assertEqual(len(briefs),1)
        self.assertIn(updated,briefs[0])
        self.assertNotIn(SOURCE,briefs[0])

    def test_late_payment_after_approved_revision(self):
        a=self.app
        with patch("domain.Store.touch"):
            self.parse()
            self.button("Всего").click().run()
            self.button("Сохранить смету").click().run()
            self.approve(1)
            self.button("К оплате · 8 100,00 ₽").click().run()
            next(n for n in a.number_input if (n.key or "").startswith("edit_adapt_")).set_value(0).run()
            self.button("Сохранить правку").click().run()
            self.assertTrue(self.has_amount("7 500,00 ₽"))
            approval_hint = "Новая версия требует утверждения."
            self.assertTrue(any(approval_hint in c.value for c in a.caption))
            self.approve(2)
            self.assertFalse(any(approval_hint in c.value for c in a.caption))
            self.button("Имитировать оплату").click().run()
            self.button("Проверить статус").click().run()
        self.assertEqual(len(a.exception),0)
        self.assertTrue(any("Нужна сверка" in e.value for e in a.error))
        self.assertFalse(any(approval_hint in c.value for c in a.caption))
        self.assertTrue(any("Предыдущая v1:" in c.value for c in a.caption))
        self.assertFalse(any("Бриф •" in t.value for t in a.text))
        self.assertFalse(any(b.label.startswith("К оплате") for b in a.button))

if __name__=="__main__":
    unittest.main()
