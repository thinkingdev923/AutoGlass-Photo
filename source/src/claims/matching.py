"""Finds the exported job folders for a claim and checks their VIN and odometer photos."""
from dataclasses import dataclass, field
from pathlib import Path
import re
from claims.paperwork import pack_lines, read_page, unpack_lines, vin_check_digit_ok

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
    # suggested: the plate search found this folder. read: its photos were checked.
    suggested: bool = True
    read: bool = True


def plate_key(plate):
    return re.sub(r"[^A-Z0-9]", "", plate.upper()).translate(LOOKALIKE)


def folder_plate(name):
    """The plate in an exported job folder name: 9958GP_02 is a second 9958GP job."""
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"_\d{2,}$", "", name).upper())


def _jpeg(path):
    return path.suffix.lower() in {".jpg", ".jpeg"}


def _subdirs(folder):
    try:
        return [p for p in sorted(folder.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return []


def _job_dirs(folder):
    """Subfolders that hold photos. Hidden staging folders are not jobs."""
    jobs = []
    for job in _subdirs(folder):
        try:
            photos = any(_jpeg(p) for p in job.iterdir() if p.is_file())
        except OSError:
            continue
        if photos:
            jobs.append(job)
    return jobs


def job_folders(root):
    """Job folders of every published export batch, newest batch first.

    The usual export folder contains Batch-* directories. Choosing one of
    those batches, a folder of job folders, or a single job folder of JPEGs
    is the same set of jobs.
    """
    root = Path(root)
    if not root.is_dir():
        return []
    batches = sorted((p for p in _subdirs(root) if p.name.startswith("Batch-")),
                     key=lambda p: p.name, reverse=True)
    if batches:
        return [job for batch in batches for job in _subdirs(batch)]
    jobs = _job_dirs(root)
    if jobs:
        return jobs
    try:
        if any(_jpeg(p) for p in root.iterdir() if p.is_file()):
            return [root]
    except OSError:
        return []
    return []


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


def lines_from_sort_cache(raw, width, height):
    """Turn a saved sorting OCR into claim lines. Boxes were stored in pixels."""
    import numpy as np
    from claims.paperwork import Line
    lines = []
    for box, text, score in raw:
        pts = np.asarray(box, dtype=float)
        x, y = pts.min(axis=0)
        bw, bh = np.ptp(pts, axis=0)
        lines.append(Line(str(text), float(x) / width, float(y) / height,
                          float(bw) / width, float(bh) / height, float(score)))
    return lines


def read_photos(folder, ocr, progress=lambda *args: None):
    """VINs and odometer readings found in a job folder's photos, with the photo names."""
    from shared.readings import get_store
    from sorter.recognition import load_frame
    store = get_store()
    photos = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg"})
    vins, odometers = [], []
    for n, photo in enumerate(photos, 1):
        cached = store.get(photo, "claim-photo")
        if cached is not None:
            lines = unpack_lines(cached)
        else:
            sorted_raw = store.get(photo, "sort-photo")
            if sorted_raw is not None:
                frame = load_frame(photo)
                h, w = frame.shape[:2]
                lines = lines_from_sort_cache(sorted_raw, w, h)
            else:
                lines = read_page(load_frame(photo), ocr)
            store.put(photo, "claim-photo", pack_lines(lines))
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


def claim_visits(claim, root, ocr, progress=lambda *args: None):
    """Plate matches first, then every other job folder so staff can choose one."""
    visits = match_claim(claim, root, ocr, progress)
    known = {v.folder.resolve() for v in visits}
    plate = re.sub(r"[^A-Z0-9]", "", (claim.plate or "").upper())
    for job in job_folders(root):
        if job.resolve() in known:
            continue
        name = folder_plate(job.name)
        visits.append(Visit(job, name, name == plate, suggested=False, read=False))
    return visits
