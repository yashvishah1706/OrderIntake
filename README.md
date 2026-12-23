# Order intake

Reads purchase orders that arrive as typed PDFs, scanned faxes or email threads, sends anything doubtful to a person,
and enters the rest into an ERP exactly once. Works against a real Odoo 18 or a small REST stand-in.

Python, FastAPI, PostgreSQL, Next.js/React, Odoo, Tesseract, OpenCV, S3, optional Bedrock suggestions.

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

## Run
    createdb intake && pip install -r requirements.txt   # also needs the tesseract binary
    uvicorn --factory intake.erp_standin:create_erp --port 8200
    DATABASE_URL=dbname=intake ERP_URL=http://127.0.0.1:8200 REVIEW_TOKEN=choose-one python -m intake.api
    cd web && npm install && npm run build && npm start

Optional: DOCUMENT_BUCKET (S3), BEDROCK_MODEL_ID (Bedrock).
Tests need a database called intake_test: `pytest tests`, `python tests/browser_check.py`, `python scripts/mutants.py`.

## Limits
All documents are ones this project generates, typed text only (no handwriting), in a handful of layouts. Odoo was a
local test install, not a customer's. S3 is tested with moto and Bedrock with botocore's stubber; neither has run on a
real AWS account. One review token, no user accounts. Not deployed, no real users.
