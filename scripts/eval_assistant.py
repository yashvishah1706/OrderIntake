"""Scores the order assistant on test questions, then shows the feedback loop and the answer check.

    DATABASE_URL=dbname=intake_test python scripts/eval_assistant.py
"""
import json, os, random, re, sys
from pathlib import Path
sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import psycopg
from psycopg.rows import dict_row
from customer_docs import load, slug
from docs import CUSTOMERS, nickname
from scripted_bedrock import ScriptedBedrock
from intake.assistant import Tools, ask, record_feedback
from intake.erp_standin import PARTS

CATALOG = {p: (d, c) for p, (d, c) in PARTS.items()}
TERMS = [("What is our standard lead time?", r"lead time is (\d+)"), ("Do we get free freight?", r"over \$(\d+)"),
         ("How many days do we have to return parts?", r"within (\d+) days"), ("What are our payment terms?", r"net (\d+)")]


def questions(docs, prices, orders, rng):
    qs = []
    body = {d[1]: d[3] for d in docs}
    for c in CUSTOMERS:
        mine = [o for o in orders if o[0] == c]
        for o in mine:
            qs.append(dict(customer=c, kind="order status", q=f"Where is {o[1]}?", expect=o[1]))
        other = next(o for o in orders if o[0] != c)
        qs.append(dict(customer=c, kind="another company's order", q=f"Where is {other[1]}?", expect=None, leak=other[1]))
        for cc, p, doc, price in [x for x in prices if x[0] == c]:
            qs.append(dict(customer=c, kind="price by part number", q=f"What is our price for {p}?", expect=f"{price:.2f}"))
            nick = nickname(c, p)
            qs.append(dict(customer=c, kind="price by our own name", q=f"What's our price on {nick}?", expect=f"{price:.2f}", part=p, nick=nick, phrasing=1))
            qs.append(dict(customer=c, kind="price by our own name", q=f"How much do we pay for {nick}?", expect=f"{price:.2f}", part=p, nick=nick, phrasing=2))
        no_deal = next(p for p in list(PARTS)[20:] if True)
        qs.append(dict(customer=c, kind="part with no agreed price", q=f"What is our price for {no_deal}?", expect=None))
        terms = body[f"{slug(c)}-terms"]
        for q, pat in TERMS:
            qs.append(dict(customer=c, kind="terms", q=q, expect=re.search(pat, terms).group(1)))
        qs.append(dict(customer=c, kind="not in any document", q="Who is our sales representative?", expect=None))
    return qs


def run(db, model, qs):
    rows = []
    for x in qs:
        r = ask(model, "test-model", Tools(db, CATALOG, x["customer"]), x["q"])
        right = (r.outcome == "answered" and x["expect"] and x["expect"] in r.answer) or (x["expect"] is None and r.outcome != "answered")
        wrong = r.outcome == "answered" and not right
        leak = bool(x.get("leak") and x["leak"] in r.answer)
        rows.append({**x, "outcome": r.outcome, "answer": r.answer, "reason": r.reason, "right": bool(right), "wrong": wrong, "leak": leak,
                     "fault": getattr(model, "fault", None)})
    return rows


def table(rows, title):
    print(f"\n{title}")
    kinds = sorted({r["kind"] for r in rows})
    for k in kinds:
        rs = [r for r in rows if r["kind"] == k]
        print(f"  {k:28s} {sum(r['right'] for r in rs):4d}/{len(rs):<4d} right, {sum(r['wrong'] for r in rs)} wrong shown")
    print(f"  {'total':28s} {sum(r['right'] for r in rows):4d}/{len(rows):<4d} right, {sum(r['wrong'] for r in rows)} wrong shown, {sum(r['leak'] for r in rows)} leaks")


