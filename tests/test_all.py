import io, random, sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from docs import batch, fax, order, pdf, thread
from intake.api import create_app
from intake.erp import RestERP
from intake.erp_standin import PARTS, create_erp
from intake.extract import Draft, Line, disagreements, extract
from intake.match import match
from intake.read import clean, read_email
from intake.service import Intake

CATALOG = {p: (d, c) for p, (d, c) in PARTS.items()}
P1, P2 = list(PARTS)[0], list(PARTS)[1]


def doc(*lines, customer="Prairie Pumps", po="PO-200001"):
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b)
    for i, t in enumerate([f"Customer: {customer}", f"Purchase Order: {po}", *lines]):
        c.drawString(60, 760 - i * 20, t)
    c.save()
    return b.getvalue()


def row(part, qty=10, price=None, item=None):
    return f"1. {item or part + ' ' + PARTS[part][0]}  {qty}  ${PARTS[part][1] if price is None else price:.2f}"


def make(fail=0.0, lose=0.0, seed=1):
    erp = create_erp(fail, lose, seed)
    s = Intake("dbname=intake_test", RestERP(TestClient(erp)), sleep=lambda _: None)
    s.db.execute("drop table if exists lines, orders, aliases, audit, feedback, agreed_prices, documents")
    s.init()
    return s, erp


def status(s, data, name="a.pdf"):
    o = s.order(s.ingest(name, data))
    return o["status"], o["reasons"]


def test_clean_order_is_ready_and_posts_once():
    s, erp = make()
    oid = s.ingest("a.pdf", doc(row(P1, 25)))
    assert s.order(oid)["status"] == "ready"
    s.post(); s.post()
    assert s.order(oid)["status"] == "posted" and len(erp.state.orders) == 1
    assert erp.state.orders[0]["lines"] == [{"part": P1, "qty": 25}]


def test_same_file_twice_is_one_order():
    s, _ = make()
    data = doc(row(P1))
    assert s.ingest("a.pdf", data) == s.ingest("copy.pdf", data)


def test_same_po_in_a_different_file_waits_for_a_person():
    s, _ = make()
    s.ingest("a.pdf", doc(row(P1, 1)))
    assert status(s, doc(row(P1, 2)))[1] == ["PO already received"]


@pytest.mark.parametrize("line,reason", [
    (lambda: row(P1, price=PARTS[P1][1] * 1.5), "line 1: price differs from ERP"),
    (lambda: row(P1, qty=20000), "line 1: unusual quantity"),
    (lambda: row(P1, item="widget thing"), "line 1: unknown"),
])
def test_doubtful_lines_wait(line, reason):
    s, erp = make()
    st, reasons = status(s, doc(line()))
    s.post()
    assert st == "review" and reason in reasons and not erp.state.orders


def test_a_guessed_part_is_never_sent_unattended():
    s, _ = make()
    assert status(s, doc(row(P1, item=PARTS[P1][0])))[1] == ["line 1: guess"]


def test_a_line_with_numbers_is_never_dropped_silently():
    s, _ = make()
    st, reasons = status(s, doc(row(P1), "XX-9999 mystery part 40 boxes"))
    assert st == "review" and reasons == ["unread line: XX-9999 mystery part 40 boxes"]


def test_missing_header_fields_wait():
    d = extract([[(row(P1), 1.0)]])
    assert d.problems == ["customer not found", "PO number not found"]


def test_low_confidence_line_waits(monkeypatch):
    s, _ = make()
    import intake.service as service
    good = [("Customer: A", 1.0), ("PO # PO-200009", 1.0), (row(P1), 0.3)]
    monkeypatch.setattr(service, "read_pdf", lambda data: ("fax", good, good))
    assert status(s, b"x")[1] == ["line 1: hard to read"]


def test_two_readings_that_differ_wait(monkeypatch):
    s, _ = make()
    import intake.service as service
    head = [("Customer: A", 1.0), ("PO # PO-200010", 1.0)]
    monkeypatch.setattr(service, "read_pdf", lambda data: ("fax", head + [(row(P1, 80), 1.0)], head + [(row(P1, 30), 1.0)]))
    assert status(s, b"x")[1] == ["two readings differ: order lines"]


