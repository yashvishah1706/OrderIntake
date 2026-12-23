"""Finds customer, PO number and order lines. Later emails in a thread change earlier ones."""
import re
from dataclasses import dataclass, field

PO = re.compile(r"\b(?:Customer PO|PO|P\.O\.|Purchase Order|Order)\s*(?:No\.?|Number|#)?\s*[:#]?\s*P\s?[O0]{1,2}\s?-?\s?(\d{4,})\b", re.I)
CUSTOMER = re.compile(r"^(?:Customer Name|Customer|From Company|Bill To|Sold To|Ordered By|Buyer)\s*[:\-]\s*(.+?)\s*$", re.I)
# "1  AB-1204  Hex bolt M8  250  $0.42"   or   "AB-1204 qty 250 @ 0.42"
ROW = re.compile(r"^(?:\d{1,2}[.)]?\s+)?(?P<item>.+?)\s+(?P<qty>\d{1,3}(?:,\d{3})*|\d+)\s*(?:ea|pcs|units)?\s+@?\s*\$?(?P<price>\d+\.\d{2})$", re.I)
QTY_FIRST = re.compile(r"^(?:please send\s+|send\s+)?(?P<qty>\d+)\s*(?:x|pcs of|ea of|of)\s+(?P<item>.+?)(?:\s+@\s*\$?(?P<price>\d+\.\d{2}))?\.?$", re.I)
CHANGE = re.compile(r"(?:change|update|make)\s+(?:the\s+)?(?:qty (?:of|on|for)\s+)?(?P<item>[\w\-/ ]+?)\s+(?:to|qty)\s+(?P<qty>\d+)\b", re.I)
CANCEL = re.compile(r"(?:cancel|remove|drop)\s+(?:the\s+)?(?P<item>[\w\-/ ]+?)(?:\s+(?:line|from the order))?[.,!]?$", re.I)
# Lines that are allowed to carry numbers without being part of the order. Anything else unread goes to a person.
HARMLESS = re.compile(r"""^(?:
    (?:(?:order|ship|required|need\ by)\ )?date\s*:\s*[\w ,/.-]+ |
    (?:phone|fax|tel)\s*:\s*[\d() +.-]+ |
    page\ \d+\ of\ \d+ |
    terms\s*:\s*net\ \d+ |
    \d+\ [a-z .]+\ (?:street|st|road|rd|avenue|ave|drive|dr)\.? |
    [a-z .]+,\ [a-z]{2}\ \d{5}
)$""", re.I | re.X)
TOTAL = re.compile(r"^(?:order\s+)?total\s*:?\s*\$?\s*(\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})$", re.I)
SUBTOTAL = re.compile(r"^sub-?total\s*:?\s*\$?\s*[\d,]+\.\d{2}$", re.I)
MONEY = re.compile(r"\$?\s?(?<![\w.-])(\d{1,3}(?:,\d{3})+\.\d{2}|\d+\.\d{2})(?![\w.])")
SUSPECT = re.compile(r"\b(change|update|cancel|remove|drop|instead|actually|also add|hold)\b", re.I)


@dataclass
class Line:
    item: str
    qty: int
    price: float | None
    conf: float
    raw: str


@dataclass
class Draft:
    customer: str | None = None
    po: str | None = None
    lines: list = field(default_factory=list)
    problems: list = field(default_factory=list)


def _key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _find(lines, item):
    k = _key(item)
    hits = [l for l in lines if k and (k in _key(l.item))]
    return hits[0] if len(hits) == 1 else None


def header(text):
    """A table's title row, as the order of its columns."""
    t = text.lower()
    q = re.search(r"\b(?:qty|quantity)\b", t)
    i = re.search(r"\b(?:item|part|description)\b", t)
    if not (q and i and re.search(r"\bprice\b", t)) or MONEY.search(t):
        return None
    other = re.sub(r"\b(?:line|ln|item|part|no|number|description|qty|quantity|unit|price|amount|extended|total)\b|[#/.|:-]", " ", t)
    if re.search(r"\w|%", other):
        return "unfamiliar"          # an extra column would shift what each number means
    return {"qty_first": q.start() < i.start(), "amount": bool(re.search(r"\b(?:amount|extended|line total)\b", t)),
            "numbered": bool(re.match(r"\s*(?:line|#|ln)\b", t))}


