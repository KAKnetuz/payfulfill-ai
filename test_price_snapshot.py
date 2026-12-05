"""Regression tests for immutable version pricing and additive SQLite migration."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from domain import PRICES, Store, version_rates

OLD_RATES = {"card": 150_000, "adaptation": 30_000}
SAME_TOTAL_RATES = {"card": 140_000, "adaptation": 55_000}
NEW_RATES = {"card": 160_000, "adaptation": 40_000}


class PriceSnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "prices.db"

    def rates(self, values):
        return patch.dict(PRICES["studio"], values)

    def test_existing_version_is_immutable_and_new_version_uses_new_rates(self):
        store = Store(self.path)
        owner = store.session()
        with self.rates(OLD_RATES):
            oid = store.save(owner, "studio", "first", 5, 2)
        store.approve(owner, "studio", oid, 1, "demo_seller")
        with self.rates(NEW_RATES):
            store.revise_quantities(owner, "studio", oid, 5, 2)
        versions = store.view(owner, "studio", oid)["versions"]
        self.assertEqual([version_rates(v) for v in versions], [OLD_RATES, NEW_RATES])
        self.assertEqual([v["total"] for v in versions], [810_000, 880_000])
        with closing(sqlite3.connect(self.path)) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable version"):
                conn.execute("UPDATE versions SET card_unit=1 WHERE order_id=? AND n=1", (oid,))

    def test_paid_legacy_keeps_total_and_shows_no_unit_rate_in_both_roles(self):
        with patch.dict(os.environ, {"PF_MODE": "fake", "PF_DB": str(self.path)}):
            app = AppTest.from_file("app.py", default_timeout=15).run()
            owner = app.session_state["owner"]
            store = Store(self.path)
            with self.rates(OLD_RATES):
                oid = store.save(owner, "studio", "Initial", 5, 2)
            store.approve(owner, "studio", oid, 1, "demo_seller")
            # Reproduce the precise immediately preceding schema, keeping data and the trigger.
            with closing(sqlite3.connect(self.path)) as conn:
                conn.execute("ALTER TABLE versions DROP COLUMN card_unit")
                conn.execute("ALTER TABLE versions DROP COLUMN adaptation_unit")
                conn.execute("INSERT INTO briefs(order_id,n,body) VALUES(?,1,'Legacy paid brief')", (oid,))
                conn.commit()
            with self.rates(SAME_TOTAL_RATES):
                app.run()
                markup = " ".join(m.value for m in app.markdown if 'pf-summary' in m.value)
                self.assertIn("Цена за единицу не сохранена", markup)
                self.assertNotIn("1 400,00", markup)
                self.assertTrue(any("8 100,00" in m.value for m in app.markdown))
                next(r for r in app.radio if r.label == "Роль в демо").set_value("Продавец в демо").run()
                self.assertTrue(any("цена за единицу не сохранена" in t.value for t in app.text))
                self.assertFalse(any("1 400,00" in t.value for t in app.text))
                self.assertIn("Legacy paid brief", [t.value for t in app.text])
                self.assertTrue(any("8 100,00" in m.value for m in app.markdown))
            self.assertFalse(app.exception)
            view = Store(self.path).view(owner, "studio", oid)
            self.assertEqual(version_rates(view["versions"][-1]), {"card": None, "adaptation": None})
            self.assertEqual(view["versions"][-1]["total"], 810_000)

    def test_approved_ui_preserves_known_unit_rates_even_when_new_total_matches(self):
        with patch.dict(os.environ, {"PF_MODE": "fake", "PF_DB": str(self.path)}):
            app = AppTest.from_file("app.py", default_timeout=15).run()
            owner = app.session_state["owner"]
            store = Store(self.path)
            with self.rates(OLD_RATES):
                oid = store.save(owner, "studio", "First", 5, 2)
            store.approve(owner, "studio", oid, 1, "demo_seller")
            with self.rates(SAME_TOTAL_RATES):
                app.run()
                markup = " ".join(m.value for m in app.markdown if 'pf-summary' in m.value)
                self.assertIn("1 500,00", markup)
                self.assertNotIn("1 400,00", markup)
                next(r for r in app.radio if r.label == "Роль в демо").set_value("Продавец в демо").run()
                line = next(t.value for t in app.text if "Дизайн карточки" in t.value)
                self.assertIn("1 500,00", line)
                self.assertIn("300,00", line)
                self.assertNotIn("1 400,00", line)
            self.assertFalse(app.exception)
