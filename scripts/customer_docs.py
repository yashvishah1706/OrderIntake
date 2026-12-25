"""Test agreements and terms for each customer, plus orders in several states, for the order assistant."""
import random
from docs import CUSTOMERS, nickname
from intake.erp_standin import PARTS

STATUSES = ["review", "ready", "posted", "posted", "rejected", "failed"]


def slug(c):
    return c.lower().replace(" ", "-")


def build(seed=5):
    rng, docs, prices, orders = random.Random(seed), [], [], []
    parts = list(PARTS)
    for ci, c in enumerate(CUSTOMERS):
        agreed = rng.sample(parts[:20], 12)
        paras = [f"Supply agreement between our company and {c}. Prices below are per unit."]
        for i, p in enumerate(agreed, 1):
            price = round(PARTS[p][1] * rng.uniform(0.80, 0.95), 2)
            paras.append(f"Item {i}: {nickname(c, p)}, part {p}, {PARTS[p][0]}, agreed unit price ${price:.2f} through June 30, 2027.")
            prices.append((c, p, f"{slug(c)}-agreement", price))
        docs.append((c, f"{slug(c)}-agreement", f"{c} supply agreement", "\n\n".join(paras)))
        lead, freight, ret, net = rng.choice([5, 7, 10, 12]), rng.choice([500, 750, 1000]), rng.choice([30, 45, 60]), rng.choice([30, 45])
        terms = [f"Delivery terms for {c}.",
                 f"Standard lead time is {lead} business days from order entry.",
                 f"Orders over ${freight} ship with free freight; smaller orders pay standard freight.",
                 f"Unused parts may be returned within {ret} days with a return authorization.",
                 f"Payment terms are net {net} days from invoice."]
        docs.append((c, f"{slug(c)}-terms", f"{c} delivery terms", "\n\n".join(terms)))
        for k in range(12):
            po = f"PO-{700000 + ci * 100 + k}"
            st = STATUSES[k % len(STATUSES)]
            lines = [(p, rng.randint(1, 400)) for p in rng.sample(parts, rng.randint(1, 4))]
            orders.append((c, po, st, f"SO-{ci * 100 + k + 1:05d}" if st == "posted" else None, lines))
    return docs, prices, orders


def load(db, seed=5):
    docs, prices, orders = build(seed)
    db.execute("delete from agreed_prices; delete from documents; delete from feedback; delete from aliases")
    db.execute("delete from orders where po like 'PO-7%%'")
    for d in docs:
        db.execute("insert into documents values(%s,%s,%s,%s)", d)
    for p in prices:
        db.execute("insert into agreed_prices values(%s,%s,%s,%s)", p)
    for c, po, st, so, lines in orders:
        oid = db.execute("insert into orders(doc_hash,customer,po,source,status,erp_id) values(%s,%s,%s,'pdf',%s,%s) returning id",
                         (f"test-{po}", c, po, st, so)).fetchone()["id"]
        for n, (p, q) in enumerate(lines, 1):
            db.execute("insert into lines(order_id,n,raw,item,part,qty,price,how) values(%s,%s,%s,%s,%s,%s,%s,'part number')",
                       (oid, n, f"{p} {q}", p, p, q, PARTS[p][1]))
    return docs, prices, orders
