"""Matches a claim from the paperwork to the job folders the sorter exported."""
from dataclasses import dataclass, field
from pathlib import Path
import re
from paperwork import read_page, vin_check_digit_ok

# Characters OCR confuses on plates and forms. Each maps to its digit look-alike.
LOOKALIKE = str.maketrans("OQDILZSBG", "000112586")


@dataclass
class Visit:
    folder: Path
    plate: str
    exact: bool
    vins: list = field(default_factory=list)
    odometers: list = field(default_factory=list)
    vin_status: str = ""
    odometer_status: str = ""
    problems: list = field(default_factory=list)


def plate_key(plate):
    return re.sub(r"[^A-Z0-9]", "", plate.upper()).translate(LOOKALIKE)


def folder_plate(name):
    """The plate in an exported job folder name: 9958GP_02 is a second 9958GP job."""
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"_\d{2,}$", "", name).upper())


def job_folders(root):
    """Job folders of every published export batch, newest batch first."""
    batches = sorted((p for p in Path(root).glob("Batch-*") if p.is_dir()),
                     key=lambda p: p.name, reverse=True)
    return [job for batch in batches for job in sorted(batch.iterdir()) if job.is_dir()]


def find_visits(root, plate):
    """Job folders for a plate. Exact matches come first, then look-alike ones."""
    wanted = re.sub(r"[^A-Z0-9]", "", plate.upper())
    if not wanted:
        return []
    visits = [Visit(job, folder_plate(job.name), folder_plate(job.name) == wanted)
              for job in job_folders(root)
              if plate_key(folder_plate(job.name)) == plate_key(wanted)]
    return sorted(visits, key=lambda v: not v.exact)


def photo_vins(lines):
    """17-character codes printed after 'VIN' or passing the VIN check digit."""
    vins = []
    for line in lines:
        text = re.sub(r"[^A-Z0-9]", "", line.text.upper())
        labelled = text.startswith("VIN") and len(text) == 20
        text = text[3:] if labelled else text
        # VINs never use I, O or Q, so those are OCR misreads of 1 and 0.
        text = text.translate(str.maketrans("IOQ", "100"))
        if len(text) == 17 and (labelled or vin_check_digit_ok(text)):
            vins.append(text)
    return vins


def photo_odometers(lines):
    """Readings shown with a km or mi unit, or after ODO: 057891.7km reads as 57891.7."""
    readings = []
    for line in lines:
        text = re.sub(r"(?<=\d)[,\s](?=\d{3}\b)", "", line.text.upper())
        found = (re.findall(r"(\d{3,7}(?:\.\d)?)\s*(?:KM|MI)\b", text)
                 + re.findall(r"ODO\w*\W*(\d{3,7}(?:\.\d)?)", text))
        readings += dict.fromkeys(value.lstrip("0") or "0" for value in found)
    return readings


def read_photos(folder, ocr, progress=lambda *args: None):
    """VINs and odometer readings found in a job folder's photos, with the photo names."""
    from recognition import load_frame
    photos = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg"})
    vins, odometers = [], []
    for n, photo in enumerate(photos, 1):
        lines = read_page(load_frame(photo), ocr)
        vins += [(photo.name, v) for v in photo_vins(lines)]
        odometers += [(photo.name, o) for o in photo_odometers(lines)]
        progress(n, len(photos), f"{folder.name}/{photo.name}")
    return vins, odometers


def compare_vin(claim_vin, vins):
    if not vins:
        return "unread", "Could not read a VIN in this job's photos."
    if claim_vin in {v for _, v in vins}:
        return "match", ""
    seen = ", ".join(f"{v} ({name})" for name, v in vins)
    checked = [v for _, v in vins if vin_check_digit_ok(v)]
    if checked:
        return "mismatch", f"VIN on the form ({claim_vin or 'not read'}) differs from the photos: {seen}."
    return "unread", f"VIN in the photos is unclear: {seen}. Compare it with the form."


