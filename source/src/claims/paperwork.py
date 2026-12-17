"""Reads scanned claim packets: image-only PDFs from the shop copier."""
from collections import Counter
from dataclasses import dataclass, field
import re

# 150 dpi read every claim form field in testing; 300 dpi misread a plate 8 as B.
DPI = 150
FIELDS = {"claim": "claim number", "insured": "insured name", "plate": "plate",
          "vin": "VIN", "odometer": "odometer"}
LABELS = {"claim": "CLAIMNUMBER", "insured": "INSURED", "plate": "PLATE",
          "vin": "VIN", "odometer": "ODOMETER"}
# A till receipt needs the terminal's approval plus other card terminal wording.
# Invoices can say "Visa" or "Customer copy", but never carry an approval code.
APPROVAL = ("APPROVED", "APPRCODE", "AUTHCODE", "AUTH#")
TERMINAL = ("MERCHANTCOPY", "CUSTOMERCOPY", "CARDHOLDER", "AID:A0", "BATCH#", "TRACE",
            "INTERAC", "VISA", "MASTERCARD", "AMEX", "SIGNATURENOTREQUIRED", "VERIFIEDBYPIN")
DECLINED = ("DECLINED", "NOTCOMPLETED", "CANCELLED", "NOTAPPROVED")
# Packing slips: the supplier's name and its delivery document's title on one page.
SUPPLIERS = {
    "IGD": (("INDEPENDENTGLASSDISTRIBUTORS", "IGDGLASS"),
            ("SALESORDER", "PICKINGTICKET", "PACKINGSLIP")),
    "Can-Am": (("CAN-AM",), ("PACKINGSLIP",)),
    "Vanfax": (("VANFAX", "VANTAX", "BELRON"), ("PACKINGSLIP",)),
    "Fort Motors": (("FORTMOTORS",), ("PARTSINVOICE",)),
    "Weissach": (("WEISSACH",), ("PARTSINVOICE",)),
}


@dataclass
class Line:
    text: str
    x: float
    y: float
    w: float
    h: float
    score: float


@dataclass
class ClaimForm:
    page: int
    claim: str = ""
    insured: str = ""
    plate: str = ""
    vin: str = ""
    odometer: str = ""


@dataclass
class Claim:
    claim: str = ""
    insured: str = ""
    last_name: str = ""
    plate: str = ""
    vin: str = ""
    odometer: str = ""
    pages: list = field(default_factory=list)
    receipts: list = field(default_factory=list)
    slips: list = field(default_factory=list)
    declined: list = field(default_factory=list)
    conflicts: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)


def squash(text):
    return re.sub(r"\s+", "", text.upper())


def make_ocr():
    from rapidocr_onnxruntime import RapidOCR
    from shared.ocr import rapid_settings
    return RapidOCR(**rapid_settings())


def pack_lines(lines):
    return [[line.text, line.x, line.y, line.w, line.h, line.score] for line in lines]


def unpack_lines(rows):
    return [Line(text, x, y, w, h, score) for text, x, y, w, h, score in rows]


def ocr_lines(frame, ocr):
    """Lines of text, the share of boxes taller than wide, and the raw boxes."""
    import numpy as np
    h, w = frame.shape[:2]
    result, _ = ocr(frame)
    lines, raw, tall = [], [], 0
    for box, text, score in result or []:
        pts = np.array(box)
        x, y = pts.min(axis=0)
        bw, bh = np.ptp(pts, axis=0)
        tall += bh > bw
        lines.append(Line(text, x/w, y/h, bw/w, bh/h, float(score)))
        raw.append((box, text, score))
    return lines, (tall / len(lines) if lines else 0), raw


def clarity(lines):
    return sum(len(line.text) for line in lines if line.score >= .8)


def read_page(frame, ocr):
    import cv2
    from shared.orientation import suggested_turn
    lines, tall, raw = ocr_lines(frame, ocr)
    if tall > .5:
        # Sideways scan: turn once, the way the first boxes lean, and keep the clearer read.
        turn = {"ccw": cv2.ROTATE_90_COUNTERCLOCKWISE,
                "cw": cv2.ROTATE_90_CLOCKWISE}[suggested_turn(raw)]
        turned, _, _ = ocr_lines(cv2.rotate(frame, turn), ocr)
        lines = max([lines, turned], key=clarity)
    return lines


def read_packet(path, progress=lambda *args: None, ocr=None):
    """OCR every page of one PDF. Returns one list of Lines per page."""
    import cv2
    import numpy as np
    import pypdfium2 as pdfium
    from shared.readings import get_store
    store = get_store()
    cached = store.get(path, "claim-pdf")
    if cached is not None:
        pages = [unpack_lines(rows) for rows in cached]
        for n in range(1, len(pages) + 1):
            progress(n, len(pages), f"{path.name} page {n}")
        return pages
    ocr = ocr or make_ocr()
    pdf = pdfium.PdfDocument(str(path))
    try:
        pages = []
        for n, page in enumerate(pdf, 1):
            image = page.render(scale=DPI/72).to_pil().convert("RGB")
            pages.append(read_page(cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR), ocr))
            progress(n, len(pdf), f"{path.name} page {n}")
        store.put(path, "claim-pdf", [pack_lines(lines) for lines in pages])
        return pages
    finally:
        pdf.close()


