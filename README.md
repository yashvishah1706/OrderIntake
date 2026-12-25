# Order intake

Reads purchase orders that arrive as typed PDFs, scanned faxes or email threads, sends anything doubtful to a person,
and enters the rest into an ERP exactly once. Works against a real Odoo 18 or a small REST stand-in.

Python, FastAPI, PostgreSQL, Next.js/React, Odoo, Tesseract, OpenCV, S3, Amazon Bedrock, Terraform.

## What stops for a person
A part that was guessed or unknown, a price more than 5% from the ERP, an unusual quantity, a repeated PO, a line with
numbers that could not be read, amounts that do not add up, a table with a column it does not know, a customer the ERP does not have, an unclear follow-up email, or a fax whose two readings differ. A reviewer's correction
teaches that customer's own name for a part. Model suggestions are only shown, never posted.

## Measured on generated test documents
| Set | Documents | Read exactly | Entered without a person | Wrong entries without a person |
|---|---|---|---|---|
| Light speckle on faxes | 600 | 595 | 512 | 0 |
| Heavy speckle on faxes | 600 | 573 | 431 | 0 |

(PDF, fax and email in equal thirds. Fax alone: 195/200 and 173/200 read exactly.)
Customers using their own part names (PDF and email): 59 of 300 entered unattended before corrections, 297 of 300 after
241 corrected orders. With the ERP refusing or dropping 20% of replies each: 600 ready orders, 600 in the ERP,
0 duplicates, 909 send attempts.

Harder layouts (quantity first, price before quantity, numbered gridded tables, two pages):

| Set | Documents | Read exactly | Entered without a person | Wrong entries without a person |
|---|---|---|---|---|
| Typed PDF | 600 | 600 | 600 | 0 |
| Scanned | 200 | 190 | 96 | 0 |
| Layout with an extra column it has never seen | 200 | 0 | 0 | 0 |

The last row is the point of the check: it does not read that layout, and it hands every one to a person.

The reading rules were tuned on separate documents from the ones scored above. An extra "discount %" column was once
read as the quantity; unknown column words now stop the document.

## Odoo
Orders are written over Odoo's JSON-RPC as confirmed sale orders. Each carries an external ID, so a retry finds the
order it already made. Tested against a local Odoo 18: with half the replies lost, 40 orders gave exactly one each,
and four senders racing on one order made one.

    ODOO_DB=erp ODOO_USER=admin ODOO_PASSWORD=... ERP_URL=http://127.0.0.1:8069
    python scripts/seed_odoo.py   # test parts and customers
    ODOO_PASSWORD=... pytest tests/test_odoo.py

## Order assistant (Amazon Bedrock)
Customer staff ask about their own orders, agreed prices and terms (`POST /assistant/ask`). A Bedrock model (Converse API
with tool use) picks the lookups: `find_order`, `agreed_price`, `search_documents` (BM25 over that company's agreements).

- Every lookup is limited to the caller's company, taken from their sign-in, never from the model.
- Every answer is checked before it is shown: each cited source must be one the tools returned, and every number must
  appear in a cited source. Otherwise the question goes to the account team instead.
- Feedback (`POST /assistant/feedback`, staff only): marking an answer wrong with the right part teaches that company's
  own name for the part, and every flagged question is re-run as a regression case.

Measured with a scripted stand-in model on test data (5 companies, 275 questions; `scripts/eval_assistant.py`):

| | Right | Wrong answers shown |
|---|---|---|
| Before feedback | 155/275 (0/120 questions using the company's own part names) | 0 |
| After 60 answers flagged, same names asked a different way | 60/60 | 0 |
| All questions after feedback | 275/275 | 0 |
| Another company's order (5 tries) | refused 5/5, nothing leaked | 0 |
| Model making mistakes on about 40% of answers (changed numbers, made-up sources, no source, answering from memory) | 107/107 mistakes stopped; 153/153 clean answers kept | 0 of 260 |

The requests were also checked against the real Bedrock Converse API definition with botocore's stubber. 20 assistant
tests; 14/14 planted bugs caught (`scripts/mutants_assistant.py`).

## Deploying into a customer's AWS account (`infra/`)
Terraform for one customer: a KMS key the customer controls; a private, versioned, KMS-encrypted documents bucket that
refuses non-TLS access, with access logs; an app role allowed 7 actions on named resources only (read/write originals,
one Bedrock model, its own logs) and nothing that can delete documents or change access; a log group kept 365 days;
alarms when the assistant hands off too often or slows down. The app logs one JSON line per request with a request id,
and CloudWatch turns the assistant's lines into metrics. `/healthz` and `/readyz` (database and ERP) are for the load balancer.

Checked: `terraform validate`; Checkov 57 passed, 0 failed (6 skipped with reasons in the code); applied to a local AWS
emulator for two customers side by side (20 resources each), then `infra/tests/check_deployed.py` read everything back
through the AWS API (12/12 checks) and a second plan showed no drift. The deploy check found a real bug: the app forced
S3-managed encryption on every upload, silently overriding the customer's KMS key. Fixed; the check now fails on the old code.
Buckets holding documents refuse deletion on `destroy`.

    cd infra && terraform init && terraform apply -var customer=prairie-pumps -var account_id=<their account>

## Run
    createdb intake && pip install -r requirements.txt   # also needs the tesseract binary
    uvicorn --factory intake.erp_standin:create_erp --port 8200
    DATABASE_URL=dbname=intake ERP_URL=http://127.0.0.1:8200 REVIEW_TOKEN=choose-one python -m intake.api
    cd web && npm install && npm run build && npm start

Optional: DOCUMENT_BUCKET and DOCUMENT_KMS_KEY (S3), BEDROCK_MODEL_ID (Bedrock), CUSTOMER_TOKENS ('{"token": "Company"}') for the assistant.
Tests need a database called intake_test: `pytest tests`, `python tests/browser_check.py`, `python scripts/mutants.py`.

## Limits
All documents are ones this project generates, typed text only (no handwriting), in a handful of layouts. Odoo was a
local test install, not a customer's. S3, IAM, KMS, CloudWatch and the deploy kit are tested on the moto emulator, and Bedrock with botocore's
stubber and a scripted model; none has run on a real AWS account, and no live model answer quality was measured. The
emulator does not evaluate policy conditions, so the TLS-only rule was checked by reading it back, not by a refused request. One review token, no user accounts. Not deployed, no real users.