def compare_odometer(claim_odometer, odometers):
    if not odometers:
        return "unread", "Could not read the odometer in this job's photos."
    readings = {o for _, o in odometers}
    if claim_odometer in readings:
        return "match", ""
    seen = ", ".join(f"{o} ({name})" for name, o in odometers)
    if claim_odometer and any(int(float(o)) == int(float(claim_odometer)) for o in readings):
        # The shop has not yet confirmed whether whole-km agreement is a match.
        return "whole_km", f"Odometer agrees to the whole km only: form {claim_odometer}, photos {seen}."
    return "mismatch", f"Odometer on the form ({claim_odometer or 'not read'}) differs from the photos: {seen}."


def check_visit(visit, claim, ocr, progress=lambda *args: None):
    visit.vins, visit.odometers = read_photos(visit.folder, ocr, progress)
    visit.vin_status, vin_problem = compare_vin(claim.vin, visit.vins)
    visit.odometer_status, odometer_problem = compare_odometer(claim.odometer, visit.odometers)
    visit.problems = [p for p in (vin_problem, odometer_problem) if p]
    if not visit.exact:
        visit.problems.insert(0, f"Plate matched by look-alike characters only: "
                                 f"form {claim.plate}, folder {visit.plate}.")
    return visit


def match_claim(claim, root, ocr, progress=lambda *args: None):
    """Every job folder for the claim's plate, each checked against the claim's VIN and odometer."""
    visits = find_visits(root, claim.plate)
    for visit in visits:
        check_visit(visit, claim, ocr, progress)
    return visits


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
    from paperwork import check_packet, make_ocr, read_packet
    from workflow import stamp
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


def claim_folder_name(review):
    """'Claim number - Last name', made safe for a Windows folder."""
    from review import Job
    from workflow import export_folder_name
    return export_folder_name(Job(f"{review.value('claim')} - {review.value('last_name')}", [], True))


def filed_folder(review, root):
    """The folder this claim number was already filed in, if any."""
    claim = review.value("claim") if review.is_claim() else ""
    if not claim or not Path(root).is_dir():
        return None
    return next((p for p in sorted(Path(root).iterdir())
                 if p.is_dir() and p.name.startswith(f"{claim} - ")), None)


def file_claim(review, root, progress=lambda *args: None):
    """Copy a ready claim's PDF and its chosen job photos into 'Claim number - Last name'.
    Copies are checked by SHA-256 in a hidden folder that one rename then publishes.
    Sources are never changed and an earlier filing is never overwritten."""
    import csv
    import shutil
    import tempfile
    from workflow import sha, stamp
    root = Path(root)
    if not review.ready():
        raise ValueError("This claim still needs review before it can be filed.")
    existing = filed_folder(review, root)
    if existing:
        raise ValueError(f"Claim {review.value('claim')} is already filed in {existing}.")
    if stamp(review.path) != review.fingerprint:
        raise ValueError(f"{review.path.name} changed since it was scanned. Scan the claims again.")
    photos = sorted(p for p in review.visit.folder.iterdir() if p.is_file())
    sources = [review.path, *photos]
    before = {p: stamp(p) for p in sources}
    target = root / claim_folder_name(review)
    stage = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=root))
    try:
        records = []
        for n, source in enumerate(sources, 1):
            copy = stage / source.name
            shutil.copy2(source, copy)
            digest = sha(source)
            if sha(copy) != digest or stamp(source) != before[source]:
                raise IOError(f"Verification failed: {source.name}")
            records.append((source, copy.name, digest))
            progress(n, len(sources), f"Verified {source.name}")
        with (stage / "verified.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Source path", "Filed path", "SHA-256"])
            writer.writerows((str(s), t, h) for s, t, h in records)
        # What staff saw and decided, including any reading they corrected.
        with (stage / "claim-review.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Check", "Claim form", "Photos and packet", "Status", "Note",
                             "Original reading"])
            for row in review.rows():
                original = ""
                if row.key in ("receipt", "slip") and row.key in review.edits:
                    original = "Marked by staff"
                elif row.key in review.edits:
                    original = getattr(review.claim, row.key) or "Not read"
                writer.writerow([row.name, row.form, row.evidence, row.status, row.message, original])
        if filed_folder(review, root) or target.exists():
            raise ValueError(f"Claim {review.value('claim')} was filed by someone else meanwhile.")
        stage.rename(target)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    review.filed = target
    return target