def labelled(lines, label):
    """The text after 'Label:' on the same line, or the nearest line to its right."""
    for line in lines:
        if not re.fullmatch(label + r"(?::.*)?", squash(line.text)):
            continue
        rest = line.text.partition(":")[2].strip()
        if rest:
            return rest
        middle = line.y + line.h/2
        row = [o for o in lines if o is not line and o.x >= line.x + line.w - .01
               and abs(o.y + o.h/2 - middle) <= .6*max(o.h, line.h)]
        nearest = min(row, key=lambda o: o.x, default=None)
        return nearest.text.strip() if nearest else ""
    return ""


def is_claim_form(lines):
    text = {squash(line.text) for line in lines}
    return (any(re.fullmatch(r"CLAIMNUMBER(?::.*)?", t) for t in text)
            and any("GLASSCLAIMREPORTANDPAYMENT" in t or t == "GLASSCLAIMINFORMATION"
                    for t in text))


def vin_check_digit_ok(vin):
    values = {**{str(d): d for d in range(10)},
              **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))),
              "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
    weights = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        return False
    total = sum(values[c]*w for c, w in zip(vin, weights)) % 11
    return vin[8] == ("X" if total == 10 else str(total))


def clean(key, value):
    if key == "claim":
        value = re.sub(r"[^A-Z0-9-]", "", value.upper())
        return value if re.fullmatch(r"[A-Z0-9][A-Z0-9-]{3,15}", value) and re.search(r"\d", value) else ""
    if key == "insured":
        value = re.sub(r"\s*,\s*", ", ", " ".join(value.split()))
        return value if re.search(r"[A-Za-z]", value) and ":" not in value else ""
    if key == "plate":
        value = re.sub(r"[^A-Z0-9]", "", value.upper())
        return value if 2 <= len(value) <= 8 else ""
    if key == "vin":
        # VINs never use I, O or Q, so those are OCR misreads of 1 and 0.
        value = re.sub(r"[^A-Z0-9]", "", value.upper()).translate(str.maketrans("IOQ", "100"))
        return value if len(value) == 17 else ""
    value = re.sub(r"[\s,]|KM$", "", value.upper())
    return value if re.fullmatch(r"\d{1,7}(?:\.\d)?", value) else ""


def claim_form(lines, page):
    form = ClaimForm(page)
    for key, label in LABELS.items():
        setattr(form, key, clean(key, labelled(lines, label)))
    return form


def last_name(insured):
    name, comma, _ = insured.partition(",")
    return name.strip().title() if comma else insured.title()


def combine(forms):
    """One Claim from every claim form page in a packet. Disagreement is flagged, not resolved."""
    claim = Claim(pages=[f.page for f in forms])
    if not forms:
        claim.problems.append("No ICBC claim form found in this PDF.")
        return claim
    for key, name in FIELDS.items():
        found = [(f.page, getattr(f, key)) for f in forms if getattr(f, key)]
        if key == "vin" and any(vin_check_digit_ok(v) for _, v in found):
            found = [(p, v) for p, v in found if vin_check_digit_ok(v)]
        if not found:
            claim.problems.append(f"Could not read the {name} on the claim form.")
            continue
        counts = Counter(v for _, v in found)
        setattr(claim, key, max(counts, key=counts.get))
        if len(counts) > 1:
            seen = ", ".join(f"{v} (page {p})" for p, v in found)
            claim.conflicts[key] = seen
            if key == "claim":
                claim.problems.append(f"This PDF may hold more than one claim: {seen}.")
            else:
                claim.problems.append(f"Claim form pages disagree on the {name}: {seen}.")
    if claim.vin and not vin_check_digit_ok(claim.vin):
        claim.problems.append(f"VIN {claim.vin} fails its check digit. Compare it with the form.")
    if claim.insured:
        claim.last_name = last_name(claim.insured)
        if "," not in claim.insured:
            claim.problems.append(f"Insured name '{claim.insured}' has no comma. Check the last name.")
    return claim


def read_claim(pages):
    """The claim from a packet's OCR pages (1-based page numbers)."""
    return combine([claim_form(lines, n) for n, lines in enumerate(pages, 1)
                    if is_claim_form(lines)])


def receipt_status(lines):
    """'approved', 'declined' or '' for a page."""
    text = "".join(squash(line.text) for line in lines)
    if not any(k in text for k in APPROVAL) or sum(k in text for k in TERMINAL) < 2:
        return ""
    return "declined" if any(k in text for k in DECLINED) else "approved"


def slip_supplier(lines):
    text = "".join(squash(line.text) for line in lines)
    return next((name for name, (names, titles) in SUPPLIERS.items()
                 if any(k in text for k in names) and any(k in text for k in titles)), "")


def check_packet(pages):
    """The claim plus its till receipt and packing slip pages. Anything missing is a problem."""
    claim = read_claim(pages)
    for n, lines in enumerate(pages, 1):
        status = receipt_status(lines)
        if status == "approved":
            claim.receipts.append(n)
        elif status == "declined":
            claim.declined.append(n)
            claim.problems.append(f"The card receipt on page {n} looks declined or cancelled.")
        supplier = slip_supplier(lines)
        if supplier:
            claim.slips.append((n, supplier))
    if not claim.receipts:
        claim.problems.append("No approved till receipt found.")
    if not claim.slips:
        claim.problems.append("No supplier packing slip found.")
    return claim