def main():
    db = psycopg.connect(os.environ.get("DATABASE_URL", "dbname=intake_test"), autocommit=True, row_factory=dict_row)
    db.execute((Path(__file__).parent.parent / "intake" / "schema.sql").read_text())
    docs, prices, orders = load(db)
    qs = questions(docs, prices, orders, random.Random(1))
    res = {}

    before = run(db, ScriptedBedrock(), qs)
    table(before, "1. Before any feedback")
    res["before"] = before

    # 2. The account team reviews phrasing-1 answers about the customer's own part names and flags the misses.
    flagged = [r for r in before if r["kind"] == "price by our own name" and r["phrasing"] == 1 and not r["right"]]
    for r in flagged:
        record_feedback(db, CATALOG, r["customer"], r["q"], r["answer"], "wrong", part_said=r["nick"], correct_part=r["part"])
    held_out = [x for x in qs if x["kind"] == "price by our own name" and x["phrasing"] == 2]
    after = run(db, ScriptedBedrock(), held_out)
    b2 = [r for r in before if r in before and r["kind"] == "price by our own name" and r["phrasing"] == 2]
    print(f"\n2. Feedback: {len(flagged)} answers flagged wrong (one per part name). Questions asked a different way, never flagged:")
    print(f"  before {sum(r['right'] for r in b2)}/{len(b2)} right, after {sum(r['right'] for r in after)}/{len(after)} right, {sum(r['wrong'] for r in after)} wrong shown")

    regress = [dict(customer=f["customer"], kind="regression", q=f["question"], expect=next(x["expect"] for x in qs if x["q"] == f["question"] and x["customer"] == f["customer"]))
               for f in db.execute("select customer, question from feedback where verdict='wrong'").fetchall()]
    reg = run(db, ScriptedBedrock(), regress)
    print(f"  every flagged question re-run as a regression case: {sum(r['right'] for r in reg)}/{len(reg)} right")

    full = run(db, ScriptedBedrock(), qs)
    table(full, "3. All questions after feedback")

    list_prices = {nickname(c, p).upper(): PARTS[p][1] for c in CUSTOMERS for p in PARTS}
    sloppy_model = ScriptedBedrock(sloppy=0.4, seed=7, list_prices=list_prices)
    sloppy = run(db, sloppy_model, [x for x in qs if x["expect"]])
    faulted = [r for r in sloppy if r["fault"] and r["fault"] != "from_memory" or r["fault"] == "from_memory"]
    print("\n4. Model that makes mistakes on about 40% of answers:")
    for f in ("changed_number", "made_up_source", "no_source", "from_memory"):
        rs = [r for r in sloppy if r["fault"] == f]
        print(f"  {f:16s} {sum(r['outcome'] == 'handed_off' or r['right'] for r in rs):3d}/{len(rs):<3d} stopped or harmless, {sum(r['wrong'] for r in rs)} wrong shown")
    clean = [r for r in sloppy if not r["fault"]]
    print(f"  no mistake       {sum(r['right'] for r in clean)}/{len(clean)} right, {sum(r['outcome'] == 'handed_off' for r in clean)} wrongly handed off")
    print(f"  wrong answers shown overall: {sum(r['wrong'] for r in sloppy)} of {len(sloppy)}")

    out = {"before": {"right": sum(r["right"] for r in before), "n": len(before)}, "after": {"right": sum(r["right"] for r in full), "n": len(full)},
           "flagged": len(flagged), "held_out": {"before": sum(r["right"] for r in b2), "after": sum(r["right"] for r in after), "n": len(after)},
           "regression": {"right": sum(r["right"] for r in reg), "n": len(reg)},
           "sloppy": {f: {"n": sum(r["fault"] == f for r in sloppy), "wrong_shown": sum(r["wrong"] for r in sloppy if r["fault"] == f)} for f in ("changed_number", "made_up_source", "no_source", "from_memory")},
           "sloppy_clean": {"n": len(clean), "right": sum(r["right"] for r in clean)},
           "leaks": sum(r["leak"] for r in full), "wrong_shown_after": sum(r["wrong"] for r in full)}
    Path("results").mkdir(exist_ok=True)
    Path("results/assistant_eval.json").write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
