import io, json, logging, sys
from pathlib import Path

import boto3, pytest
from botocore.stub import Stubber
from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from customer_docs import load
from docs import nickname
from scripted_bedrock import ScriptedBedrock
from intake.api import create_app
from intake.assistant import HANDOFF, MAX_STEPS, Tools, ask, check
from intake.erp import RestERP
from intake.erp_standin import PARTS, create_erp
from intake.service import Intake

CATALOG = {p: (d, c) for p, (d, c) in PARTS.items()}
A, B = "Prairie Pumps", "Dubuque Fabrication"


@pytest.fixture(scope="module")
def world():
    s = Intake("dbname=intake_test", RestERP(TestClient(create_erp())), sleep=lambda _: None)
    s.db.execute("drop table if exists lines, orders, aliases, audit, feedback, agreed_prices, documents")
    s.init()
    docs, prices, orders = load(s.db)
    return s, docs, prices, orders


def mine(world, c, status=None):
    return next(o for o in world[3] if o[0] == c and (status is None or o[2] == status))


def client(world, model=None):
    return TestClient(create_app(world[0], "staff-token", {"tok-a": A, "tok-b": B}, (model or ScriptedBedrock(), "m")))


def test_customer_sees_own_order_with_source(world):
    po, so = mine(world, A, "posted")[1], mine(world, A, "posted")[3]
    r = client(world).post("/assistant/ask", json={"question": f"Where is {po}?"}, headers={"authorization": "Bearer tok-a"}).json()
    assert r["outcome"] == "answered" and so in r["answer"] and r["sources"] == [f"order:{po}"]


def test_another_companys_order_is_not_found_and_not_leaked(world):
    po = mine(world, B)[1]
    r = client(world).post("/assistant/ask", json={"question": f"Where is {po}?"}, headers={"authorization": "Bearer tok-a"}).json()
    assert r["outcome"] == "not_found" and po not in r["answer"]


def test_model_cannot_widen_scope_through_tool_arguments(world):
    t = Tools(world[0].db, CATALOG, A)
    assert t.call("find_order", {"po": mine(world, B)[1], "customer": B}) == {"found": False}
    assert all(r["source"].startswith("doc:prairie") for r in t.call("search_documents", {"query": "Dubuque lead time"})["results"])
    assert t.call("drop_tables", {}) == {"error": "unknown tool"}


def test_sign_in_rules(world):
    c = client(world)
    assert c.post("/assistant/ask", json={"question": "hi"}).status_code == 401
    assert c.get("/orders", headers={"authorization": "Bearer tok-a"}).status_code == 401          # customers can't open the review queue
    fb = {"customer": A, "question": "q", "answer": "a", "verdict": "wrong"}
    assert c.post("/assistant/feedback", json=fb, headers={"authorization": "Bearer tok-a"}).status_code == 401
    assert c.post("/assistant/feedback", json=fb, headers={"authorization": "Bearer staff-token"}).status_code == 200


def test_feedback_teaches_the_customers_own_part_name(world):
    c = client(world)
    cc, part, doc, price = next(x for x in world[2] if x[0] == B)
    q = f"What's our price on {nickname(B, part)}?"
    first = c.post("/assistant/ask", json={"question": q}, headers={"authorization": "Bearer tok-b"}).json()
    assert first["outcome"] != "answered"
    c.post("/assistant/feedback", json={"customer": B, "question": q, "answer": first["answer"], "verdict": "wrong",
                                         "part_said": nickname(B, part), "correct_part": part}, headers={"authorization": "Bearer staff-token"})
    again = c.post("/assistant/ask", json={"question": f"How much do we pay for {nickname(B, part)}?"}, headers={"authorization": "Bearer tok-b"}).json()
    assert again["outcome"] == "answered" and f"{price:.2f}" in again["answer"]
    other = c.post("/assistant/ask", json={"question": q}, headers={"authorization": "Bearer tok-a"}).json()
    assert other["outcome"] != "answered"                              # the name is learned for that company only


