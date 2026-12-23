"""Makes test purchase orders (typed PDF, scanned fax, email thread) with the right answers attached."""
import io, random, sys
from email.message import EmailMessage
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
sys.path.insert(0, str(Path(__file__).parent.parent))
from intake.erp_standin import PARTS

CUSTOMERS = ["Prairie Pumps", "Dubuque Fabrication", "Lakeshore Conveyors", "Cedar Ag Equipment", "Fox Valley Tools"]
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"


def nickname(customer, part):
    """What this customer calls a part when they leave the number off."""
    name, size = PARTS[part][0].split(" ", 1) if PARTS[part][0].count(" ") < 2 else (" ".join(PARTS[part][0].split()[:2]), " ".join(PARTS[part][0].split()[2:]))
    return f"{size.upper()} {name.split()[-1]} {customer.split()[0][:2].upper()}"


def order(rng, i, named_share):
    customer = rng.choice(CUSTOMERS)
    lines = []
    for part in rng.sample(list(PARTS)[:20 if named_share else len(PARTS)], rng.randint(1, 5)):
        by_name = rng.random() < named_share
        lines.append({"part": part, "qty": rng.randint(1, 500), "price": PARTS[part][1],
                      "item": nickname(customer, part) if by_name else f"{part} {PARTS[part][0]}"})
    return {"customer": customer, "po": f"PO-{100000 + i}", "lines": lines}


def text_lines(o, style):
    head = [f"{'Customer' if style % 2 == 0 else 'Bill To'}: {o['customer']}",
            f"Purchase Order: {o['po']}" if style % 2 == 0 else f"PO # {o['po']}", "Item / Qty / Unit price"]
    rows = [f"{n}. {l['item']}  {l['qty']}  ${l['price']:.2f}" if style % 2 == 0
            else f"{l['item']}  {l['qty']} ea @ {l['price']:.2f}" for n, l in enumerate(o["lines"], 1)]
    return head + rows + ["Ship by standard freight. Thank you."]


def pdf(o, style):
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=letter)
    c.setFont("Helvetica", 11)
    for i, t in enumerate(text_lines(o, style)):
        c.drawString(60, 720 - i * 20, t)
    c.save()
    return b.getvalue()


def fax(o, style, rng, noise):
    img = Image.new("L", (1700, 2200), 255)
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 30)
    for i, t in enumerate(text_lines(o, style)):
        d.text((120, 160 + i * 62), t, font=font, fill=20)
    img = img.rotate(rng.uniform(-0.8, 0.8), fillcolor=255, resample=Image.BICUBIC)
    img = img.resize((int(1700 * 0.75), int(2200 * 0.75)))
    px = img.load()
    for _ in range(int(img.width * img.height * noise)):
        px[rng.randrange(img.width), rng.randrange(img.height)] = rng.choice((0, 255))
    b = io.BytesIO()
    img.save(b, "PDF", resolution=150)
    return b.getvalue()


def thread(o, style, rng):
    """First email orders; a second may change a quantity or cancel a line."""
    final = [dict(l) for l in o["lines"]]
    first = "\n".join(["Hi team,"] + text_lines(o, style))
    follow = ""
    target = rng.choice(final)
    number = target["part"]
    if rng.random() < 0.6 and target["item"].startswith(number):
        if len(final) > 1 and rng.random() < 0.4:
            follow = rng.choice([f"Please cancel {number}.", f"Remove the {number} line."])
            final.remove(target)
        else:
            target["qty"] = rng.randint(501, 900)
            follow = rng.choice([f"Please change {number} to {target['qty']}.", f"Can you update the qty on {number} to {target['qty']}?",
                                 f"Make {number} qty {target['qty']} please."])
    m = EmailMessage()
    m["Subject"] = f"Order {o['po']}"
    m.set_content(first + ("\n----- Next message -----\n" + follow + "\nThanks" if follow else ""))
    return m.as_bytes(), {**o, "lines": final}


def batch(n, seed, named_share=0.0, noise=0.01, start=0):
    rng = random.Random(seed)
    for i in range(start, start + n):
        o, kind, style = order(rng, i, named_share), ("pdf", "fax", "email")[i % 3], rng.randrange(2)
        if kind == "pdf":
            yield f"{o['po']}.pdf", pdf(o, style), o, kind
        elif kind == "fax":
            yield f"{o['po']}.pdf", fax(o, style, rng, noise), o, kind
        else:
            data, truth = thread(o, style, rng)
            yield f"{o['po']}.eml", data, truth, kind


# ---- messier layouts: letterhead with numbers, different column orders, grid lines, totals, more than one page ----
LAYOUTS = ("qty_first", "price_before_qty", "numbered_grid", "two_pages")


