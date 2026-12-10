"""Files a reviewed claim as a verified "Claim number - Last name" folder."""
from pathlib import Path


def claim_folder_name(review):
    """'Claim number - Last name', made safe for a Windows folder."""
    from sorter.review import Job
    from sorter.workflow import export_folder_name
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
    from sorter.workflow import sha, stamp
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
