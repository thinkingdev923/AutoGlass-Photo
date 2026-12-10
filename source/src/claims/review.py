"""Staff review of one claim: rows to check, corrections and the choice of job folder."""
from dataclasses import dataclass, field
from pathlib import Path
from claims.matching import Visit, compare_odometer, compare_vin, match_claim, plate_key
from claims.paperwork import vin_check_digit_ok


@dataclass
class Row:
    key: str
    name: str
    form: str
    evidence: str
    status: str  # ok, check, accepted or missing
    message: str = ""


@dataclass
class ClaimReview:
    """Staff review of one claim PDF. Corrections sit beside the original reading."""
    path: Path
    fingerprint: tuple
    claim: object = None
    page_count: int = 0
    visits: list = field(default_factory=list)
    visit: Visit = None
    edits: dict = field(default_factory=dict)
    accepted: set = field(default_factory=set)
    error: str = ""
    filed: Path = None

    def value(self, key):
        return self.edits.get(key, getattr(self.claim, key))

    def receipts(self):
        return self.edits.get("receipt", self.claim.receipts)

    def slips(self):
        return self.edits.get("slip", self.claim.slips)

    def effective_claim(self):
        from dataclasses import replace
        return replace(self.claim, **{k: self.value(k) for k in FIELD_NAMES})

    def edit(self, key, value):
        self.edits[key] = value
        self.accepted.discard(key)

    def accept(self, key):
        if next(r for r in self.rows() if r.key == key).status == "check":
            self.accepted.add(key)

    def choose(self, visit):
        self.visit = visit
        self.accepted -= {"plate", "vin", "odometer"}

    def set_visits(self, visits):
        """New candidate folders. One VIN match, or a single folder, is suggested."""
        self.visits = visits
        vin = self.value("vin")
        matching = [v for v in visits if vin and vin in {x for _, x in v.vins}]
        self.choose(matching[0] if len(matching) == 1 else visits[0] if len(visits) == 1 else None)

    def rows(self):
        c, v = self.claim, self.visit
        rows = []

        def add(key, form, evidence, problem, can_accept=True):
            status = ("ok" if not problem else "accepted" if can_accept and key in self.accepted
                      else "check" if can_accept else "missing")
            rows.append(Row(key, FIELD_NAMES.get(key, ROW_NAMES.get(key)), form, evidence,
                            status, problem))

        def form_problem(key):
            if not self.value(key):
                return f"Could not read the {FIELD_NAMES[key].lower()}. Enter it from the form."
            if key not in self.edits and key in c.conflicts:
                if key == "claim":
                    return f"This PDF may hold more than one claim: {c.conflicts[key]}."
                return f"Claim form pages disagree on the {FIELD_NAMES[key].lower()}: {c.conflicts[key]}."
            return ""

        for key in ("claim", "last_name", "plate", "vin", "odometer"):
            value, problem, evidence = self.value(key), form_problem(key), ""
            if key == "last_name":
                evidence = f"Insured: {c.insured}" if c.insured else ""
                if not problem and "last_name" not in self.edits:
                    if "insured" in c.conflicts:
                        problem = f"Claim form pages disagree on the insured name: {c.conflicts['insured']}."
                    elif c.insured and "," not in c.insured:
                        problem = f"Insured name '{c.insured}' has no comma. Check the last name."
            elif key == "plate" and v:
                evidence = f"Folder {v.plate}"
                if not problem and v.plate != value:
                    problem = (f"Plate matched by look-alike characters only: form {value}, folder {v.plate}."
                               if plate_key(v.plate) == plate_key(value) else
                               f"The job folder's plate {v.plate} differs from the form's {value}.")
            elif key == "vin":
                evidence = ", ".join(x for _, x in v.vins) if v else ""
                if not problem and not vin_check_digit_ok(value):
                    problem = f"VIN {value} fails its check digit. Compare it with the form."
                if not problem and v:
                    problem = compare_vin(value, v.vins)[1]
            elif key == "odometer" and v:
                evidence = ", ".join(x for _, x in v.odometers)
                if not problem:
                    problem = compare_odometer(value, v.odometers)[1]
            add(key, value, evidence, problem, can_accept=bool(value))

        receipts = self.receipts()
        declined = f" Page {', '.join(map(str, c.declined))} looks declined." if c.declined else ""
        add("receipt", ", ".join(f"Page {p}" for p in receipts),
            "Marked by staff" if "receipt" in self.edits and receipts else "",
            "" if receipts else "No approved till receipt found. Mark its page if it is there." + declined,
            can_accept=False)
        slips = self.slips()
        add("slip", ", ".join(f"Page {p} · {s}" for p, s in slips), "",
            "" if slips else "No supplier packing slip found. Mark its page if it is there.",
            can_accept=False)
        if v:
            add("visit", "", f"{v.folder.parent.name} / {v.folder.name}", "")
        elif self.visits:
            add("visit", "", "", f"Choose the job folder ({len(self.visits)} found).", can_accept=False)
        else:
            add("visit", "", "", f"No exported job folder found for plate {self.value('plate') or '?'}.",
                can_accept=False)
        return rows

    def ready(self):
        return not self.error and self.is_claim() and all(r.status in ("ok", "accepted") for r in self.rows())

    def is_claim(self):
        return bool(self.claim and self.claim.pages)

    def summary(self):
        if self.error:
            return "Could not read"
        if self.filed:
            return "Filed"
        if not self.is_claim():
            return "No claim form found"
        if self.ready():
            return "Ready to file"
        count = sum(r.status not in ("ok", "accepted") for r in self.rows())
        return f"Needs review · {count} to check"

    def title(self):
        if self.error or not self.is_claim():
            return self.path.name
        return f"{self.value('claim') or 'No claim number'} - {self.value('last_name') or '?'}"


FIELD_NAMES = {"claim": "Claim number", "last_name": "Last name", "plate": "Plate",
               "vin": "VIN", "odometer": "Odometer"}
ROW_NAMES = {"receipt": "Till receipt", "slip": "Packing slip", "visit": "Job folder"}


def scan_claims(folder, exports, known, progress=lambda *args: None, ocr=None):
    """A review for every PDF in the folder. Unchanged PDFs keep their review and staff edits;
    claims without a job folder look again, since photos may have been exported since."""
    from claims.paperwork import check_packet, make_ocr, read_packet
    from sorter.workflow import stamp
    pdfs = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    reviews = []
    for i, pdf in enumerate(pdfs):
        def report(n, total, message, i=i):
            progress(i, len(pdfs), message)
        review = known.get(pdf)
        if review is None or review.fingerprint != stamp(pdf):
            review = ClaimReview(pdf, stamp(pdf))
            try:
                ocr = ocr or make_ocr()
                pages = read_packet(pdf, report, ocr)
                review.claim, review.page_count = check_packet(pages), len(pages)
            except Exception as exc:
                review.error = f"Could not read this PDF: {exc}"
        if review.is_claim() and not review.visits:
            review.error = ""
            try:
                ocr = ocr or make_ocr()
                review.set_visits(match_claim(review.effective_claim(), exports, ocr, report))
            except Exception as exc:
                review.error = f"Could not check the job photos: {exc}"
        reviews.append(review)
        progress(i + 1, len(pdfs), pdf.name)
    # PDFs without a claim form, such as loose supplier slips, go after the claims.
    return sorted(reviews, key=lambda r: not (r.error or r.is_claim()))
