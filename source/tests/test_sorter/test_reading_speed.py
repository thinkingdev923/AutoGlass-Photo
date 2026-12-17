import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image

from shared.ocr import ocr_threads
from shared.orientation import looks_like_door_label, suggested_turn
from shared.readings import reset_store


class ThreadTests(unittest.TestCase):
    def test_thread_count_leaves_a_core_free_and_caps_at_four(self):
        for cores, expected in ((None, 2), (1, 2), (2, 2), (4, 3), (8, 4), (16, 4)):
            with patch("shared.ocr.os.cpu_count", return_value=cores):
                self.assertEqual(ocr_threads(), expected)

    def test_reader_and_claim_ocr_share_that_count(self):
        import rapidocr_onnxruntime
        from claims.paperwork import make_ocr
        with patch.object(rapidocr_onnxruntime, "RapidOCR", return_value=object()) as made:
            make_ocr()
        self.assertEqual(made.call_args.kwargs["inter_op_num_threads"], 1)
        self.assertEqual(made.call_args.kwargs["intra_op_num_threads"], ocr_threads())
        self.assertLessEqual(made.call_args.kwargs["intra_op_num_threads"], 4)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()
        self.addCleanup(self.cache.cleanup)
        self.addCleanup(lambda: os.environ.pop("PHOTOSORTER_READINGS", None))
        os.environ["PHOTOSORTER_READINGS"] = self.cache.name
        reset_store()
        self.addCleanup(reset_store)

    def test_a_job_photo_is_remembered_until_it_changes(self):
        from claims.matching import read_photos
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"ABC123"
            folder.mkdir()
            Image.new("RGB", (32, 24), "white").save(folder/"IMG_0001.JPG")
            calls = []

            def ocr(frame):
                calls.append(1)
                return [([[0, 0], [20, 0], [20, 6], [0, 6]], "VIN 1M8GDM9AXKP042788", .99)], 0

            first = read_photos(folder, ocr)
            reset_store()
            self.assertEqual(read_photos(folder, ocr), first)
            self.assertEqual(len(calls), 1)
            # Same photo in another job folder reuses the reading, even with a new time.
            other = Path(tmp)/"XYZ789"
            other.mkdir()
            copy = other/"IMG_0001.JPG"
            copy.write_bytes((folder/"IMG_0001.JPG").read_bytes())
            stat = copy.stat()
            os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
            reset_store()
            self.assertEqual(read_photos(other, ocr), first)
            self.assertEqual(len(calls), 1)
            # Changing the bytes forces a fresh reading.
            photo = folder/"IMG_0001.JPG"
            Image.new("RGB", (32, 24), "black").save(photo)
            read_photos(folder, ocr)
            self.assertEqual(len(calls), 2)

    def test_sorting_reuses_a_photo_reading(self):
        from sorter.recognition import Reader, inspect_batch
        from sorter.workflow import Photo
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"IMG_0001.JPG"
            Image.new("RGB", (64, 48), "white").save(path)
            calls = []

            def ocr(frame, use_cls=False, use_det=True):
                calls.append(frame.shape)
                return [([[4, 4], [40, 4], [40, 16], [4, 16]], "AB12CD", .96)], None

            photos = [Photo(path, "", ())]
            frame = np.zeros((48, 64, 3), np.uint8)
            frame[::2] = 255
            with patch("sorter.recognition.load_frame", return_value=frame), \
                 patch("sorter.recognition.close_frame", return_value=None), \
                 patch.object(Reader, "ocr", side_effect=ocr):
                inspect_batch(photos, lambda *args: None)
                inspect_batch(photos, lambda *args: None)
            self.assertEqual(len(calls), 1)
            self.assertEqual(photos[0].name, "AB12CD")
            # A copy with a new modified time still reuses the sorting reading.
            other = Path(tmp)/"copy"/"IMG_0001.JPG"
            other.parent.mkdir()
            other.write_bytes(path.read_bytes())
            stat = other.stat()
            os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
            copied = [Photo(other, "", ())]
            reset_store()
            with patch("sorter.recognition.load_frame", return_value=frame), \
                 patch("sorter.recognition.close_frame", return_value=None), \
                 patch.object(Reader, "ocr", side_effect=ocr):
                inspect_batch(copied, lambda *args: None)
            self.assertEqual(len(calls), 1)
            self.assertEqual(copied[0].name, "AB12CD")


class DoorLabelTests(unittest.TestCase):
    def test_a_plate_line_is_not_a_door_label(self):
        wide = [([[0, 0], [80, 0], [80, 10], [0, 10]], "AB12CD", .95)]
        self.assertFalse(looks_like_door_label(wide))
        tall = [([[0, 0], [8, 0], [8, 40], [0, 40]], "XXXX", .7)]
        self.assertTrue(looks_like_door_label(tall))
        self.assertEqual(suggested_turn(tall), "ccw")
        upward = [([[0, 40], [8, 40], [8, 0], [0, 0]], "XXXX", .7)]
        self.assertEqual(suggested_turn(upward), "cw")

    def test_sideways_vin_check_runs_only_for_a_door_label(self):
        from sorter.recognition import Reader, inspect_batch
        from sorter.workflow import Photo
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photos = []
            for name in ("a.jpg", "b.jpg", "c.jpg"):
                path = root/name
                Image.new("RGB", (64, 48), "white").save(path)
                photos.append(Photo(path, "", ()))
            calls = []

            def ocr(frame, use_cls=False, use_det=True):
                calls.append(1)
                n = len(calls)
                if n == 1:
                    return [], None
                if n == 2:
                    # A strong serial that is not wide enough to open a job by itself.
                    return [([[10, 10], [30, 10], [30, 15], [10, 15]], "AB12CD", .95)], None
                if n == 3:
                    return [([[0, 0], [4, 0], [4, 30], [0, 30]], "XXXX", .6)], None
                return [([[0, 0], [40, 0], [40, 8], [0, 8]], "GVWR 5216KG", .95)], None

            frame = np.zeros((48, 64, 3), np.uint8)
            frame[::2] = 255
            with patch("sorter.recognition.load_frame", return_value=frame), \
                 patch("sorter.recognition.close_frame", return_value=None), \
                 patch.object(Reader, "ocr", side_effect=ocr):
                inspect_batch(photos, lambda *args: None)
            # Three upright reads, then one turn of the door label. The other turn is not needed.
            self.assertEqual(len(calls), 4)
            self.assertTrue(photos[1].start)
            self.assertEqual(photos[1].name, "AB12CD")
            self.assertEqual(photos[1].note, "Suggested opening • followed by VIN label")

            plain = []
            for name in ("d.jpg", "e.jpg", "f.jpg"):
                path = root/name
                Image.new("RGB", (64, 48), "white").save(path)
                plain.append(Photo(path, "", ()))

            def quiet(frame, use_cls=False, use_det=True):
                calls.append(1)
                n = len(calls)
                if n == 6:
                    return [([[10, 10], [30, 10], [30, 15], [10, 15]], "AB12CD", .95)], None
                return [([[0, 0], [16, 0], [16, 6], [0, 6]], "HELLO", .9)], None

            before = len(calls)
            with patch("sorter.recognition.load_frame", return_value=frame), \
                 patch("sorter.recognition.close_frame", return_value=None), \
                 patch.object(Reader, "ocr", side_effect=quiet):
                inspect_batch(plain, lambda *args: None)
            self.assertEqual(len(calls) - before, 3)
            self.assertFalse(plain[1].start)
