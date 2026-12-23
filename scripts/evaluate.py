import json, os, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent)); sys.path.insert(0, str(Path(__file__).parent))
from fastapi.testclient import TestClient
from docs import batch, messy_batch, unfamiliar_batch
from intake.erp import RestERP
from intake.erp_standin import create_erp
from intake.service import Intake

DSN = os.environ.get("DATABASE_URL", "dbname=intake_eval")

def fresh(fail=0.0, lose=0.0):
    erp = create_erp(fail, lose)
    s = Intake(DSN, RestERP(TestClient(erp)), sleep=lambda _: None)
    s.db.execute("drop table if exists lines, orders, aliases, audit"); s.init()
    return s, erp

def same(order, truth):
    return (order["customer"], order["po"]) == (truth["customer"], truth["po"]) and \
        sorted((l["part"] or "", l["qty"]) for l in order["lines"]) == sorted((l["part"], l["qty"]) for l in truth["lines"])

def run(s, docs):
    out = {}
    for name, data, truth, kind in docs:
        o = s.order(s.ingest(name, data))
        k = out.setdefault(kind, {"docs": 0, "exact": 0, "auto": 0, "auto_wrong": 0})
        k["docs"] += 1; k["exact"] += same(o, truth); k["auto"] += o["status"] == "ready"
        k["auto_wrong"] += o["status"] == "ready" and not same(o, truth)
    return out

def total(r):
    return {k: sum(v[k] for v in r.values()) for k in ("docs", "exact", "auto", "auto_wrong")}

def fax_section(label, noise, seed):
    s, _ = fresh(); t = time.time(); r = run(s, batch(600, seed, noise=noise))
    return label, {"by_type": r, "total": total(r), "seconds": round(time.time() - t, 1)}

def messy_section(label, scan, seed, n):
    s, _ = fresh(); r = run(s, messy_batch(n, seed, scan=scan))
    return label, {"by_type": r, "total": total(r)}

def unfamiliar_section():
    s, _ = fresh()
    return "unfamiliar", total(run(s, unfamiliar_batch(200, 209)))

def learning_section():
    """Customers who use their own part names: before and after a person corrects each order once."""
    s, _ = fresh(); first = list(d for d in batch(450, 111, named_share=0.5, noise=0.005) if d[3] != "fax")
    before = total(run(s, first)); truth = {d[2]["po"]: d[2] for d in first}; reviewed = 0
    for o in s.queue("review"):
        t = truth.get(o["po"])
        if t and len(o["lines"]) == len(t["lines"]):
            s.approve(o["id"], "tester", t["customer"], t["po"], [{"n": l["n"], "part": x["part"], "qty": x["qty"]} for l, x in zip(o["lines"], t["lines"])])
            reviewed += 1
    later = [d for d in batch(450, 112, named_share=0.5, noise=0.005, start=1000) if d[3] != "fax"]
    return "learning", {"before": before, "orders_corrected": reviewed, "after": total(run(s, later))}

def fault_section():
    """ERP refusing and dropping replies."""
    s, erp = fresh(fail=0.2, lose=0.2)
    for name, data, _, kind in batch(900, 121):
        if kind != "fax": s.ingest(name, data)
    ready = len(s.queue("ready")); runs = 0
    while s.queue("ready") and runs < 20: s.post(); runs += 1
    pos = [o["po"] for o in erp.state.orders]
    return "erp_faults", {"ready": ready, "in_erp": len(pos), "duplicates": len(pos) - len(set(pos)), "send_attempts": erp.state.posts,
                          "left_unsent": len(s.queue("ready"))}

if __name__ == "__main__":
    part = sys.argv[1]
    key, value = {"clean": lambda: fax_section("clean_fax", 0.005, 107), "noisy": lambda: fax_section("noisy_fax", 0.04, 108),
                  "learning": learning_section, "unfamiliar": unfamiliar_section,
                  "messy": lambda: messy_section("messy_pdf", False, 207, 600), "messy_scan": lambda: messy_section("messy_scan", True, 208, 200), "faults": fault_section}[part]()
    Path(f"results_{key}.json").write_text(json.dumps(value)); print(key, json.dumps(value))
