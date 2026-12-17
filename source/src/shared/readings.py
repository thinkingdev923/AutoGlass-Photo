"""Remembers an OCR reading for a file of a given size and modified time.

Staff corrections are not stored here. A review keeps those itself, and a
changed file misses this cache because its size or modified time changed.
"""
from pathlib import Path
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


class ReadingStore:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.file = self.folder / "readings.json"
        self._data = None

    def _key(self, path, kind):
        stat = Path(path).stat()
        resolved = str(Path(path).resolve())
        return f"{kind}\n{stat.st_size}\n{stat.st_mtime_ns}\n{resolved}"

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
            if len(parts) == 4 and Path(parts[3]).is_file():
                kept[key] = value
        self._data = kept
        return self._data

    def get(self, path, kind):
        try:
            return self._load().get(self._key(path, kind))
        except OSError:
            return None

    def put(self, path, kind, reading):
        try:
            data = self._load()
            data[self._key(path, kind)] = reading
            if len(data) > 2000:
                for old in list(data)[: len(data) - 2000]:
                    data.pop(old, None)
            self.folder.mkdir(parents=True, exist_ok=True)
            temporary = self.file.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temporary, self.file)
        except OSError:
            return