def test_disagreements_names_each_field():
    a = Draft("A", "PO-1", [Line("x", 1, 1.0, 1, "")])
    b = Draft("B", "PO-2", [Line("x", 1, 2.0, 1, "")])
    assert len(disagreements(a, b)) == 3 and disagreements(a, a) == []


def email_bytes(follow):
    from email.message import EmailMessage
    m = EmailMessage()
    first = f"Customer: A\nPO # PO-200002\n{row(P1, 10)}\n{row(P2, 20)}"
    m.set_content(first + "\n----- Next message -----\n" + follow)
    return m.as_bytes()


def lines_of(follow):
    d = extract(read_email(email_bytes(follow))[1])
    return [(l.item.split()[0], l.qty) for l in d.lines], d.problems


def test_follow_up_email_changes_and_cancels():
    assert lines_of(f"Please change {P1} to 75.")[0] == [(P1, 75), (P2, 20)]
    assert lines_of(f"Please cancel {P2}.")[0] == [(P1, 10)]


def test_quoted_history_is_not_read_twice():
    assert lines_of(f"> {row(P1, 10)}\nThanks")[0] == [(P1, 10), (P2, 20)]


@pytest.mark.parametrize("follow", ["Actually hold the first item.", "Please change the blue ones to 5.", "Cancel ZZ-1."])
def test_unclear_follow_up_waits(follow):
    assert lines_of(follow)[1]


def test_ocr_cleanup():
    assert clean("_ 3. S$0-1044 screw 245 $2.20- ;") == "3. SO-1044 screw 245 $2.20"
    assert clean("0R--1094 o-ring 498 ea @ 3.95 |") == "OR-1094 o-ring 498 ea @ 3.95"


def test_matching_rules():
    assert match(f"{P1.lower()} bolt", CATALOG, {}) == (P1, "part number")
    assert match(f"{P1} {P2}", CATALOG, {}) == (None, "two part numbers")
    assert match("my bolt", CATALOG, {"mybolt": P2}) == (P2, "learned name")
    assert match(PARTS[P1][0], CATALOG, {}) == (P1, "guess")
    assert match("zzzz", CATALOG, {}) == (None, "unknown")


def test_review_teaches_the_name_for_that_customer_only():
    s, erp = make()
    line = row(P1, item="BIG BOLT PR")
    oid = s.ingest("a.pdf", doc(line))
    s.approve(oid, "ann", "Prairie Pumps", "PO-200001", [{"n": 1, "part": P1, "qty": 10}])
    assert status(s, doc(line, po="PO-200003"))[0] == "ready"
    assert status(s, doc(line, customer="Someone Else", po="PO-200004"))[0] == "review"


@pytest.mark.parametrize("lines", [[], [{"part": "NO-0000", "qty": 1}], [{"part": P1, "qty": 0}]])
def test_bad_approvals_are_refused(lines):
    s, _ = make()
    oid = s.ingest("a.pdf", doc(row(P1, item="mystery")))
    with pytest.raises(ValueError):
        s.approve(oid, "ann", "A", "PO-1", lines)


def test_only_waiting_orders_can_be_approved_or_rejected():
    s, _ = make()
    oid = s.ingest("a.pdf", doc(row(P1)))
    with pytest.raises(ValueError):
        s.approve(oid, "ann", "A", "PO-1", [{"part": P1, "qty": 1}])
    with pytest.raises(ValueError):
        s.reject(oid, "ann")


def test_approving_a_duplicate_po_is_refused():
    s, _ = make()
    s.ingest("a.pdf", doc(row(P1, 1)))
    second = s.ingest("b.pdf", doc(row(P1, 2)))
    with pytest.raises(ValueError, match="already"):
        s.approve(second, "ann", "Prairie Pumps", "PO-200001", [{"part": P1, "qty": 2}])
    assert s.order(second)["status"] == "review"


