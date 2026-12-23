"""Plants one bug at a time and checks that the tests notice."""
import shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
BUGS = [
    ("service.py", "MIN_CONF = 0.60", "MIN_CONF = 0.0"),
    ("service.py", "PRICE_TOLERANCE = 0.05", "PRICE_TOLERANCE = 5"),
    ("service.py", "if old:\n            return old", "if False:\n            return old"),
    ("service.py", 'if how not in ("part number", "learned name"):', 'if how == "unknown":'),
    ("service.py", "if not 0 < line.qty <= 10000:", "if not 0 < line.qty:"),
    ("service.py", 'reasons.append("PO already received")', "pass"),
    ("service.py", '"review" if reasons else "ready"', '"ready"'),
    ("service.py", 'if source == "fax":', "if False:"),
    ("service.py", 'if l["part"] not in catalog or', "if"),
    ("service.py", "and status='review' for update", "for update"),
    ("service.py", "where id=%s and status='review' returning", "where id=%s returning"),
    ("service.py", 'old["how"] in ("guess", "unknown")', "False"),
    ("service.py", "where customer=%s\", (draft.customer,))}", "where customer<>%s\", ('',))}"),
    ("erp.py", 'headers={"Idempotency-Key": key}', 'headers={"Idempotency-Key": str(__import__("uuid").uuid4())}'),
    ("erp.py", "if r.status_code >= 500:\n            raise Busy(r.status_code)\n        if r.status_code not in", "if False:\n            raise Busy(r.status_code)\n        if r.status_code not in"),
    ("service.py", "except (Busy, httpx.TransportError):", "except Busy:"),
    ("extract.py", 'return "unfamiliar"', "pass"),
    ("service.py", "self._audit(actor, \"reject\", oid)", "pass"),
    ("extract.py", "line.qty = int(m[\"qty\"])", "pass"),
    ("extract.py", "d.lines.remove(line)", "pass"),
    ("extract.py", 'd.problems.append(f"unread line: {text}")', "pass"),
    ("extract.py", 'd.problems.append(f"unread instruction: {text}")', "pass"),
    ("extract.py", "return hits[0] if len(hits) == 1 else None", "return hits[0] if hits else lines[0]"),
    ("extract.py", "rows(a), rows(b)", "rows(a), rows(a)"),
    ("read.py", ' and not l.lstrip().startswith(">")', ""),
    ("read.py", 'p = m[1].replace("S$", "S").replace("$", "S").replace("0", "O")', "p = m[1]"),
    ("extract.py", "qty = int(words.pop(at).replace(\",\", \"\"))", "qty = int(words.pop(at).replace(\",\", \"\")) + 1"),
    ("extract.py", '"qty_first": q.start() < i.start()', '"qty_first": False'),
    ("extract.py", "wanted = 2 if columns[\"amount\"] else 1", "wanted = len(money)"),
    ("extract.py", "abs(qty * price - amount) > 0.005", "False"),
    ("extract.py", "> 0.005:\n            d.problems.append(\"lines do not add up", "> 1e9:\n            d.problems.append(\"lines do not add up"),
    ("extract.py", "if SUBTOTAL.match(text) or HARMLESS.match(text):", "if SUBTOTAL.match(text):"),
    ("read.py", "out[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 255", "pass"),
    ("match.py", "if len(found) > 1:", "if len(found) > 9:"),
    ("match.py", ">= 0.6", ">= 0.0"),
    ("api.py", 'if not hmac.compare_digest((header or "").encode(), f"Bearer {token}".encode()):', "if header is None:"),
]

caught = 0
for name, old, new in BUGS:
    with tempfile.TemporaryDirectory() as tmp:
        for d in ("intake", "tests", "scripts"):
            shutil.copytree(ROOT / d, Path(tmp) / d)
        f = Path(tmp) / "intake" / name
        text = f.read_text()
        assert text.count(old) == 1, (name, old)
        f.write_text(text.replace(old, new))
        r = subprocess.run([sys.executable, "-m", "pytest", "-qx", "-p", "no:cacheprovider", "tests"], cwd=tmp, capture_output=True)
        caught += r.returncode != 0
        if r.returncode == 0:
            print("MISSED", name, old)
print(f"{caught}/{len(BUGS)} planted bugs caught")
