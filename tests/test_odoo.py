"""Against a running Odoo 18. Skipped unless ODOO_PASSWORD is set."""
import os, random, sys, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent), str(Path(__file__).parent.parent / "scripts")]
pytestmark = pytest.mark.skipif(not os.environ.get("ODOO_PASSWORD"), reason="no Odoo")

from intake.erp import Busy, Refused
from intake.service import Intake
from seed_odoo import connect
from test_all import P1, P2, doc, row


class LosesReplies(httpx.Client):
    """Does the work, then drops the reply for a share of write calls."""
    def __init__(self, share, seed):
        super().__init__(base_url=os.environ.get("ERP_URL", "http://127.0.0.1:8069"), timeout=60)
        self.share, self.rng, self.lost = share, random.Random(seed), 0

    def post(self, url, **kw):
        r = super().post(url, **kw)
        args = kw["json"]["params"]["args"]
        if len(args) > 4 and args[4] in ("load", "action_confirm") and self.rng.random() < self.share:
            self.lost += 1
            raise httpx.ReadTimeout("reply lost")
        return r


def orders_with(odoo, po):
    return odoo.call("sale.order", "search_read", [["client_order_ref", "=", po]], fields=["state", "order_line"])


def fresh(erp):
    s = Intake("dbname=intake_test", erp, sleep=lambda _: None)
    s.db.execute("drop table if exists lines, orders, aliases, audit")
    s.init()
    return s


def new_po():
    return f"PO-{random.randrange(10**8, 10**9)}"


def test_order_reaches_odoo_confirmed_with_its_lines():
    s, po = fresh(connect()), new_po()
    oid = s.ingest("a.pdf", doc(row(P1, 7), row(P2, 3), po=po))
    s.post()
    assert s.order(oid)["status"] == "posted" and s.order(oid)["erp_id"].startswith("S")
    [o] = orders_with(s.erp, po)
    lines = s.erp.call("sale.order.line", "read", o["order_line"], fields=["product_uom_qty"])
    assert o["state"] == "sale" and sorted(l["product_uom_qty"] for l in lines) == [3, 7]


def test_lost_replies_never_make_a_second_order():
    http = LosesReplies(0.5, 5)
    s = fresh(connect(http))
    pos = [new_po() for _ in range(40)]
    for po in pos:
        s.ingest("a.pdf", doc(row(P1), po=po))
    for _ in range(10):
        s.post()
    assert http.lost > 10 and not s.queue("ready")
    check = connect()
    assert [len(orders_with(check, po)) for po in pos] == [1] * 40
    assert all(orders_with(check, po)[0]["state"] == "sale" for po in pos)


def test_two_senders_at_once_make_one_order():
    for _ in range(10):
        key, po = uuid.uuid4().hex, new_po()

        def send(_):
            odoo = connect()
            for _ in range(5):
                try:
                    return odoo.create_order(key, "Prairie Pumps", po, [{"part": P1, "qty": 1}])
                except (Busy, Refused):
                    pass

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(send, range(4)))
        assert len(orders_with(connect(), po)) == 1


def test_unknown_customer_waits_for_a_person():
    s = fresh(connect())
    o = s.order(s.ingest("a.pdf", doc(row(P1), customer="Nobody Ltd", po=new_po())))
    assert o["status"] == "review" and "customer not in ERP" in o["reasons"]


def test_odoo_refuses_unknown_parts():
    with pytest.raises(Refused):
        connect().create_order(uuid.uuid4().hex, "Prairie Pumps", new_po(), [{"part": "NO-0000", "qty": 1}])
