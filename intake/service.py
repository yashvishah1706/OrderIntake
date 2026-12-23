import hashlib, json, time

import httpx
import psycopg
from psycopg.rows import dict_row

from .cloud import suggest
from .erp import Busy, Refused
from .extract import disagreements, extract
from .match import key, match
from .read import read_email, read_pdf

MIN_CONF = 0.60          # lowest OCR word confidence allowed for an unattended line
PRICE_TOLERANCE = 0.05


class Intake:
    def __init__(self, dsn, erp, sleep=time.sleep, archive=None, model=None):
        self.archive, self.model = archive, model          # model: (bedrock client, model id)
        self.db = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self.erp, self.sleep = erp, sleep

    def init(self):
        from pathlib import Path
        self.db.execute((Path(__file__).parent / "schema.sql").read_text())

    def catalog(self):
        return self.erp.parts()

    def _audit(self, actor, action, order_id, **detail):
        self.db.execute("insert into audit(actor,action,order_id,detail) values(%s,%s,%s,%s)",
                        (actor, action, order_id, json.dumps(detail)))

    def ingest(self, name: str, data: bytes):
        digest = hashlib.sha256(data).hexdigest()
        old = self.db.execute("select id from orders where doc_hash=%s", (digest,)).fetchone()
        if old:
            return old["id"]
        if name.lower().endswith(".eml"):
            source, messages = read_email(data)
        else:
            source, lines, again = read_pdf(data)
            messages = [lines]
        draft, catalog = extract(messages), self.catalog()
        if source == "fax":
            draft.problems += disagreements(draft, extract([again]))
        aliases = {r["alias"]: r["part"] for r in
                   self.db.execute("select alias, part from aliases where customer=%s", (draft.customer,))}
        reasons, rows = list(draft.problems), []
        known = self.erp.customers()
        if known is not None and draft.customer and draft.customer not in known:
            reasons.append("customer not in ERP")
        for n, line in enumerate(draft.lines, 1):
            part, how = match(line.item, catalog, aliases)
            rows.append((n, line.raw, line.item, part, line.qty, line.price, how))
            if how not in ("part number", "learned name"):
                reasons.append(f"line {n}: {how}")
            if line.conf < MIN_CONF:
                reasons.append(f"line {n}: hard to read")
            if not 0 < line.qty <= 10000:
                reasons.append(f"line {n}: unusual quantity")
            if part and line.price is not None and abs(line.price - catalog[part][1]) > PRICE_TOLERANCE * catalog[part][1]:
                reasons.append(f"line {n}: price differs from ERP")
        if self.archive:
            self.archive.put(digest, data)          # saved before the order exists, so none lacks its original
        unread = [p.split(": ", 1)[1] for p in draft.problems if p.startswith("unread ")]
        ideas = suggest(*self.model, unread) if self.model else []
        with self.db.transaction():
            if self.db.execute("select 1 from orders where customer=%s and po=%s and status<>'rejected'",
                               (draft.customer, draft.po)).fetchone():
                reasons.append("PO already received")
            oid = self.db.execute(
                "insert into orders(doc_hash,customer,po,source,status,reasons,suggestions) values(%s,%s,%s,%s,%s,%s,%s) returning id",
                (digest, draft.customer, draft.po, source, "review" if reasons else "ready", reasons, json.dumps(ideas))).fetchone()["id"]
            for row in rows:
                self.db.execute("insert into lines(order_id,n,raw,item,part,qty,price,how) values(%s,%s,%s,%s,%s,%s,%s,%s)",
                                (oid, *row))
            self._audit("intake", "read", oid, source=source, reasons=reasons)
        return oid

    def order(self, oid):
        o = self.db.execute("select * from orders where id=%s", (oid,)).fetchone()
        if not o:
            raise KeyError(oid)
        o["lines"] = self.db.execute("select n,raw,item,part,qty,price::float8 as price,how from lines where order_id=%s order by n", (oid,)).fetchall()
        return o

    def queue(self, status):
        return [self.order(r["id"]) for r in self.db.execute("select id from orders where status=%s order by id", (status,)).fetchall()]

    def approve(self, oid, actor, customer, po, lines):
        """A person's corrected version. Each corrected name is remembered for that customer."""
        catalog = self.catalog()
        if not (customer and po and lines):
            raise ValueError("customer, PO and at least one line are required")
        for l in lines:
            if l["part"] not in catalog or not isinstance(l["qty"], int) or l["qty"] <= 0:
                raise ValueError("every line needs a known part and a positive quantity")
        try:
            with self.db.transaction():
                if not self.db.execute("select 1 from orders where id=%s and status='review' for update", (oid,)).fetchone():
                    raise ValueError("order is not waiting for review")
                before = {l["n"]: l for l in self.order(oid)["lines"]}
                self.db.execute("delete from lines where order_id=%s", (oid,))
                for n, l in enumerate(lines, 1):
                    old = before.get(l.get("n"))
                    self.db.execute("insert into lines(order_id,n,raw,item,part,qty,price,how) values(%s,%s,%s,%s,%s,%s,%s,'reviewed')",
                                    (oid, n, old["raw"] if old else "added by reviewer", old and old["item"], l["part"], l["qty"], old and old["price"]))
                    if old and old["how"] in ("guess", "unknown"):
                        if old["item"]:
                            self.db.execute("insert into aliases values(%s,%s,%s) on conflict (customer,alias) do update set part=excluded.part",
                                            (customer, key(old["item"]), l["part"]))
                self.db.execute("update orders set status='ready', customer=%s, po=%s, reasons='{}' where id=%s", (customer, po, oid))
                self._audit(actor, "approve", oid, lines=lines)
        except psycopg.errors.UniqueViolation:
            raise ValueError("this PO is already in the ERP queue")

    def reject(self, oid, actor):
        if not self.db.execute("update orders set status='rejected' where id=%s and status='review' returning id", (oid,)).fetchone():
            raise ValueError("order is not waiting for review")
        self._audit(actor, "reject", oid)

    def post(self, attempts=5):
        """Sends ready orders. The same key on every retry means a lost reply cannot create a second order."""
        for o in self.queue("ready"):
            lines = [{"part": l["part"], "qty": l["qty"]} for l in o["lines"]]
            for i in range(attempts):
                try:
                    erp_id = self.erp.create_order(o["doc_hash"], o["customer"], o["po"], lines)
                    self.db.execute("update orders set status='posted', erp_id=%s, attempts=%s where id=%s", (erp_id, i + 1, o["id"]))
                    self._audit("intake", "posted", o["id"])
                    break
                except Refused as e:
                    self.db.execute("update orders set status='failed', attempts=%s where id=%s", (i + 1, o["id"]))
                    self._audit("intake", "refused", o["id"], why=str(e))
                    break
                except (Busy, httpx.TransportError):
                    self.sleep(0.05 * 2 ** i)
            # still 'ready' after all attempts: the next run tries again with the same key
