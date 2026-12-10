from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import csv
import hashlib
import os
import re
import shutil
import tempfile
from PIL import Image
from sorter.review import Review


@dataclass
class Photo:
    path: Path
    captured: str
    fingerprint: tuple
    start: bool = False
    name: str = ""
    note: str = ""


def stamp(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns, s.st_dev, s.st_ino


def discover(root):
    photos = []
    other_types = set()
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in {".jpg", ".jpeg"}:
            if p.suffix:
                other_types.add(p.suffix.lower())
            continue
        if p.resolve() != p or any(a.is_symlink() for a in p.parents):
            raise ValueError(f"Linked photo path: {p}")
        with Image.open(p) as im:
            exif = im.getexif()
            captured = exif.get_ifd(34665).get(36867) or exif.get(36867) or exif.get(306)
        try:
            captured = datetime.strptime(str(captured), "%Y:%m:%d %H:%M:%S").isoformat()
        except ValueError:
            captured = ""
        photos.append(Photo(p, captured, stamp(p)))
    if not photos:
        found = ", ".join(sorted(other_types)[:8])
        detail = f" Other file types found: {found}." if found else ""
        raise ValueError(f"No JPG or JPEG photos found in {root} or its subfolders.{detail}")
    # For mixed metadata, use one consistent camera sequence across the batch.
    use_clock = all(p.captured for p in photos)
    photos.sort(key=lambda p: (p.captured if use_clock else "", str(p.path.relative_to(root)).casefold()))
    return photos, use_clock


def plate_name(s):
    s = s.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9 -]{0,30}", s) or s in {
        "CON","PRN","AUX","NUL", *(f"{k}{i}" for k in ("COM","LPT") for i in range(1,10))
    }:
        raise ValueError("Enter a plate or job label using letters, digits, spaces or hyphens.")
    return s


def export_folder_name(job):
    if not job.custom_name:
        return plate_name(job.name)
    # Keep the chosen display name. Only the exported directory has to fit Windows.
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", job.name).strip()
    name = name.encode("utf-16-le")[:400].decode("utf-16-le", errors="ignore").rstrip(" .") or "_"
    device = name.partition(".")[0].rstrip().upper()
    if (device in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
            or re.fullmatch(r"(?:COM|LPT)[1-9¹²³]", device)
            or name.casefold() == "verified.csv"):
        name = "_" + name
    return name


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def unique_dir(root, label):
    for i in range(1, 100000):
        path = root / (label if i == 1 else f"{label}_{i:02d}")
        try:
            path.mkdir()
            return path
        except FileExistsError:
            continue
    raise ValueError("Too many folders with the same name.")


def export(photos, root, dest, progress=lambda *args: None, review=None):
    root, dest = root.resolve(), dest.resolve()
    if dest.is_relative_to(root) or root.is_relative_to(dest):
        raise ValueError("Choose a separate export folder outside the import tree.")
    if not photos or (review is None and not photos[0].start):
        raise ValueError("The first photo must split a job.")
    if review is None:
        review = Review(photos)
    assignments = review.assignments(len(photos))
    names = {job: export_folder_name(job) for job in review.jobs}
    # One atomic rename publishes the entire verified batch on the destination volume.
    stage = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=dest))
    records = []
    try:
        folders = {job: unique_dir(stage, name) for job, name in names.items()}
        for n, p in enumerate(photos, 1):
            group = folders[assignments[n-1]]
            target = group / p.path.name
            i = 1
            while target.exists():
                i += 1
                target = group / f"{p.path.stem}_{i:02d}{p.path.suffix}"
            if p.fingerprint != stamp(p.path):
                raise ValueError(f"Source changed since import: {p.path.name}")
            shutil.copy2(p.path, target)
            digest = sha(p.path)
            if sha(target) != digest or stamp(p.path) != p.fingerprint:
                raise IOError(f"Verification failed: {p.path.name}")
            records.append((p.path, target.relative_to(stage), digest))
            progress(n, len(photos), f"Verified {p.path.name}")
        with (stage / "verified.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Source relative path", "Export relative path", "SHA-256"])
            writer.writerows((str(s.relative_to(root)), str(t), h) for s,t,h in records)
        batch = dest / ("Batch-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + stage.name[-8:])
        stage.rename(batch)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return batch, [(s, batch/t, h) for s,t,h in records]


def removable(root):
    if os.name != "nt":
        return False
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(str(root.resolve().anchor)) == 2


def clear_card(root, records, photos, cleared=None):
    if not records or not removable(root):
        raise ValueError("Select a removable SD card for clearing.")
    originals = {p.path:p.fingerprint for p in photos}
    if set(originals) != {s for s,_,_ in records}:
        raise ValueError("The verified list does not match the import.")
    def check(s,t,h):
        if not s.resolve().is_relative_to(root.resolve()) or t.resolve().anchor == root.resolve().anchor:
            raise ValueError("The export must be on another drive.")
        if originals[s] != stamp(s) or sha(s) != h or sha(t) != h:
            raise ValueError(f"Changed file: {s.name}. Clearing stopped.")
    if cleared is None:
        cleared = set()
    pending = [record for record in records if record[0] not in cleared]
    for s,t,h in pending:
        check(s,t,h)
    try:
        for s,t,h in pending:
            check(s,t,h)
            s.unlink()
            cleared.add(s)
    except Exception as exc:
        raise IOError(f"Cleared {len(cleared)} of {len(records)} files. {exc}") from exc
    return len(cleared)
