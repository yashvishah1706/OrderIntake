"""Plants one bug at a time in the order assistant and checks the tests catch it."""
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
MUTANTS = [
    ("intake/assistant.py", "where customer=%s and po=%s\", (self.customer, str(po)[:40])", "where po=%s\", (str(po)[:40],)", "order lookup ignores the company"),
    ("intake/assistant.py", "where customer=%s order by doc_id\", (customer,)", "order by doc_id\", ()", "document search ignores the company"),
    ("intake/assistant.py", "select alias, part from aliases where customer=%s\", (self.customer,)", "select alias, part from aliases where %s is not null\", (self.customer,)", "learned names shared across companies"),
    ("intake/assistant.py", 'if how not in ("part number", "learned name"):', 'if how not in ("part number", "learned name", "guess"):', "guessed part names trusted"),
    ("intake/assistant.py", "        if c not in seen:", "        if False:", "made-up sources accepted"),
    ("intake/assistant.py", "        if n not in support and", "        if False and", "numbers not checked against sources"),
    ("intake/assistant.py", '    if not cited:\n        return "no source cited"', '    if False:\n        return "no source cited"', "answers without sources accepted"),
    ("intake/assistant.py", 'return None if not NUM.findall', 'return None if True or not NUM.findall', "refusals may state numbers"),
    ("intake/assistant.py", "    except Exception as e:", "    except ZeroDivisionError as e:", "model errors crash instead of handing off"),
    ("intake/assistant.py", "if verdict == \"wrong\" and part_said and correct_part:", "if False:", "feedback does not teach names"),
    ("intake/assistant.py", "    if correct_part is not None and correct_part not in catalog:", "    if False:", "feedback accepts unknown parts"),
    ("intake/api.py", "        customer = customer_of(authorization)", "        customer = next(iter(customer_tokens.values()))", "assistant skips sign-in"),
    ("intake/api.py", "    def assistant_feedback(body: Feedback, authorization: str | None = Header(None)):\n        auth(authorization)",
     "    def assistant_feedback(body: Feedback, authorization: str | None = Header(None)):\n        pass", "customers can submit feedback"),
    ("intake/api.py", '            checks["erp"] = "ok" if intake.catalog() else "empty"\n        except Exception:\n            checks["erp"] = "down"',
     '            checks["erp"] = "ok"\n        except Exception:\n            checks["erp"] = "down"', "readiness ignores the ERP"),
]
caught = 0
for path, old, new, name in MUTANTS:
    f = ROOT / path
    src = f.read_text()
    assert src.count(old) == 1, f"mutant not found: {name}"
    f.write_text(src.replace(old, new))
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests/test_assistant.py"], cwd=ROOT, capture_output=True)
    finally:
        f.write_text(src)
    ok = r.returncode != 0
    caught += ok
    print(("caught " if ok else "MISSED ") + name)
print(f"{caught}/{len(MUTANTS)} planted bugs caught")
sys.exit(0 if caught == len(MUTANTS) else 1)
