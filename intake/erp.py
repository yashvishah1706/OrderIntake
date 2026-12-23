"""Two ways to reach an ERP. Both offer parts(), customers() and create_order(), where the same key never makes two orders."""
import itertools

import httpx


class Busy(Exception):
    """Try again later."""


class Refused(Exception):
    """The ERP will not take this order as it is."""


class RestERP:
    """The small stand-in used by the fast tests."""

    def __init__(self, http):
        self.http = http

    def parts(self):
        r = self.http.get("/parts")
        r.raise_for_status()
        return {p["part"]: (p["description"], p["price"]) for p in r.json()}

    def customers(self):
        return None          # the stand-in keeps no customer list

    def create_order(self, key, customer, po, lines):
        r = self.http.post("/orders", json={"customer": customer, "po": po, "lines": lines}, headers={"Idempotency-Key": key})
        if r.status_code >= 500:
            raise Busy(r.status_code)
        if r.status_code not in (200, 201):
            raise Refused(r.text[:200])
        return r.json()["id"]


class OdooERP:
    """Odoo 18 over JSON-RPC. The key is stored as the order's external ID, which Odoo keeps unique."""

    def __init__(self, http, database, user, password):
        self.http, self.database, self.password = http, database, password
        self.ids = itertools.count(1)
        self.uid = self._rpc("common", "login", database, user, password)
        if not self.uid:
            raise Refused("Odoo sign-in failed")

    def _rpc(self, service, method, *args):
        r = self.http.post("/jsonrpc", json={"jsonrpc": "2.0", "method": "call", "id": next(self.ids),
                                             "params": {"service": service, "method": method, "args": list(args)}})
        if r.status_code >= 500:
            raise Busy(r.status_code)
        r.raise_for_status()
        body = r.json()
        if "error" in body:
            data = body["error"].get("data", {})
            if any(w in data.get("name", "") for w in ("SerializationFailure", "UniqueViolation", "LockNotAvailable")):
                raise Busy(data["name"])
            raise Refused(data.get("message", "Odoo error")[:200])
        return body.get("result")

    def call(self, model, method, *args, **kw):
        return self._rpc("object", "execute_kw", self.database, self.uid, self.password, model, method, list(args), kw)

    def parts(self):
        rows = self.call("product.product", "search_read", [["default_code", "!=", False], ["sale_ok", "=", True]],
                         fields=["default_code", "name", "list_price"])
        return {r["default_code"]: (r["name"], r["list_price"]) for r in rows}

    def customers(self):
        return {r["name"] for r in self.call("res.partner", "search_read", [["is_company", "=", True]], fields=["name"])}

    def _existing(self, name):
        rows = self.call("ir.model.data", "search_read", [["module", "=", "intake"], ["name", "=", name]], fields=["res_id"])
        return rows[0]["res_id"] if rows else None

    def create_order(self, key, customer, po, lines):
        name = f"order_{key}"
        oid = self._existing(name)
        if not oid:
            partner = self.call("res.partner", "search", [["name", "=", customer], ["is_company", "=", True]])
            if len(partner) != 1:
                raise Refused(f"customer is not in Odoo exactly once: {customer}")
            found = {r["default_code"]: r["id"] for r in self.call(
                "product.product", "search_read", [["default_code", "in", [l["part"] for l in lines]]], fields=["default_code"])}
            if any(l["part"] not in found for l in lines):
                raise Refused("unknown part")
            fields = ["id", "partner_id/.id", "client_order_ref", "order_line/product_id/.id", "order_line/product_uom_qty"]
            rows = [["" if n else f"intake.{name}", "" if n else str(partner[0]), "" if n else po, str(found[l["part"]]), str(l["qty"])]
                    for n, l in enumerate(lines)]
            result = self.call("sale.order", "load", fields, rows)     # order and external ID are saved in one transaction
            oid = result["ids"][0] if result.get("ids") else self._existing(name)
            if not oid:
                raise Refused(str([m.get("message") for m in result.get("messages", [])])[:200])
        order = self.call("sale.order", "read", [oid], fields=["name", "state"])[0]
        if order["state"] == "draft":
            self.call("sale.order", "action_confirm", [oid])
        return order["name"]
