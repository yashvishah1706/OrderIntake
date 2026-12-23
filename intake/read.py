"""Turns a PDF, a scanned fax or an email thread into text lines with a read confidence."""
import email, io, re
from email import policy

import cv2
import numpy as np
import pdfplumber
import pytesseract
from PIL import Image, ImageFilter, ImageOps


def clean(line):
    """Drops specks read as punctuation and fixes look-alike characters in a part number's letters (S$0- is SO-)."""
    line = re.sub(r"^[^A-Za-z0-9$]+|[^A-Za-z0-9)]+$", "", line)
    def letters(m):
        p = m[1].replace("S$", "S").replace("$", "S").replace("0", "O")
        return f"{p}-{m[2]}"
    return re.sub(r"(?<![\w$])([A-Z$0]{2,3})-{1,2}(\d{4})\b", letters, line)


def erase_ruling(gray):
    """Removes table borders, which otherwise get read as characters. Only long straight strokes count."""
    ink = cv2.threshold(np.array(gray), 160, 255, cv2.THRESH_BINARY_INV)[1]
    lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (60, 1)))
    lines |= cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 32)))
    if not lines.any():
        return gray
    out = np.array(gray)
    out[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 255
    return Image.fromarray(out)


def _ocr(image, scale=1):
    image = erase_ruling(ImageOps.grayscale(image).filter(ImageFilter.MedianFilter(3)))
    if scale != 1:
        image = image.resize((image.width * scale, image.height * scale), Image.BICUBIC)
    d = pytesseract.image_to_data(image, config="--psm 6", output_type=pytesseract.Output.DICT)
    rows = {}
    for i, word in enumerate(d["text"]):
        if word.strip():
            rows.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append((word, float(d["conf"][i])))
    out = [(clean(" ".join(w for w, _ in r)), min((c for w, c in r if any(ch.isalnum() for ch in w)), default=0) / 100) for r in rows.values()]
    return [(t, c) for t, c in out if t]


def read_pdf(data: bytes):
    """Returns (source, lines, second reading). A scanned page is read twice, at two sizes."""
    out, again, source = [], [], "pdf"
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages[:10]:
            text = page.extract_text() or ""
            if text.strip():
                rows = [(line, 1.0) for line in text.splitlines()]
                out, again = out + rows, again + rows
            else:
                source = "fax"
                out += _ocr(page.to_image(resolution=150).original, scale=2)
                again += _ocr(page.to_image(resolution=200).original)
    return source, out, again


def read_email(data: bytes):
    """Returns messages oldest first, each as lines. Quoted history is dropped so it is not counted twice."""
    msg = email.message_from_bytes(data, policy=policy.default)
    body = msg.get_body(preferencelist=("plain",))
    text = body.get_content() if body else ""
    parts = re.split(r"^-{3,}\s*(?:Original Message|Next message)\s*-{3,}\s*$", text, flags=re.M)
    return "email", [[(l.strip(), 1.0) for l in p.splitlines() if l.strip() and not l.lstrip().startswith(">")] for p in parts]
