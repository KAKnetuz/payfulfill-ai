"""Offline regression for binding model evidence to individual catalog items."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from domain import RuleError
from extraction import resolve, validate


def proposal(cards, adaptations, card_quote, adaptation_quote=None, scope="total"):
    evidence = [{"code": "card", "quote": card_quote}]
    if adaptation_quote is not None:
        evidence.append({"code": "adaptation", "quote": adaptation_quote})
    return dict(status="draft", card=cards, adaptation=adaptations, scope=scope, evidence=evidence)


class GroundingTests(unittest.TestCase):
    def test_multi_item_quote_cannot_swap_quantities(self):
        for text in ("5 карточек\n2 адаптации", "Нужно 5 карточек и 2 адаптации"):
            with self.subTest(text=text):
                self.assertEqual(validate(proposal(5, 2, text, text), text)["status"], "clarify")
                with self.assertRaises(RuleError):
                    validate(proposal(2, 5, text, text), text)

    def test_a_missing_quantity_cannot_be_borrowed_or_invented(self):
        for text, response in (
            ("Нужны карточки и 2 адаптации", proposal(2, 2, "карточки и 2 адаптации", "2 адаптации")),
            ("5 карточек и адаптации", proposal(5, 5, "5 карточек", "5 карточек и адаптации")),
            ("5 карточек и адаптации", proposal(5, 0, "5 карточек")),
            ("5 карточек и 2 адаптации", proposal(5, 0, "5 карточек")),
            ("5 карточек", proposal(5, None, "5 карточек")),
            ("Нужно 1,5 карточек", proposal(5, 0, "5 карточек")),
            ("Нужно 5–8 карточек", proposal(8, 0, "8 карточек")),
        ):
            with self.subTest(text=text, response=response), self.assertRaises(RuleError):
                validate(response, text)

    def test_known_phrases_and_numbered_items(self):
        for text, response, expected in (
            ("Нужно 5 карточек без адаптаций", proposal(5, 0, "5 карточек"), (5, 0)),
            ("Нужно 5 карточек", proposal(5, 0, "5 карточек"), (5, 0)),
            ("5 карточек, ресайзы не нужны", proposal(5, 0, "5 карточек"), (5, 0)),
            ("Макеты: 3, адаптации — 2 всего", proposal(3, 2, "Макеты: 3", "адаптации — 2"), (3, 2)),
            ("3 макета, 2 ресайза на каждый", proposal(3, 2, "3 макета", "2 ресайза", "each"), (3, 6)),
            ("5 карточек, 0 адаптаций", proposal(5, 0, "5 карточек", "0 адаптаций"), (5, 0)),
            ("5 карточек и 2 адаптации карточек всего", proposal(5, 2, "5 карточек", "2 адаптации карточек"), (5, 2)),
            ("Карточки: 5; адаптации карточек: 2 всего", proposal(5, 2, "Карточки: 5", "адаптации карточек: 2"), (5, 2)),
        ):
            with self.subTest(text=text):
                self.assertEqual(resolve(validate(response, text)), expected)

    def test_count_first_adaptation_accepts_short_exact_quote(self):
        text = "5 карточек и 2 адаптации карточек всего"
        self.assertEqual(resolve(validate(proposal(5, 2, "5 карточек", "2 адаптации"), text)), (5, 2))
        with self.assertRaises(RuleError):
            validate(proposal(5, 5, "5 карточек", "5 карточек"), text)

    def test_unclear_scope_preserves_clarification(self):
        text = "Нужно 5 карточек и 2 адаптации"
        result = validate(proposal(5, 2, "5 карточек", "2 адаптации", "each"), text)
        self.assertEqual(result["status"], "clarify")
        self.assertEqual(resolve(result, "total"), (5, 2))
        self.assertEqual(resolve(result, "each"), (5, 10))

    def test_guest_app_can_prepare_quote_without_adaptations(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict("os.environ", {
            "PF_MODE": "fake", "PF_DB": str(Path(temp) / "offline.db"),
        }), patch("domain.Store.touch"), patch("requests.Session.request", side_effect=AssertionError("Network disabled")):
            app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=15).run()
            next(t for t in app.text_area if t.label == "Заявка").set_value("Нужно 5 карточек без адаптаций").run()
            next(b for b in app.button if b.label == "Разобрать заявку").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(b.label == "Сохранить смету" for b in app.button))
            self.assertFalse(any(b.label == "Всего" for b in app.button))
