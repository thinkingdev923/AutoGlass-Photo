import csv
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from PIL import Image
from claims.filing import file_claim
from claims.matching import (Visit, compare_odometer, compare_vin, find_visits, folder_plate,
                             match_claim, photo_odometers, photo_vins, plate_key)
from claims.review import ClaimReview
from claims.paperwork import Claim, Line

# Public example VIN with check digit X, not a customer vehicle.
VIN = "1M8GDM9AXKP042788"


def lines(*texts):
    return [Line(t, .1, .1*i, .3, .05, .99) for i, t in enumerate(texts)]


class PlateTests(unittest.TestCase):
    def test_lookalike_characters_share_a_key(self):
        self.assertEqual(plate_key("995BGP"), plate_key("9958GP"))
        self.assertEqual(plate_key("ab-0 12"), plate_key("AB012"))
        self.assertEqual(plate_key("SO1"), plate_key("501"))
        self.assertNotEqual(plate_key("9958GP"), plate_key("9959GP"))

    def test_folder_names(self):
        self.assertEqual(folder_plate("9958GP"), "9958GP")
        self.assertEqual(folder_plate("9958GP_02"), "9958GP")
        self.assertEqual(folder_plate("AB 123"), "AB123")


class VisitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("Batch-20261201-100000-aaaaaaaa/ABC123",
                       "Batch-20261201-100000-aaaaaaaa/XYZ789",
                       "Batch-20261205-100000-bbbbbbbb/ABC123",
                       "Batch-20261205-100000-bbbbbbbb/ABC123_02",
                       "Batch-20261206-100000-cccccccc/A8C123",
                       ".incomplete-dddddddd/ABC123",
                       "Elsewhere/ABC123"):
            (self.root/folder).mkdir(parents=True)

    def test_repeat_visits_newest_first_then_lookalikes(self):
        found = [f"{v.folder.parent.name[6:14]}/{v.folder.name}"
                 for v in find_visits(self.root, "ABC123")]
        self.assertEqual(found, ["20261205/ABC123", "20261205/ABC123_02",
                                 "20261201/ABC123", "20261206/A8C123"])
        self.assertEqual([v.exact for v in find_visits(self.root, "ABC123")],
                         [True, True, True, False])

    def test_no_plate_or_no_folder(self):
        self.assertEqual(find_visits(self.root, ""), [])
        self.assertEqual(find_visits(self.root, "QQQ999"), [])


class PhotoTextTests(unittest.TestCase):
    def test_vins(self):
        self.assertEqual(photo_vins(lines(f"VIN: {VIN}", "GVWR 5216KG")), [VIN])
        self.assertEqual(photo_vins(lines("1M8GDM9AXKPO42788")), [VIN])
        # Tire pressure text can be 17 characters long, but fails the check digit.
        self.assertEqual(photo_vins(lines("AT/AkPa/PSI/LPC420/60")), [])
        self.assertEqual(photo_vins(lines("VIN 1M8GDM9A1KP042788")), ["1M8GDM9A1KP042788"])

    def test_odometers(self):
        self.assertEqual(photo_odometers(lines("057891.7km", "NE")), ["57891.7"])
        self.assertEqual(photo_odometers(lines("ODO 123,456 km")), ["123456"])
        self.assertEqual(photo_odometers(lines("ODO: 98765")), ["98765"])
        self.assertEqual(photo_odometers(lines("12 MIN", "2026", "Home")), [])

    def test_vin_comparison(self):
        self.assertEqual(compare_vin(VIN, [("a.jpg", VIN)]), ("match", ""))
        self.assertEqual(compare_vin(VIN, []),
                         ("unread", "Could not read a VIN in this job's photos."))
        status, problem = compare_vin(VIN, [("a.jpg", "11111111111111111")])
        self.assertEqual(status, "mismatch")
        self.assertIn("11111111111111111 (a.jpg)", problem)
        status, _ = compare_vin(VIN, [("a.jpg", "1M8GDM9A1KP042788")])
        self.assertEqual(status, "unread")

    def test_odometer_comparison(self):
        self.assertEqual(compare_odometer("57891", [("d.jpg", "57891")]), ("match", ""))
        self.assertEqual(compare_odometer("57891", [("d.jpg", "57891.7")])[0], "whole_km")
        self.assertEqual(compare_odometer("57891", [("d.jpg", "57990")])[0], "mismatch")
        self.assertEqual(compare_odometer("", [("d.jpg", "57990")])[0], "mismatch")
        self.assertEqual(compare_odometer("57891", [])[0], "unread")


