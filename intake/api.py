import hmac, json, logging, os, sys, time, uuid

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

from .assistant import Tools, ask, record_feedback
from .cloud import Archive
from .erp import Busy, OdooERP, Refused, RestERP
from .service import Intake


class Line(BaseModel):
    n: int | None = None
    part: str
    qty: int


class Question(BaseModel):
    question: str


class Feedback(BaseModel):
    customer: str
    question: str
    answer: str
    verdict: str
    part_said: str | None = None
    correct_part: str | None = None
    note: str | None = None


log = logging.getLogger("intake")
if not log.handlers:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def emit(record):
    """One JSON line per event. Lines with _aws are CloudWatch embedded metrics, so CloudWatch turns them into
    metrics without extra code (answers, hand-offs and latency per customer company)."""
    if record.get("event") == "assistant_answer":
        record["_aws"] = {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{"Namespace": "OrderIntake/Assistant",
                          "Dimensions": [["outcome"]], "Metrics": [{"Name": "ms", "Unit": "Milliseconds"}, {"Name": "count", "Unit": "Count"}]}]}
        record["count"] = 1
    log.info(json.dumps(record, default=str))


class Approval(BaseModel):
    customer: str
    po: str
    lines: list[Line]


def create_app(intake: Intake, token: str, customer_tokens: dict | None = None, model=None):
    """customer_tokens: sign-in token -> company name, for the customer-facing assistant.
    model: (bedrock-runtime client, model id) used by the assistant."""
    app = FastAPI()
    customer_tokens = customer_tokens or {}

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        rid, t0 = request.headers.get("x-request-id") or uuid.uuid4().hex, time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as e:
            emit({"event": "request", "id": rid, "path": request.url.path, "status": 500, "error": type(e).__name__})
            raise
        response.headers["x-request-id"] = rid
        emit({"event": "request", "id": rid, "method": request.method, "path": request.url.path, "status": response.status_code,
              "ms": round((time.perf_counter() - t0) * 1000, 2)})
        return response

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/readyz")
    def readyz():
        checks = {}
        try:
            intake.db.execute("select 1")
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "down"
        try:
            checks["erp"] = "ok" if intake.catalog() else "empty"
        except Exception:
            checks["erp"] = "down"
        if any(v != "ok" for v in checks.values()):
            raise HTTPException(503, checks)
        return checks

    def customer_of(header):
        for t, c in customer_tokens.items():
            if hmac.compare_digest((header or "").encode(), f"Bearer {t}".encode()):
                return c
        raise HTTPException(401, "not signed in")

    @app.post("/assistant/ask")
    def assistant_ask(body: Question, authorization: str | None = Header(None)):
        customer = customer_of(authorization)
        if not model:
            raise HTTPException(503, "assistant is not configured")
        if not body.question.strip():
            raise HTTPException(422, "ask a question")
        r = ask(model[0], model[1], Tools(intake.db, intake.catalog(), customer), body.question, log=emit)
        return {"answer": r.answer, "outcome": r.outcome, "sources": r.sources}

    @app.post("/assistant/feedback")
    def assistant_feedback(body: Feedback, authorization: str | None = Header(None)):
        auth(authorization)
        run(record_feedback, intake.db, intake.catalog(), body.customer, body.question, body.answer, body.verdict,
            body.part_said, body.correct_part, body.note)
        return {"saved": True}

    def auth(header):
        if not hmac.compare_digest((header or "").encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "not signed in")

    def run(fn, *args):
        try:
            return fn(*args)
        except KeyError:
            raise HTTPException(404, "not found")
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/documents")
    async def upload(name: str, request: Request, authorization: str | None = Header(None)):
        auth(authorization)
        data = await request.body()
        if not data or len(data) > 5_000_000:
            raise HTTPException(413, "empty or too large")
        try:
            oid = intake.ingest(name, data)
        except (httpx.HTTPError, Busy, Refused):
            raise HTTPException(503, "ERP unavailable")
        except Exception:
            raise HTTPException(422, "could not read this file")
        intake.post()
        return intake.order(oid)

    @app.get("/orders")
    def orders(status: str = "review", authorization: str | None = Header(None)):
        auth(authorization)
        return {"orders": intake.queue(status), "parts": sorted(intake.catalog())}

    @app.post("/orders/{oid}/approve")
    def approve(oid: int, body: Approval, authorization: str | None = Header(None)):
        auth(authorization)
        run(intake.approve, oid, "reviewer", body.customer, body.po, [l.model_dump() for l in body.lines])
        intake.post()
        return intake.order(oid)

    @app.post("/orders/{oid}/reject")
    def reject(oid: int, authorization: str | None = Header(None)):
        auth(authorization)
        run(intake.reject, oid, "reviewer")
        return intake.order(oid)

    @app.get("/orders/{oid}/original")
    def original(oid: int, authorization: str | None = Header(None)):
        auth(authorization)
        o = run(intake.order, oid)
        if not intake.archive:
            raise HTTPException(404, "originals are not being kept")
        data = intake.archive.get(o["doc_hash"])
        return Response(data, media_type="application/pdf" if data[:4] == b"%PDF" else "text/plain")

    return app


def main():
    import uvicorn
    archive = model = None
    if os.environ.get("DOCUMENT_BUCKET") or os.environ.get("BEDROCK_MODEL_ID"):
        import boto3
        if os.environ.get("DOCUMENT_BUCKET"):
            archive = Archive(boto3.client("s3"), os.environ["DOCUMENT_BUCKET"], os.environ.get("DOCUMENT_KMS_KEY"))
        if os.environ.get("BEDROCK_MODEL_ID"):
            model = (boto3.client("bedrock-runtime"), os.environ["BEDROCK_MODEL_ID"])
    http = httpx.Client(base_url=os.environ["ERP_URL"], timeout=30)
    erp = (OdooERP(http, os.environ["ODOO_DB"], os.environ["ODOO_USER"], os.environ["ODOO_PASSWORD"])
           if os.environ.get("ODOO_DB") else RestERP(http))
    intake = Intake(os.environ["DATABASE_URL"], erp, archive=archive, model=model)
    intake.init()
    tokens = json.loads(os.environ.get("CUSTOMER_TOKENS", "{}"))      # {"token": "Company name"}
    uvicorn.run(create_app(intake, os.environ["REVIEW_TOKEN"], tokens, model), host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8100")))


if __name__ == "__main__":
    main()