def test_lost_reply_does_not_make_a_second_order():
    s, erp = make(lose=1.0)
    oid = s.ingest("a.pdf", doc(row(P1)))
    s.post(attempts=3)
    assert s.order(oid)["status"] == "ready" and len(erp.state.orders) == 1 and erp.state.posts == 3


def test_refused_order_is_marked_failed():
    s, _ = make()
    oid = s.ingest("a.pdf", doc(row(P1)))
    s.db.execute("update lines set part='NO-0000'")
    s.post()
    assert s.order(oid)["status"] == "failed"


def test_connection_error_is_retried():
    s, erp = make()
    oid = s.ingest("a.pdf", doc(row(P1)))
    real, calls = s.erp.http.post, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("down")
        return real(*a, **k)

    s.erp.http.post = flaky
    s.post()
    assert s.order(oid)["status"] == "posted" and len(calls) == 3


def test_every_action_is_audited():
    s, _ = make()
    oid = s.ingest("a.pdf", doc(row(P1, item="mystery")))
    s.reject(oid, "ann")
    assert [(r["actor"], r["action"]) for r in s.db.execute("select actor,action from audit order by id")] == [("intake", "read"), ("ann", "reject")]


def test_api_sign_in_upload_review():
    s, erp = make()
    c = TestClient(create_app(s, "secret"))
    h = {"Authorization": "Bearer secret"}
    assert c.get("/orders").status_code == 401
    assert c.get("/orders", headers={"Authorization": "Bearer no"}).status_code == 401
    assert c.post("/documents?name=a.pdf", content=b"junk", headers=h).status_code == 422
    assert c.post("/documents?name=a.pdf", content=b"", headers=h).status_code == 413
    o = c.post("/documents?name=a.pdf", content=doc(row(P1, item="mystery")), headers=h).json()
    assert o["status"] == "review"
    bad = {"customer": "A", "po": "PO-1", "lines": [{"part": "NO", "qty": 1}]}
    assert c.post(f"/orders/{o['id']}/approve", json=bad, headers=h).status_code == 409
    good = {"customer": "A", "po": "PO-1", "lines": [{"n": 1, "part": P1, "qty": 4}]}
    assert c.post(f"/orders/{o['id']}/approve", json=good, headers=h).json()["status"] == "posted"
    assert len(erp.state.orders) == 1


def test_scanned_fax_is_read():
    s, _ = make()
    rng = random.Random(1)
    o = {"customer": "Prairie Pumps", "po": "PO-300001", "lines": [{"part": P1, "qty": 45, "price": PARTS[P1][1], "item": f"{P1} {PARTS[P1][0]}"}]}
    got = s.order(s.ingest("a.pdf", fax(o, 0, rng, 0.0)))
    assert (got["source"], got["po"], got["lines"][0]["part"], got["lines"][0]["qty"]) == ("fax", "PO-300001", P1, 45)


def test_originals_are_kept_encrypted_and_served_only_when_signed_in():
    import boto3
    from moto import mock_aws
    from intake.cloud import Archive
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="docs")
        key_id = boto3.client("kms", region_name="us-east-1").create_key()["KeyMetadata"]["KeyId"]
        s, _ = make()
        s.archive = Archive(s3, "docs", kms_key=key_id)
        data = doc(row(P1))
        oid = s.ingest("a.pdf", data)
        key = "originals/" + s.order(oid)["doc_hash"]
        head = s3.head_object(Bucket="docs", Key=key)
        assert head["ServerSideEncryption"] == "aws:kms" and key_id in head["SSEKMSKeyId"]
        c = TestClient(create_app(s, "secret"))
        assert c.get(f"/orders/{oid}/original").status_code == 401
        assert c.get(f"/orders/{oid}/original", headers={"Authorization": "Bearer secret"}).content == data