class ReviewTests(unittest.TestCase):
    def review(self, **changes):
        claim = Claim(claim="TEST123-4", insured="SAMPLE, JANE", last_name="Sample", plate="ABC123",
                      vin=VIN, odometer="57891", pages=[1], receipts=[2], slips=[(3, "IGD")])
        for key, value in changes.items():
            setattr(claim, key, value)
        review = ClaimReview(Path("a.pdf"), (), claim, 3)
        good = Visit(Path("Batch-1/ABC123"), "ABC123", True, [("v.jpg", VIN)], [("o.jpg", "57891")])
        review.set_visits([good])
        return review

    def statuses(self, review):
        return {row.key: row.status for row in review.rows() if row.status != "ok"}

    def test_complete_claim_is_ready(self):
        review = self.review()
        self.assertTrue(review.ready())
        self.assertEqual(review.summary(), "Ready to file")
        self.assertEqual(review.title(), "TEST123-4 - Sample")

    def test_correction_clears_a_disagreement_and_keeps_the_reading(self):
        review = self.review(conflicts={"plate": "ABC123 (page 1), A8C123 (page 9)"})
        self.assertEqual(self.statuses(review), {"plate": "check"})
        review.edit("plate", "ABC123")
        self.assertTrue(review.ready())
        review.edit("odometer", "60000")
        self.assertEqual(self.statuses(review), {"odometer": "check"})
        self.assertEqual(review.claim.odometer, "57891")

    def test_business_name_and_lookalike_plate_need_a_check(self):
        review = self.review(insured="SAMPLE LOGGING LTD", last_name="Sample Logging Ltd")
        self.assertEqual(self.statuses(review), {"last_name": "check"})
        review.edit("last_name", "Sample Logging")
        self.assertTrue(review.ready())
        review.choose(Visit(Path("Batch-1/A8C123"), "A8C123", False, [("v.jpg", VIN)],
                            [("o.jpg", "57891")]))
        self.assertIn("look-alike", next(r for r in review.rows() if r.key == "plate").message)

    def test_missing_paperwork_or_folder_cannot_be_accepted(self):
        review = self.review(receipts=[])
        review.accept("receipt")
        self.assertEqual(self.statuses(review), {"receipt": "missing"})
        review.edit("receipt", [2])
        self.assertTrue(review.ready())
        review.choose(None)
        self.assertEqual(self.statuses(review), {"visit": "missing"})

    def test_acceptance_belongs_to_the_chosen_folder(self):
        review = self.review()
        close = Visit(Path("Batch-2/ABC123"), "ABC123", True, [("v.jpg", VIN)], [("o.jpg", "57891.7")])
        review.choose(close)
        review.accept("odometer")
        self.assertTrue(review.ready())
        review.choose(review.visits[0])
        review.choose(close)
        self.assertEqual(self.statuses(review), {"odometer": "check"})

    def test_two_vin_matches_leave_the_choice_to_staff(self):
        review = self.review()
        visits = [Visit(Path(f"Batch-{i}/ABC123"), "ABC123", True, [("v.jpg", VIN)], []) for i in (1, 2)]
        review.set_visits(visits)
        self.assertIsNone(review.visit)


class FilingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.dest = base/"filed"
        self.dest.mkdir()
        self.pdf = base/"scans"/"packet.pdf"
        self.pdf.parent.mkdir()
        self.pdf.write_bytes(b"%PDF-1.4 sample packet")
        self.chosen = base/"exports"/"Batch-2"/"ABC123"
        other = base/"exports"/"Batch-1"/"ABC123"
        for folder, names in ((self.chosen, ("IMG_0001.JPG", "IMG_0002.JPG")), (other, ("IMG_0009.JPG",))):
            folder.mkdir(parents=True)
            for name in names:
                (folder/name).write_bytes(name.encode() * 50)
        from sorter.workflow import stamp
        claim = Claim(claim="TEST123-4", insured="SAMPLE, JANE", last_name="Sample", plate="ABC123",
                      vin=VIN, odometer="57891", pages=[1], receipts=[2], slips=[(3, "IGD")])
        self.review = ClaimReview(self.pdf, stamp(self.pdf), claim, 3)
        self.review.set_visits([
            Visit(self.chosen, "ABC123", True, [("IMG_0001.JPG", VIN)], [("IMG_0002.JPG", "57891")]),
            Visit(other, "ABC123", True, [], [])])
        self.review.choose(self.review.visits[0])

    def test_verified_copy_of_the_chosen_visit_only(self):
        from sorter.workflow import sha
        target = file_claim(self.review, self.dest)
        self.assertEqual(target, self.dest/"TEST123-4 - Sample")
        self.assertEqual(sorted(p.name for p in target.iterdir()),
                         ["IMG_0001.JPG", "IMG_0002.JPG", "claim-review.csv", "packet.pdf", "verified.csv"])
        with (target/"verified.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))[1:]
        self.assertEqual(len(rows), 3)
        for source, filed, digest in rows:
            self.assertEqual(sha(Path(source)), digest)
            self.assertEqual(sha(target/filed), digest)
        self.assertTrue(self.pdf.exists() and (self.chosen/"IMG_0001.JPG").exists())
        self.assertEqual([p.name for p in self.dest.iterdir()], ["TEST123-4 - Sample"])
        self.assertEqual(self.review.summary(), "Filed")

    def test_an_earlier_filing_is_never_overwritten(self):
        (self.dest/"TEST123-4 - Smith").mkdir()
        with self.assertRaisesRegex(ValueError, "already filed"):
            file_claim(self.review, self.dest)
        self.assertEqual([p.name for p in self.dest.iterdir()], ["TEST123-4 - Smith"])

    def test_unready_claim_or_changed_pdf_is_refused(self):
        self.review.edit("receipt", [])
        with self.assertRaisesRegex(ValueError, "needs review"):
            file_claim(self.review, self.dest)
        self.review.edit("receipt", [2])
        self.pdf.write_bytes(b"%PDF-1.4 rescanned packet with more pages")
        with self.assertRaisesRegex(ValueError, "changed since it was scanned"):
            file_claim(self.review, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_failed_verification_leaves_nothing_behind(self):
        from sorter.workflow import sha as real_sha
        with patch("sorter.workflow.sha", lambda path: "bad" if self.dest in path.parents else real_sha(path)):
            with self.assertRaisesRegex(IOError, "Verification failed"):
                file_claim(self.review, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertIsNone(self.review.filed)

    def test_review_record_keeps_original_readings(self):
        self.review.edit("odometer", "57891")
        self.review.edit("slip", [(3, "marked by staff")])
        target = file_claim(self.review, self.dest)
        with (target/"claim-review.csv").open(encoding="utf-8-sig") as f:
            rows = {row[0]: row for row in csv.reader(f)}
        self.assertEqual(rows["Odometer"][5], "57891")
        self.assertEqual(rows["Packing slip"][5], "Marked by staff")
        self.assertEqual(rows["VIN"][5], "")

    def test_folder_name_is_safe_for_windows(self):
        self.review.edit("last_name", "O'Brien/Smith")
        self.assertEqual(file_claim(self.review, self.dest).name, "TEST123-4 - O'Brien_Smith")


class MatchTests(unittest.TestCase):
    def test_each_visit_is_checked_against_its_own_photos(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root/"Batch-20261201-100000-aaaaaaaa/ABC123"
            second = root/"Batch-20261205-100000-bbbbbbbb/ABC123"
            for folder in (first, second):
                folder.mkdir(parents=True)
                Image.new("RGB", (64, 48), "blue").save(folder/"IMG_0001.JPG")
            Image.new("RGB", (64, 48), "red").save(first/"IMG_0002.JPG")
            Image.new("RGB", (64, 48), "lime").save(first/"IMG_0003.JPG")

            def ocr(frame):
                # Red photos hold the door label, green ones the dashboard.
                b, g, r = frame.reshape(-1, 3).mean(axis=0)
                text = f"VIN: {VIN}" if r > 200 else "057891.7km" if g > 200 else ""
                return ([([[0, 0], [40, 0], [40, 8], [0, 8]], text, .95)] if text else []), 0

            steps = []
            claim = Claim(claim="TEST123-4", plate="ABC123", vin=VIN, odometer="57891.7")
            visits = match_claim(claim, root, ocr, lambda *a: steps.append(a))
        self.assertEqual([(v.folder.parent.name[6:14], v.vin_status, v.odometer_status)
                          for v in visits],
                         [("20261205", "unread", "unread"), ("20261201", "match", "match")])
        self.assertEqual(visits[1].vins, [("IMG_0002.JPG", VIN)])
        self.assertEqual(visits[1].problems, [])
        self.assertEqual(len(steps), 4)


if __name__ == "__main__":
    unittest.main()
