"""Starts the ERP stand-in, the API and the review screen, then reviews one order in a real browser."""
import os, subprocess, sys, tempfile, time
from pathlib import Path

import httpx
import psycopg
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "tests"), str(ROOT), str(ROOT / "scripts")]
from test_all import P1, doc, row

DSN = os.environ.get("DATABASE_URL", "dbname=intake_test")
env = {**os.environ, "DATABASE_URL": DSN, "ERP_URL": "http://127.0.0.1:8200", "REVIEW_TOKEN": "test-token"}
with psycopg.connect(DSN, autocommit=True) as db:
    db.execute("drop table if exists lines, orders, aliases, audit")
procs = [subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "intake.erp_standin:create_erp", "--port", "8200"], cwd=ROOT),
         subprocess.Popen([sys.executable, "-m", "intake.api"], cwd=ROOT, env=env),
         subprocess.Popen(["node", "node_modules/next/dist/bin/next", "start", "-p", "3100"], cwd=ROOT / "web", env=env)]
try:
    for url in ("http://127.0.0.1:8200/parts", "http://127.0.0.1:3100"):
        for _ in range(100):
            try:
                httpx.get(url, timeout=2).raise_for_status(); break
            except Exception:
                time.sleep(0.3)
    time.sleep(1)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        order = Path(tmp) / "order.pdf"
        order.write_bytes(doc(row(P1, 12, item="BIG BOLT PR")))
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto("http://127.0.0.1:3100")
        page.get_by_label("Access token").fill("test-token")
        page.get_by_label("Upload order").set_input_files(str(order))
        expect(page.get_by_text("Why it stopped:")).to_be_visible()
        page.screenshot(path=str(ROOT / "review_screen.png"))
        page.get_by_label("Part 1").select_option(P1)
        page.get_by_role("button", name="Approve and send to ERP").click()
        expect(page.get_by_role("status")).to_contain_text("posted as SO-00001")
        expect(page.get_by_text("Nothing to review.")).to_be_visible()
        browser.close()
    print("browser check passed")
finally:
    for x in procs:
        x.terminate()
