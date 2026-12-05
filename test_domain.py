import concurrent.futures
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from domain import Store, RuleError, price
from extraction import extract, resolve, validate
from payments import fake_fact, normalize

class DomainTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.temp.name)/"test.db")
        self.owner=self.store.session()
        self.oid=self.store.save(self.owner,"studio","Нужно 5 карточек и 2 адаптации",5,2)
    def tearDown(self):
        self.temp.cleanup()
    def view(self):
        return self.store.view(self.owner,"studio",self.oid)
    def reserve(self):
        v=self.view()
        self.store.approve(self.owner,"studio",self.oid,v["current"],"demo_seller")
        aid=self.store.reserve(self.owner,"studio",self.oid,v["current"],True)
        self.store.bind(self.owner,"studio",self.oid,aid,str(uuid.uuid4()))
        return aid
    def fact(self,status):
        v=self.view()
        return fake_fact(v,v["attempts"][-1],status)
    def reconcile(self,aid,f):
        return self.store.reconcile(self.owner,"studio",self.oid,aid,f)
    def test_paid_revision_uses_its_own_request_and_preserves_history(self):
        old = self.view()["source"]
        self.store.save(self.owner,"studio","New request",3,6,self.oid)
        self.store.revise_quantities(self.owner,"studio",self.oid,3,7)
        self.assertEqual(self.view()["source"],"New request")
        self.assertEqual([v["source"] for v in self.view()["versions"]],
                         [old,"New request","New request"])
        aid = self.reserve()
        self.assertEqual(self.reconcile(aid,self.fact("succeeded")),"succeeded")
        self.assertIn("New request",self.view()["brief"])
        self.assertNotIn(old,self.view()["brief"])

    def test_legacy_migration_retains_only_provable_text(self):
        path = Path(self.temp.name)/"legacy.db"
        with closing(sqlite3.connect(path)) as c:
            c.executescript("""
                CREATE TABLE sessions(id TEXT PRIMARY KEY, created REAL NOT NULL, actions INT NOT NULL DEFAULT 0, last REAL NOT NULL DEFAULT 0);
                CREATE TABLE orders(id TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL, source TEXT NOT NULL, current INT NOT NULL DEFAULT 0, review INT NOT NULL DEFAULT 0);
                CREATE TABLE versions(order_id TEXT NOT NULL, n INT NOT NULL, card INT NOT NULL, adaptation INT NOT NULL, total INT NOT NULL, currency TEXT NOT NULL DEFAULT 'RUB', PRIMARY KEY(order_id,n));
                CREATE TRIGGER immutable_version BEFORE UPDATE ON versions BEGIN SELECT RAISE(ABORT,'immutable version'); END;
                CREATE TABLE briefs(order_id TEXT PRIMARY KEY,n INT NOT NULL,body TEXT NOT NULL);
                INSERT INTO sessions(id,created) VALUES('owner',strftime('%s','now'));
                INSERT INTO orders VALUES('paid','owner','studio','Original only',2,0);
                INSERT INTO orders VALUES('draft','owner','studio','Original only',2,0);
                INSERT INTO versions(order_id,n,card,adaptation,total) VALUES
                    ('paid',1,5,2,810000),('paid',2,3,6,630000),
                    ('draft',1,5,2,810000),('draft',2,3,6,630000);
                INSERT INTO briefs VALUES('paid',2,'Legacy brief copied Original only');
            """)
        Store(path)  # Migration can also be reopened.
        store = Store(path)
        view = store.view("owner","studio","paid")
        self.assertEqual([v["source"] for v in view["versions"]],["Original only",None])
        self.assertIsNone(view["source"])
        self.assertIn("не сохранено",view["brief"])
        self.assertNotIn("Original only",view["brief"])
        store.revise_quantities("owner","studio","draft",4,6)
        self.assertIsNone(store.view("owner","studio","draft")["source"])
        store.save("owner","studio","Actual new text",4,6,"draft")
        self.assertEqual([v["source"] for v in store.view("owner","studio","draft")["versions"]],
                         ["Original only",None,None,"Actual new text"])
        with closing(sqlite3.connect(path)) as c:
            self.assertEqual(c.execute("SELECT body FROM briefs WHERE order_id='paid'").fetchone()[0],
                             "Legacy brief copied Original only")
            with self.assertRaisesRegex(sqlite3.IntegrityError,"immutable version"):
                c.execute("UPDATE versions SET source='invented' WHERE order_id='paid' AND n=2")

    def test_clarify_and_totals(self):
        r=extract("Нужно 5 карточек и 2 адаптации","fake")
        self.assertEqual(r["status"],"clarify")
        with self.assertRaises(RuleError): resolve(r)
        self.assertEqual(price("studio",*resolve(r,"total")),810000)
        self.assertEqual(price("studio",*resolve(r,"each")),1050000)
    def test_clear_and_manual(self):
        self.assertEqual(price("studio",*resolve(extract("3 макета, 2 ресайза на каждый","fake"))),630000)
        self.assertEqual(extract("Нужен логотип","fake")["status"],"manual")
        self.assertEqual(extract("3 макета, 2 ресайза","fake")["status"],"clarify")
    def test_unverified_evidence(self):
        r={"status":"draft","card":5,"adaptation":0,"scope":"total","evidence":[{"code":"card","quote":"5 карточек"}]}
        with self.assertRaises(RuleError): validate(r,"4 карточки")
    def test_model_cannot_invent_scope(self):
        for scope in ("total","each"):
            r={"status":"draft","card":5,"adaptation":2,"scope":scope,"evidence":[{"code":"card","quote":"5 карточек"},{"code":"adaptation","quote":"2 адаптации"}]}
            checked=validate(r,"Нужно 5 карточек и 2 адаптации")
            self.assertEqual(checked["status"],"clarify")
            self.assertEqual(checked["scope"],"unspecified")
    def test_explicit_total_stays_resolved(self):
        for marker in ("всего", "суммарно", "итого"):
            with self.subTest(marker=marker):
                r={"status":"draft","card":4,"adaptation":3,"scope":"total","evidence":[{"code":"card","quote":"4 карточки"},{"code":"adaptation","quote":"3 адаптации"}]}
                checked=validate(r,f"Нужно 4 карточки и {marker} 3 адаптации")
                self.assertEqual(checked["status"],"draft")
                self.assertEqual(resolve(checked),(4,3))
    def test_conflicting_scope_requires_manual_review(self):
        r={"status":"draft","card":4,"adaptation":3,"scope":"each","evidence":[{"code":"card","quote":"4 карточки"},{"code":"adaptation","quote":"3 адаптации"}]}
        checked=validate(r,"4 карточки, 3 адаптации на каждую, всего 3 адаптации")
        self.assertEqual(checked,{"status":"manual"})
    def test_invalid_quantity(self):
        for x in (True,0,-1,101,1.5,"5"):
            with self.subTest(x=x),self.assertRaises(RuleError):
                price("studio",x,0)
    def test_new_version_requires_approval(self):
        self.reserve()
        self.store.save(self.owner,"studio","Нужно 5 карточек и 2 адаптации",5,0,self.oid)
        v=self.view()
        self.assertEqual([x["total"] for x in v["versions"]],[810000,750000])
        self.assertFalse(v["approved"])
        with self.assertRaises(RuleError):
            self.store.reserve(self.owner,"studio",self.oid,2,True)
        with self.assertRaises(sqlite3.IntegrityError),self.store.tx() as c:
            c.execute("UPDATE versions SET total=1 WHERE order_id=?",(self.oid,))
    def test_approval_and_client_confirmation(self):
        with self.assertRaises(RuleError): self.store.approve(self.owner,"studio",self.oid,1,"buyer")
        with self.assertRaises(RuleError): self.store.reserve(self.owner,"studio",self.oid,1,True)
        self.store.approve(self.owner,"studio",self.oid,1,"demo_seller")
        with self.assertRaises(RuleError): self.store.reserve(self.owner,"studio",self.oid,1,False)
    def test_pending_unknown_block_and_no_brief(self):
        aid=self.reserve()
        for state in ("unknown","pending"):
            self.assertEqual(self.reconcile(aid,self.fact(state)),state)
            self.assertIsNone(self.view()["brief"])
            with self.assertRaises(RuleError):
                self.store.reserve(self.owner,"studio",self.oid,1,True)
    def test_cleanup_retains_live_reconciliation_but_expires_ui(self):
        pending = self.oid
        unknown = self.store.save(self.owner, "studio", "Unknown", 2, 0)
        review = self.store.save(self.owner, "studio", "Review", 2, 0)
        settled = self.store.save(self.owner, "studio", "Settled", 2, 0)
        guest = self.store.save(self.owner, "studio", "Guest", 2, 0)

        def create_attempt(order, state, mode="live", obsolete=False):
            self.store.approve(self.owner, "studio", order, 1, "demo_seller")
            aid = self.store.reserve(self.owner, "studio", order, 1, True, mode)
            if state == "unknown":
                return None
            external = str(uuid.uuid4())
            self.store.bind(self.owner, "studio", order, aid, external)
            if obsolete:
                self.store.revise_quantities(self.owner, "studio", order, 3, 0)
            total = self.store.view(self.owner, "studio", order)["versions"][0]["total"]
            fact = dict(id=external, status=state, test=True, kopecks=total,
                        currency="RUB", reference=f"PF:{order}:v1", mode=mode)
            self.store.reconcile(self.owner, "studio", order, aid, fact)
            return external

        external = create_attempt(pending, "pending")
        create_attempt(unknown, "unknown")
        reviewed = create_attempt(review, "succeeded", obsolete=True)
        create_attempt(settled, "succeeded")
        create_attempt(guest, "pending", mode="fake")
        with self.store.tx() as c:
            c.execute("UPDATE sessions SET created=0 WHERE id=?", (self.owner,))
        self.store.cleanup()
        self.store.cleanup()
        with self.store.tx() as c:
            self.assertEqual({row[0] for row in c.execute("SELECT id FROM orders")},
                             {pending, unknown, review})
            rows = {r["order_id"]: (r["state"], r["external"]) for r in c.execute("SELECT * FROM attempts")}
            self.assertEqual(rows, {pending: ("pending", external), unknown: ("unknown", None),
                                    review: ("succeeded", reviewed)})
            self.assertEqual(c.execute("SELECT count(*) FROM versions").fetchone()[0], 4)
        with self.assertRaises(RuleError):
            self.store.view(self.owner, "studio", pending)

    def test_cancel_then_new_attempt(self):
        aid=self.reserve()
        self.assertEqual(self.reconcile(aid,self.fact("canceled")),"canceled")
        self.assertIsInstance(self.store.reserve(self.owner,"studio",self.oid,1,True),str)
    def test_one_brief(self):
        aid=self.reserve()
        for _ in range(3): self.assertEqual(self.reconcile(aid,self.fact("succeeded")),"succeeded")
        self.assertIsNotNone(self.view()["brief"])
        with self.store.tx() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM briefs").fetchone()[0],1)
    def test_old_version_paid(self):
        aid=self.reserve()
        self.store.save(self.owner,"studio","Нужно 5 карточек и 2 адаптации",5,0,self.oid)
        self.assertEqual(self.reconcile(aid,self.fact("succeeded")),"review")
        self.assertTrue(self.view()["review"])
        self.assertIsNone(self.view()["brief"])
        with self.assertRaises(RuleError):
            self.store.reserve(self.owner,"studio",self.oid,2,True)
    def test_tampering(self):
        for key,value in (("id",str(uuid.uuid4())),("test",False),("kopecks",1),("kopecks",810000.0),("currency","USD"),("reference","wrong"),("mode","live")):
            with self.subTest(key=key):
                self.oid=self.store.save(self.owner,"studio","Пять карточек",5,2)
                aid=self.reserve()
                f=self.fact("succeeded");f[key]=value
                self.assertEqual(self.reconcile(aid,f),"review")
                self.assertIsNone(self.view()["brief"])
    def test_isolation(self):
        other=self.store.session()
        self.assertEqual(self.store.list_ids(other,"studio"),[])
        self.assertEqual(self.store.list_ids(self.owner,"agency"),[])
        for owner,profile in ((other,"studio"),(self.owner,"agency")):
            with self.assertRaises(RuleError): self.store.view(owner,profile,self.oid)
            with self.assertRaises(RuleError): self.store.approve(owner,profile,self.oid,1,"demo_seller")
    def test_creation_race(self):
        self.store.approve(self.owner,"studio",self.oid,1,"demo_seller")
        def attempt(_):
            try: return self.store.reserve(self.owner,"studio",self.oid,1,True)
            except RuleError: return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(attempt,range(8)))
        self.assertEqual(sum(r is not None for r in result),1)
    def test_reconciliation_race(self):
        aid=self.reserve();f=self.fact("succeeded")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(lambda _:self.reconcile(aid,f),range(8))),["succeeded"]*8)
        with self.store.tx() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM briefs").fetchone()[0],1)
    def test_rebind_and_duplicate_external(self):
        aid=self.reserve()
        with self.assertRaises(RuleError): self.store.bind(self.owner,"studio",self.oid,aid,str(uuid.uuid4()))
    def test_terminal_status_conflict(self):
        aid=self.reserve()
        self.reconcile(aid,self.fact("canceled"))
        self.assertEqual(self.reconcile(aid,self.fact("succeeded")),"review")
        self.assertIsNone(self.view()["brief"])
    def test_normalize_strict_decimal(self):
        f=normalize({"id":"x","status":"pending","amount":{"value":"8100.00","currency":"RUB"}})
        self.assertEqual(f["kopecks"],810000)
        self.assertIsNone(f["test"])
        for value in ("NaN","Infinity","1.001"):
            with self.assertRaises(RuleError): normalize({"id":"x","status":"pending","amount":{"value":value,"currency":"RUB"}})

if __name__=="__main__":
    unittest.main()
