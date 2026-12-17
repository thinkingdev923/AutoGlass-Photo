"""Remembers an OCR reading for a file of a given size and modified time.

Staff corrections are not stored here. A review keeps those itself, and a
changed file misses this cache because its size or modified time changed.

The same claim or photo is recognized by its name, size and modified time, not
by the folder it sits in. A copy that keeps those values reuses the reading.
Claim PDFs are also remembered by their content hash, so a copy with a new
modified time still matches.
"""
from pathlib import Path
import hashlib
import json
import os

_store = None


def cache_folder():
    chosen = os.environ.get("PHOTOSORTER_READINGS")
    if chosen:
        return Path(chosen)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Autoglass Photo Sorter" / "readings"


def reset_store():
    global _store
    _store = None


def get_store():
    global _store
    folder = cache_folder()
    if _store is None or _store.folder != folder:
        _store = ReadingStore(folder)
    return _store


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class ReadingStore:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.file = self.folder / "readings.json"
        self._data = None

    def _stamp_key(self, path, kind):
        path = Path(path)
        stat = path.stat()
        return f"{kind}\n{stat.st_size}\n{stat.st_mtime_ns}\n{path.name}"

    def _hash_key(self, kind, digest):
        return f"{kind}\nsha256:{digest}"

    def _load(self):
        if self._data is not None:
            return self._data
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        kept = {}
        for key, value in raw.items():
            parts = str(key).split("\n", 3)
            if len(parts) != 4:
                # Content-hash keys have only two fields after the kind split above fails
                # for "kind\nsha256:hex"; accept those explicitly.
                bits = str(key).split("\n", 1)
                if len(bits) == 2 and bits[1].startswith("sha256:"):
                    kept[key] = value
                continue
            kind, size, mtime, tail = parts
            if tail.startswith("sha256:"):
                kept[key] = value
                continue
            if "\\" in tail or "/" in tail:
                # Older builds keyed by the full path. Keep the reading under the
                # file name so the same claim in another folder still matches.
                kept[f"{kind}\n{size}\n{mtime}\n{Path(tail).name}"] = value
            else:
                kept[key] = value
        self._data = kept
        return self._data

    def _remember_hash(self, data, path, kind, reading):
        hashed = self._hash_key(kind, file_digest(path))
        if hashed in data:
            return False
        data[hashed] = reading
        return True

    def get(self, path, kind):
        try:
            data = self._load()
            stamped = self._stamp_key(path, kind)
            if stamped in data:
                reading = data[stamped]
                # Fill in the content key the first time this claim is reused, so a
                # later copy with a new modified time still finds it.
                if kind == "claim-pdf" and self._remember_hash(data, path, kind, reading):
                    self._save(data)
                return reading
            # A copied claim PDF often gets a new modified time. The content hash
            # still finds the earlier reading.
            if kind == "claim-pdf":
                digest = file_digest(path)
                reading = data.get(self._hash_key(kind, digest))
                if reading is not None:
                    data[stamped] = reading
                    self._save(data)
                return reading
            return None
        except OSError:
            return None

    def put(self, path, kind, reading):
        try:
            data = self._load()
            data[self._stamp_key(path, kind)] = reading
            if kind == "claim-pdf":
                self._remember_hash(data, path, kind, reading)
            if len(data) > 4000:
                for old in list(data)[: len(data) - 4000]:
                    data.pop(old, None)
            self._save(data)
        except OSError:
            return

    def _save(self, data):
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temporary, self.file)
        self._data = data