def stub_bedrock(text):
    import boto3
    from botocore.stub import Stubber
    client = boto3.client("bedrock-runtime", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test")
    stub = Stubber(client)
    stub.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": "end_turn",
                                   "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}, "metrics": {"latencyMs": 1}})
    stub.activate()
    return client


@pytest.mark.parametrize("reply,want", [('[{"item": "mystery part", "qty": 40}]', [{"item": "mystery part", "qty": 40}]), ("sure!", [])])
def test_model_suggestions_never_skip_review(reply, want):
    s, erp = make()
    s.model = (stub_bedrock(reply), "test-model")
    o = s.order(s.ingest("a.pdf", doc(row(P1), "XX-9999 mystery part 40 boxes")))
    s.post()
    assert o["status"] == "review" and o["suggestions"] == want and len(o["lines"]) == 1 and not erp.state.orders


def read(*rows):
    return extract([[(t, 1.0) for t in ("Sold To: Prairie Pumps", "Order No: PO-400001", *rows)]])


@pytest.mark.parametrize("title,line", [
    ("Qty Part No Description Unit Price Amount", "1,200 AB-1000 hex bolt M6 zinc 0.50 600.00"),
    ("Part No Description Unit Price Qty Amount", "AB-1000 hex bolt M6 zinc 0.50 1,200 600.00"),
    ("Line Part Description Qty Price Amount", "3 AB-1000 hex bolt M6 zinc 1200 $0.50 $600.00"),
    ("Item Description Qty Unit Price", "AB-1000 hex bolt M6 zinc 1200 ea @ 0.50"),
])
def test_columns_are_read_in_the_title_order(title, line):
    d = read(title, line)
    assert not d.problems and [(l.item, l.qty, l.price) for l in d.lines] == [("AB-1000 hex bolt M6 zinc", 1200, 0.5)]


def test_amount_and_total_must_add_up():
    title = "Part Description Qty Price Amount"
    assert read(title, "AB-1000 bolt 10 0.50 6.00").problems == ["line amount does not add up: AB-1000 bolt 10 0.50 6.00"]
    assert read(title, "AB-1000 bolt 10 0.50 5.00", "Total: $7.00").problems == ["lines do not add up to the order total"]
    assert read(title, "AB-1000 bolt 10 0.50 5.00", "Subtotal: $5.00", "Total: $5.00").problems == []


def test_letterhead_numbers_are_ignored_but_other_numbers_are_not():
    head = ["42 Industrial Drive", "Dubuque, IA 52001", "Phone: (563) 555-0101", "Order Date: 12/3/2026", "Terms: Net 30", "Page 1 of 2"]
    assert read(*head, row(P1)).problems == []
    assert read("Add 40 more next week", row(P1)).problems == ["unread line: Add 40 more next week"]


def test_table_borders_are_erased_but_letters_stay():
    from PIL import Image, ImageDraw
    from intake.read import erase_ruling
    img = Image.new("L", (300, 100), 255)
    d = ImageDraw.Draw(img)
    d.line((10, 20, 290, 20), fill=0, width=2)
    d.line((50, 30, 50, 90), fill=0, width=2)
    d.rectangle((100, 50, 110, 65), fill=0)
    out = erase_ruling(img)
    assert (out.getpixel((150, 20)), out.getpixel((50, 60)), out.getpixel((105, 58))) == (255, 255, 0)


def test_messy_layouts_are_read_and_unfamiliar_ones_wait():
    from docs import messy_batch, unfamiliar_batch
    s, _ = make()
    for name, data, truth, _ in messy_batch(4, 3):
        o = s.order(s.ingest(name, data))
        assert o["status"] == "ready" and sorted((l["part"], l["qty"]) for l in o["lines"]) == sorted((l["part"], l["qty"]) for l in truth["lines"])
    s, _ = make()
    for name, data, _, _ in unfamiliar_batch(4, 3):
        assert s.order(s.ingest(name, data))["status"] == "review"


def test_a_row_with_an_extra_price_is_not_guessed():
    line = "AB-1000 bolt 10 0.50 1.00 5.00"
    assert read("Part Description Qty Price Amount", line).problems == ["unread line: " + line, "no order lines found"]