def table_row(text, columns):
    """One row read by column order. Returns (item, qty, price, amount) or None."""
    money = list(MONEY.finditer(text))
    wanted = 2 if columns["amount"] else 1
    if len(money) != wanted:
        return None
    rest = MONEY.sub(" ", text).replace("@", " ")
    words = rest.split()
    if columns["numbered"] or (words and re.fullmatch(r"\d{1,2}[.)]", words[0])):
        words = words[1:]
    while words and words[-1].lower() in ("ea", "pcs", "units"):
        words = words[:-1]
    at = 0 if columns["qty_first"] else len(words) - 1
    if len(words) < 2 or not re.fullmatch(r"\d{1,3}(?:,\d{3})*|\d+", words[at]):
        return None
    qty = int(words.pop(at).replace(",", ""))
    values = [float(m[1].replace(",", "")) for m in money]
    return " ".join(words), qty, values[0], values[1] if columns["amount"] else None


def extract(messages):
    d = Draft()
    columns, total = None, None
    for index, message in enumerate(messages):
        for text, conf in message:
            text = text.replace("|", " ").strip()
            if not text:
                continue
            if m := PO.search(text):
                d.po = d.po or "PO-" + m.group(1)
                continue
            if m := CUSTOMER.match(text):
                d.customer = d.customer or " ".join(m.group(1).split())
                continue
            if found := header(text):
                if found == "unfamiliar":
                    d.problems.append("unfamiliar columns")
                else:
                    columns = found
                continue
            if index:  # a follow-up email: look for changes first
                if m := CHANGE.search(text):
                    line = _find(d.lines, m["item"])
                    if line:
                        line.qty = int(m["qty"])
                    else:
                        d.problems.append(f"could not apply change: {text}")
                    continue
                if m := CANCEL.search(text):
                    line = _find(d.lines, m["item"])
                    if line:
                        d.lines.remove(line)
                    else:
                        d.problems.append(f"could not apply cancel: {text}")
                    continue
            if m := TOTAL.match(text):
                total = float(m[1].replace(",", ""))
                continue
            if SUBTOTAL.match(text) or HARMLESS.match(text):
                continue
            if columns and (row := table_row(text, columns)):
                item, qty, price, amount = row
                d.lines.append(Line(item, qty, price, conf, text))
                if amount is not None and abs(qty * price - amount) > 0.005:
                    d.problems.append(f"line amount does not add up: {text}")
                continue
            m = None if columns else (ROW.match(text) or QTY_FIRST.match(text))
            if m:
                price = m["price"]
                d.lines.append(Line(m["item"].strip(), int(m["qty"].replace(",", "")),
                                    float(price) if price else None, conf, text))
            elif index and SUSPECT.search(text):
                d.problems.append(f"unread instruction: {text}")
            elif re.search(r"\d", text):          # never drop a line with numbers on it without telling a person
                d.problems.append(f"unread line: {text}")
    # a stated total catches a line that went missing or a digit that was misread
    if total is not None and len(messages) == 1:
        if any(l.price is None for l in d.lines) or abs(sum(l.qty * l.price for l in d.lines) - total) > 0.005:
            d.problems.append("lines do not add up to the order total")
    if not d.customer:
        d.problems.append("customer not found")
    if not d.po:
        d.problems.append("PO number not found")
    if not d.lines:
        d.problems.append("no order lines found")
    return d


def disagreements(a: Draft, b: Draft):
    """What two readings of the same scan do not agree on."""
    rows = lambda d: sorted((_key(l.item), l.qty, l.price or 0) for l in d.lines)
    return [f"two readings differ: {name}" for name, x, y in
            (("customer", a.customer, b.customer), ("PO number", a.po, b.po), ("order lines", rows(a), rows(b))) if x != y]