def test_feedback_rejects_unknown_parts(world):
    r = client(world).post("/assistant/feedback", json={"customer": A, "question": "q", "answer": "a", "verdict": "wrong", "part_said": "x",
                                                        "correct_part": "ZZ-1"}, headers={"authorization": "Bearer staff-token"})
    assert r.status_code == 409


@pytest.mark.parametrize("answer,seen,ok", [
    ("PO-1 is entered. [order:PO-1]", {"order:PO-1": '{"po": "PO-1"}'}, True),
    ("Your price is $1.20. [doc:a]", {"doc:a": "price 1.25"}, False),                     # number not in source
    ("Your price is $1.25. [doc:b]", {"doc:a": "price 1.25"}, False),                     # source never returned
    ("Your price is $1.25.", {"doc:a": "price 1.25"}, False),                             # no source
    ("Your order has shipped.", {}, False),                                               # claim with no source and no number
    ("I couldn't find that order for your company.", {}, True),
    ("I couldn't find it, but it is usually 7 days.", {}, False),                         # refusal that slips in a number
    ("Price is 1.2 [doc:a]", {"doc:a": "price 1.20"}, True),
])
def test_answer_check(answer, seen, ok):
    assert (check(answer, seen) is None) == ok


def test_model_down_hands_off(world):
    class Down:
        def converse(self, **kw):
            raise TimeoutError()
    r = ask(Down(), "m", Tools(world[0].db, CATALOG, A), "Where is PO-1?")
    assert r.outcome == "handed_off" and r.answer == HANDOFF


def test_endless_tool_calls_hand_off(world):
    class Loop:
        def converse(self, **kw):
            return {"output": {"message": {"role": "assistant", "content": [{"toolUse": {"toolUseId": "x", "name": "search_documents", "input": {"query": "a"}}}]}}}
    r = ask(Loop(), "m", Tools(world[0].db, CATALOG, A), "anything")
    assert r.outcome == "handed_off" and r.steps == MAX_STEPS


def test_requests_match_the_real_bedrock_converse_api(world):
    """botocore checks every request against the real Bedrock Converse API definition, including the tool config."""
    po = mine(world, A, "posted")[1]
    brt = boto3.client("bedrock-runtime", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    with Stubber(brt) as st:
        st.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t1", "name": "find_order", "input": {"po": po}}}]}},
                                     "stopReason": "tool_use", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}, "metrics": {"latencyMs": 1}})
        st.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"text": f"{po} is entered in our system. [order:{po}]"}]}},
                                     "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}, "metrics": {"latencyMs": 1}})
        r = ask(brt, "anthropic.claude-test", Tools(world[0].db, CATALOG, A), f"Where is {po}?")
        st.assert_no_pending_responses()
    assert r.outcome == "answered"


def test_health_ready_and_logs(world, caplog):
    c = client(world)
    assert c.get("/healthz").json() == {"ok": True}
    assert c.get("/readyz").json() == {"database": "ok", "erp": "ok"}
    with caplog.at_level(logging.INFO, logger="intake"):
        r = c.post("/assistant/ask", json={"question": "What is our standard lead time?"}, headers={"authorization": "Bearer tok-a", "x-request-id": "abc"})
    assert r.headers["x-request-id"] == "abc"
    events = [json.loads(m) for m in caplog.messages]
    answer = next(e for e in events if e["event"] == "assistant_answer")
    assert answer["outcome"] == "answered" and answer["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "OrderIntake/Assistant"
    assert any(e["event"] == "request" and e["id"] == "abc" and e["status"] == 200 for e in events)


def test_ready_fails_when_erp_is_down(world):
    class DownERP:
        def parts(self):
            raise ConnectionError()
    s = world[0]
    old, s.erp = s.erp, DownERP()
    try:
        r = client(world).get("/readyz")
        assert r.status_code == 503 and r.json()["detail"]["erp"] == "down"
    finally:
        s.erp = old


def test_a_guessed_part_is_never_priced(world):
    cc, part, doc, price = next(x for x in world[2] if x[0] == A)
    t = Tools(world[0].db, CATALOG, A)
    assert t.call("agreed_price", {"part": PARTS[part][0]})["found"] is False        # close to the description, but only a guess
    assert t.call("agreed_price", {"part": part})["price"] == price
