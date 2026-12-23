import hmac, os

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

from .cloud import Archive
from .erp import Busy, OdooERP, Refused, RestERP
from .service import Intake


class Line(BaseModel):
    n: int | None = None
    part: str
    qty: int


class Approval(BaseModel):
    customer: str
    po: str
    lines: list[Line]


def create_app(intake: Intake, token: str):
    app = FastAPI()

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
            archive = Archive(boto3.client("s3"), os.environ["DOCUMENT_BUCKET"])
        if os.environ.get("BEDROCK_MODEL_ID"):
            model = (boto3.client("bedrock-runtime"), os.environ["BEDROCK_MODEL_ID"])
    http = httpx.Client(base_url=os.environ["ERP_URL"], timeout=30)
    erp = (OdooERP(http, os.environ["ODOO_DB"], os.environ["ODOO_USER"], os.environ["ODOO_PASSWORD"])
           if os.environ.get("ODOO_DB") else RestERP(http))
    intake = Intake(os.environ["DATABASE_URL"], erp, archive=archive, model=model)
    intake.init()
    uvicorn.run(create_app(intake, os.environ["REVIEW_TOKEN"]), host="127.0.0.1", port=8100)


if __name__ == "__main__":
    main()
