"""Puts the test parts and customers into an Odoo database."""
import os, sys
from pathlib import Path
sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import httpx
from docs import CUSTOMERS
from intake.erp import OdooERP
from intake.erp_standin import PARTS


def connect(http=None):
    http = http or httpx.Client(base_url=os.environ.get("ERP_URL", "http://127.0.0.1:8069"), timeout=60)
    return OdooERP(http, os.environ.get("ODOO_DB", "erp"), os.environ.get("ODOO_USER", "admin"), os.environ["ODOO_PASSWORD"])


if __name__ == "__main__":
    odoo = connect()
    have = odoo.parts()
    new = [{"default_code": p, "name": d, "list_price": c} for p, (d, c) in PARTS.items() if p not in have]
    if new:
        odoo.call("product.product", "create", new)
    for name in CUSTOMERS:
        if not odoo.call("res.partner", "search", [["name", "=", name]]):
            odoo.call("res.partner", "create", [{"name": name, "is_company": True}])
    print(len(odoo.parts()), "parts and", len(CUSTOMERS), "customers ready")
