"""Contest implementation from scratch. All money is integer kopecks."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

PRICES = json.loads(Path(__file__).with_name("prices.json").read_text(encoding="utf-8"))
class RuleError(ValueError):
    pass

def quantities(card, adaptation):
    if type(card) is not int or type(adaptation) is not int or not 1 <= card <= 100 or not 0 <= adaptation <= 1000:
        raise RuleError("Допустимо 1–100 карточек и 0–1000 адаптаций.")
    return card, adaptation

def unit_rates(profile):
    if profile not in PRICES:
        raise RuleError("Неизвестный прайс.")
    rates = PRICES[profile]
    return {"card": rates["card"], "adaptation": rates["adaptation"]}

def version_rates(version):
    return {"card": version["card_unit"], "adaptation": version["adaptation_unit"]}

def price(profile, card, adaptation):
    quantities(card, adaptation)
    rates = unit_rates(profile)
    return card * rates["card"] + adaptation * rates["adaptation"]

SOURCE_UNAVAILABLE = "Исходное сообщение этой версии не сохранено."

def _version_source(order, version):
    # The old schema only stored the initial request. Later text is unknowable.
    if version["source"] is None and version["n"] == 1:
        return order["source"]
    return version["source"]

def _brief(version, source):
    request = source if source is not None else SOURCE_UNAVAILABLE
    return (f"Бриф • версия {version['n']}\nКарточки: {version['card']}\n"
            f"Адаптации: {version['adaptation']}\nСумма: {version['total']//100} RUB\n"
            f"Исходная заявка: {request}")

class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, created REAL NOT NULL, actions INT NOT NULL DEFAULT 0, last REAL NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL, source TEXT NOT NULL, current INT NOT NULL DEFAULT 0, review INT NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS versions(order_id TEXT NOT NULL, n INT NOT NULL, card INT NOT NULL, adaptation INT NOT NULL, total INT NOT NULL, currency TEXT NOT NULL DEFAULT 'RUB', source TEXT, card_unit INTEGER, adaptation_unit INTEGER, PRIMARY KEY(order_id,n));
            CREATE TRIGGER IF NOT EXISTS immutable_version BEFORE UPDATE ON versions BEGIN SELECT RAISE(ABORT,'immutable version'); END;
            CREATE TABLE IF NOT EXISTS approvals(order_id TEXT NOT NULL,n INT NOT NULL, PRIMARY KEY(order_id,n));
            CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, order_id TEXT NOT NULL,n INT NOT NULL, external TEXT UNIQUE, state TEXT NOT NULL, mode TEXT NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active ON attempts(order_id) WHERE state != 'canceled';
            CREATE TABLE IF NOT EXISTS briefs(order_id TEXT PRIMARY KEY,n INT NOT NULL,body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, status TEXT NOT NULL, at REAL NOT NULL);
            """)
        with self.tx() as c:
            columns = {r["name"] for r in c.execute("PRAGMA table_info(versions)")}
            # Prices on legacy rows are unknown, even when today's prices match the total.
            for column, sql_type in (("source", "TEXT"), ("card_unit", "INTEGER"), ("adaptation_unit", "INTEGER")):
                if column not in columns:
                    c.execute(f"ALTER TABLE versions ADD COLUMN {column} {sql_type}")
    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()
    def session(self):
        sid = uuid.uuid4().hex
        with self.tx() as c:
            c.execute("INSERT INTO sessions(id,created) VALUES(?,?)",(sid,time.time()))
        return sid
    def _session(self,c,owner):
        r=c.execute("SELECT * FROM sessions WHERE id=?",(owner,)).fetchone()
        if not r or time.time()-r["created"]>86400:
            raise RuleError("Сеанс истёк. Откройте новый сеанс.")
        return r
    def touch(self,owner):
        with self.tx() as c:
            r=self._session(c,owner)
            now=time.time()
            if r["actions"]>=60 or now-r["last"]<1:
                raise RuleError("Лимит: 60 действий за сеанс, интервал не менее секунды.")
            c.execute("UPDATE sessions SET actions=actions+1,last=? WHERE id=?",(now,owner))
    def cleanup(self):
        with self.tx() as c:
            expired=[r[0] for r in c.execute("SELECT id FROM sessions WHERE created<?",(time.time()-86400,))]
            for sid in expired:
                # Expiring UI access must not erase the local trail needed to
                # reconcile an unresolved payment in the contest test store.
                ids = [r[0] for r in c.execute("""
                    SELECT o.id FROM orders o
                    WHERE o.owner=? AND NOT EXISTS (
                        SELECT 1 FROM attempts a WHERE a.order_id=o.id
                        AND a.mode='live'
                        AND (a.state IN ('pending','unknown') OR o.review=1)
                    )
                """, (sid,))]
                for oid in ids:
                    for table in ("briefs","attempts","approvals","versions"):
                        c.execute(f"DELETE FROM {table} WHERE order_id=?",(oid,))
                    c.execute("DELETE FROM orders WHERE id=?",(oid,))
                c.execute(
                    "DELETE FROM sessions WHERE id=? AND NOT EXISTS (SELECT 1 FROM orders WHERE owner=?)",
                    (sid,sid),
                )
            c.execute("DELETE FROM events WHERE at<?",(time.time()-86400,))
    def _order(self,c,owner,profile,oid):
        self._session(c,owner)
        r=c.execute("SELECT * FROM orders WHERE id=? AND owner=? AND profile=?",(oid,owner,profile)).fetchone()
        if not r:
            raise RuleError("Заказ недоступен.")
        return r
    def save(self,owner,profile,source,card,adaptation,oid=None):
        if not isinstance(source,str) or not 1<=len(source)<=2000:
            raise RuleError("Введите от 1 до 2000 символов.")
        return self._save(owner,profile,source,card,adaptation,oid)

    def revise_quantities(self,owner,profile,oid,card,adaptation):
        if not oid:
            raise RuleError("Смета недоступна.")
        return self._save(owner,profile,None,card,adaptation,oid)

    def _save(self,owner,profile,source,card,adaptation,oid):
        quantities(card,adaptation)
        rates = unit_rates(profile)
        total = card * rates["card"] + adaptation * rates["adaptation"]
        with self.tx() as c:
            self._session(c,owner)
            if oid:
                o=self._order(c,owner,profile,oid)
                if o["review"] or c.execute("SELECT 1 FROM briefs WHERE order_id=?",(oid,)).fetchone():
                    raise RuleError("Заказ закрыт для правок.")
                if source is None:
                    previous = c.execute("SELECT * FROM versions WHERE order_id=? AND n=?",(oid,o["current"])).fetchone()
                    source = _version_source(o,previous)
                n=o["current"]+1
            else:
                if c.execute("SELECT count(*) FROM orders WHERE owner=?",(owner,)).fetchone()[0]>=10:
                    raise RuleError("Не более 10 заказов за сеанс.")
                oid=uuid.uuid4().hex
                c.execute("INSERT INTO orders(id,owner,profile,source) VALUES(?,?,?,?)",(oid,owner,profile,source))
                n=1
            c.execute(
                "INSERT INTO versions(order_id,n,card,adaptation,total,source,card_unit,adaptation_unit) VALUES(?,?,?,?,?,?,?,?)",
                (oid,n,card,adaptation,total,source,rates["card"],rates["adaptation"]),
            )
            c.execute("UPDATE orders SET current=? WHERE id=?",(n,oid))
        return oid
    def view(self,owner,profile,oid):
        with self.tx() as c:
            o=dict(self._order(c,owner,profile,oid))
            o["versions"]=[dict(r) for r in c.execute("SELECT * FROM versions WHERE order_id=? ORDER BY n",(oid,))]
            for version in o["versions"]:
                version["source"] = _version_source(o,version)
            o["source"] = o["versions"][-1]["source"]
            o["approved"]=bool(c.execute("SELECT 1 FROM approvals WHERE order_id=? AND n=?",(oid,o["current"])).fetchone())
            o["attempts"]=[dict(r) for r in c.execute("SELECT * FROM attempts WHERE order_id=? ORDER BY rowid",(oid,))]
            b=c.execute("SELECT n,body FROM briefs WHERE order_id=?",(oid,)).fetchone()
            o["brief"] = None
            if b:
                paid_version = next(v for v in o["versions"] if v["n"] == b["n"])
                # Stored pre-migration briefs may have borrowed the initial request.
                o["brief"] = _brief(paid_version,None) if paid_version["source"] is None else b["body"]
            return o
    def approve(self,owner,profile,oid,n,role):
        if role!="demo_seller":
            raise RuleError("Требуется роль демонстрационного продавца своего сеанса.")
        with self.tx() as c:
            o=self._order(c,owner,profile,oid)
            if o["current"]!=n or o["review"]:
                raise RuleError("Версия изменилась или нужна сверка.")
            c.execute("INSERT OR IGNORE INTO approvals VALUES(?,?)",(oid,n))
    def reserve(self,owner,profile,oid,n,confirmed,mode="fake"):
        if confirmed is not True:
            raise RuleError("Клиент должен подтвердить переход к тестовой оплате.")
        if mode not in ("fake","live"):
            raise RuleError("Неизвестный режим.")
        with self.tx() as c:
            o=self._order(c,owner,profile,oid)
            if o["review"] or o["current"]!=n or not c.execute("SELECT 1 FROM approvals WHERE order_id=? AND n=?",(oid,n)).fetchone():
                raise RuleError("Утвердите текущую версию.")
            if c.execute("SELECT count(*) FROM attempts WHERE order_id=?",(oid,)).fetchone()[0]>=3:
                raise RuleError("Лимит трёх попыток.")
            aid=uuid.uuid4().hex
            try:
                c.execute("INSERT INTO attempts VALUES(?,?,?,NULL,'unknown',?)",(aid,oid,n,mode))
            except sqlite3.IntegrityError:
                raise RuleError("Попытка уже есть. Проверьте оплату, не создавайте новую.") from None
            return aid
    def bind(self,owner,profile,oid,aid,external):
        try:
            uuid.UUID(external)
        except (ValueError,TypeError,AttributeError):
            raise RuleError("Неверный внешний идентификатор.") from None
        with self.tx() as c:
            self._order(c,owner,profile,oid)
            a=c.execute("SELECT * FROM attempts WHERE id=? AND order_id=?",(aid,oid)).fetchone()
            if not a or a["external"] not in (None,external):
                raise RuleError("Подмена попытки.")
            c.execute("UPDATE attempts SET external=? WHERE id=?",(external,aid))
    def reconcile(self,owner,profile,oid,aid,fact):
        with self.tx() as c:
            o=self._order(c,owner,profile,oid)
            a=c.execute("SELECT * FROM attempts WHERE id=? AND order_id=?",(aid,oid)).fetchone()
            if not a:
                raise RuleError("Попытка недоступна.")
            v=c.execute("SELECT * FROM versions WHERE order_id=? AND n=?",(oid,a["n"])).fetchone()
            valid=(a["external"] is not None and fact.get("id")==a["external"] and fact.get("test") is True
                and type(fact.get("kopecks")) is int and fact["kopecks"]==v["total"]
                and fact.get("currency")=="RUB" and fact.get("reference")==f"PF:{oid}:v{a['n']}"
                and fact.get("mode")==a["mode"])
            state=fact.get("status")
            if not valid or state not in ("pending","unknown","canceled","succeeded"):
                c.execute("UPDATE orders SET review=1 WHERE id=?",(oid,))
                c.execute("INSERT INTO events(status,at) VALUES('verification_failed',?)",(time.time(),))
                return "review"
            if a["state"] in ("canceled","succeeded") and state!=a["state"]:
                c.execute("UPDATE orders SET review=1 WHERE id=?",(oid,))
                return "review"
            c.execute("UPDATE attempts SET state=? WHERE id=?",(state,aid))
            if state=="succeeded":
                if a["n"]!=o["current"]:
                    c.execute("UPDATE orders SET review=1 WHERE id=?",(oid,))
                    state="review"
                elif not o["review"]:
                    body = _brief(v,_version_source(o,v))
                    c.execute("INSERT OR IGNORE INTO briefs VALUES(?,?,?)",(oid,a["n"],body))
            c.execute("INSERT INTO events(status,at) VALUES(?,?)",(state,time.time()))
            return state

    def list_ids(self,owner,profile):
        if profile not in PRICES:
            raise RuleError("Неизвестный прайс.")
        with self.tx() as c:
            self._session(c,owner)
            return [r[0] for r in c.execute("SELECT id FROM orders WHERE owner=? AND profile=? ORDER BY rowid DESC",(owner,profile))]