def messy_rows(o, layout):
    out = []
    for n, l in enumerate(o["lines"], 1):
        part, desc = l["part"], PARTS[l["part"]][0]
        price, amount = f"{l['price']:,.2f}", f"{l['qty'] * l['price']:,.2f}"
        out.append({"qty_first": [str(l["qty"]), part, desc, price, amount],
                    "price_before_qty": [part, desc, price, str(l["qty"]), amount],
                    "numbered_grid": [str(n), part, desc, str(l["qty"]), price, amount],
                    "two_pages": [part, desc, str(l["qty"]), price]}.get(layout))
    return out


TITLES = {"qty_first": ["Qty", "Part No", "Description", "Unit Price", "Amount"],
          "price_before_qty": ["Part No", "Description", "Unit Price", "Qty", "Amount"],
          "numbered_grid": ["Line", "Part", "Description", "Qty", "Price", "Amount"],
          "two_pages": ["Item", "Description", "Qty", "Unit Price"]}
XS = {"qty_first": [0, 50, 135, 370, 440], "price_before_qty": [0, 85, 325, 400, 445],
      "numbered_grid": [0, 35, 115, 355, 400, 455], "two_pages": [0, 90, 350, 420]}


def messy_pdf(o, layout, rng):
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=letter)
    xs = [50 + x for x in XS[layout]]
    total = sum(l["qty"] * l["price"] for l in o["lines"])
    head = [f"{rng.randint(10, 999)} Industrial Drive", f"Dubuque, IA {rng.randint(10000, 99999)}",
            f"Phone: (563) 555-{rng.randint(1000, 9999)}", f"Order Date: 12/{rng.randint(1, 22)}/2026",
            {0: "Sold To", 1: "Customer Name"}[rng.randrange(2)] + f": {o['customer']}",
            {0: "Order No", 1: "Customer PO"}[rng.randrange(2)] + f": {o['po']}", "Terms: Net 30"]
    rows = messy_rows(o, layout)
    pages = [rows[:max(1, len(rows) // 2)], rows[max(1, len(rows) // 2):]] if layout == "two_pages" else [rows]
    for p, chunk in enumerate(pages):
        c.setFont("Helvetica", 10)
        y = 730
        for t in (head if p == 0 else [f"Purchase Order: {o['po']}"]):
            c.drawString(50, y, t); y -= 16
        y -= 12
        for r in [TITLES[layout]] + chunk:
            for x, cell in zip(xs, r):
                c.drawString(x, y, cell)
            if layout == "numbered_grid":
                c.rect(46, y - 5, 516, 18)
                for x in xs[1:]:
                    c.line(x - 4, y - 5, x - 4, y + 13)
            y -= 18
        if p == len(pages) - 1:
            c.drawString(370, y - 8, f"Total: ${total:,.2f}")
        if len(pages) > 1:
            c.drawString(280, 40, f"Page {p + 1} of {len(pages)}")
        c.showPage()
    c.save()
    return b.getvalue()


def scanned(data, rng, noise):
    """Turns a typed PDF into a speckled, slightly crooked scan."""
    import pypdfium2
    pages = []
    for page in pypdfium2.PdfDocument(data):
        img = page.render(scale=150 / 72).to_pil().convert("L")
        img = img.rotate(rng.uniform(-0.5, 0.5), fillcolor=255, resample=Image.BICUBIC)
        px = img.load()
        for _ in range(int(img.width * img.height * noise)):
            px[rng.randrange(img.width), rng.randrange(img.height)] = rng.choice((0, 255))
        pages.append(img)
    b = io.BytesIO()
    pages[0].save(b, "PDF", resolution=150, save_all=True, append_images=pages[1:])
    return b.getvalue()


def messy_batch(n, seed, scan=False, start=0, noise=0.005):
    rng = random.Random(seed)
    for i in range(start, start + n):
        o, layout = order(rng, i, 0.0), LAYOUTS[i % len(LAYOUTS)]
        data = messy_pdf(o, layout, rng)
        yield f"{o['po']}.pdf", scanned(data, rng, noise) if scan else data, o, layout


def unfamiliar_batch(n, seed):
    """Layouts the reader has no rules for. They should reach a person, not be entered wrongly."""
    rng = random.Random(seed)
    for i in range(n):
        o = order(rng, i, 0.0)
        b = io.BytesIO()
        c = canvas.Canvas(b, pagesize=letter)
        c.setFont("Helvetica", 10)
        if i % 2:          # words the reader does not know, price before quantity
            head = [f"Account - {o['customer']}", f"Our reference {o['po'][3:]}", "Stock code   Each   Units wanted"]
            rows = [f"{l['part']}   {l['price']:.2f}   {l['qty']}" for l in o["lines"]]
        else:              # a familiar table with an extra discount column
            head = [f"Customer: {o['customer']}", f"Purchase Order: {o['po']}", "Part   Description   Qty   Disc %   Unit Price"]
            rows = [f"{l['part']}   {PARTS[l['part']][0]}   {l['qty']}   {rng.randint(1, 9)}   {l['price']:.2f}" for l in o["lines"]]
        for k, t in enumerate(head + rows):
            c.drawString(60, 720 - k * 18, t)
        c.save()
        yield f"{o['po']}.pdf", b.getvalue(), o, "unfamiliar"
