import os
import tempfile
import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"PF_DB":os.path.join(self.temp.name,"ui.db")})
        self.env.start()
        self.app=AppTest.from_file("app.py",default_timeout=15).run()
    def tearDown(self):
        self.env.stop();self.temp.cleanup()
    def button(self,label):
        return next(b for b in self.app.button if b.label==label)
    def test_entry_to_brief(self):
        a=self.app
        self.assertEqual(len(a.exception),0)
        self.button("Разобрать пример").click().run()
        next(r for r in a.radio if r.label=="Уточните объём").set_value("Всего").run()
        with patch("domain.Store.touch"):
            self.button("Сохранить новую версию сметы").click().run()
            self.assertEqual(a.metric[0].value,"8 100 ₽")
            a.radio[0].set_value("Демонстрационный продавец").run()
            self.button("Утвердить текущую версию").click().run()
            a.radio[0].set_value("Покупатель").run()
            a.checkbox[0].check().run()
            self.button("Начать симуляцию оплаты").click().run()
            self.assertFalse(any(b.label=="Начать симуляцию оплаты" for b in a.button))
            a.radio[0].set_value("Демонстрационный продавец").run()
            next(s for s in a.selectbox if s.label.startswith("СИМУЛЯТОР")).set_value("succeeded").run()
            self.button("Применить тестовый результат").click().run()
        self.assertEqual(len(a.exception),0)
        self.assertTrue(any("В работе" in x.value for x in a.success))
        self.assertTrue(any("Бриф" in x.value for x in a.text))
    def test_no_quote_until_clarification(self):
        self.button("Разобрать пример").click().run()
        self.assertFalse(any(b.label=="Сохранить новую версию сметы" for b in self.app.button))
        self.assertEqual(len(self.app.metric),0)
    def test_profiles_do_not_share_order(self):
        with patch("domain.Store.touch"):
            self.button("Сохранить ручной состав").click().run()
        self.app.selectbox[0].set_value("agency").run()
        self.assertEqual(len(self.app.metric),0)
        self.assertEqual(len(self.app.exception),0)

if __name__=="__main__":
    unittest.main()
