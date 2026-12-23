"""A small ERP stand-in: parts list and sales orders, with optional failures and lost replies."""
import random

from fastapi import FastAPI, Header, HTTPException

NAMES = ["hex bolt", "flange nut", "lock washer", "dowel pin", "socket screw", "spacer ring", "bearing sleeve",
         "shaft collar", "gasket", "o-ring", "bracket plate", "hinge"]
SIZES = ["M6 zinc", "M8 zinc", "M10 stainless", "M12 black oxide", "1/4 in brass"]
PARTS = {f"{n.replace('-', '')[:2].upper()}-{1000 + i * 10 + j}": (f"{n} {s}", round(0.2 + i * 0.35 + j * 0.15, 2))
         for i, n in enumerate(NAMES) for j, s in enumerate(SIZES)}


def create_erp(fail=0.0, lose=0.0, seed=1):
    app, rng = FastAPI(), random.Random(seed)
    app.state.orders, app.state.keys, app.state.posts = [], {}, 0

    @app.get("/parts")
    def parts():
        return [{"part": p, "description": d, "price": c} for p, (d, c) in PARTS.items()]

    @app.post("/orders", status_code=201)
    def order(body: dict, idempotency_key: str = Header()):
        app.state.posts += 1
        if rng.random() < fail:
            raise HTTPException(503, "busy")
        if any(l["part"] not in PARTS for l in body["lines"]):
            raise HTTPException(422, "unknown part")
        if idempotency_key not in app.state.keys:
            app.state.orders.append(body)
            app.state.keys[idempotency_key] = f"SO-{len(app.state.orders):05d}"
        if rng.random() < lose:          # saved, but the reply never arrives
            raise HTTPException(504, "timeout")
        return {"id": app.state.keys[idempotency_key]}

    return app
