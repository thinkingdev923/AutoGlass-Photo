import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
from claims.window import ClaimWindow
from test_claims.test_paperwork import RECEIPT, SLIP, VIN, form_lines

OTHER_VIN = "11111111111111111"


class ClaimWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.paperwork, self.exports, self.filed = base/"scans", base/"exports", base/"filed"
        self.paperwork.mkdir()
        self.filed.mkdir()
        self.packets = {
            "a.pdf": [form_lines(odometer="57891"), RECEIPT, SLIP],
            "b.pdf": [form_lines("TEST555-1", "OTHER, BOB", "XYZ789", OTHER_VIN, "120000"), [], SLIP],
        }
        for name, pages in self.packets.items():
            blank = [Image.new("RGB", (85, 110), "white") for _ in pages]
            blank[0].save(self.paperwork/name, save_all=True, append_images=blank[1:])
        for plate, photos in (("ABC123", ("IMG_0001.JPG", "IMG_0002.JPG")), ("XYZ789", ("IMG_0003.JPG",))):
            folder = self.exports/"Batch-20261201-100000-aaaaaaaa"/plate
            folder.mkdir(parents=True)
            for photo in photos:
                Image.new("RGB", (64, 48), "gray").save(folder/photo)
        photo_text = {"ABC123": ([("IMG_0001.JPG", VIN)], [("IMG_0002.JPG", "57891.7")]),
                      "XYZ789": ([("IMG_0003.JPG", OTHER_VIN)], [("IMG_0003.JPG", "120000")])}
        for target, fake in (("claims.paperwork.make_ocr", lambda: object()),
                             ("claims.paperwork.read_packet", lambda path, progress, ocr: self.packets[path.name]),
                             ("claims.matching.read_photos", lambda folder, ocr, progress: photo_text[folder.name])):
            patcher = patch(target, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Keep the staff member's real app settings untouched.
        settings = QSettings(str(base/"settings.ini"), QSettings.IniFormat)
        with patch("claims.window.QSettings", lambda *args: settings):
            self.window = ClaimWindow()
        self.window.folders["paperwork"].setText(str(self.paperwork))
        self.window.folders["exports"].setText(str(self.exports))
        self.window.folders["filed"].setText(str(self.filed))
        self.window.show()

    def wait(self):
        limit = time.monotonic() + 20
        while self.window.busy():
            self.assertLess(time.monotonic(), limit, "worker timed out")
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()

    def scan(self):
        self.window.scan_btn.click()
        self.wait()

    def select(self, claim, key):
        self.window.list.setCurrentRow(claim)
        keys = [row.key for row in self.window.current_review().rows()]
        self.window.table.setCurrentCell(keys.index(key), 0)

    def summaries(self):
        return [self.window.list.item(i).text().split("\n") for i in range(self.window.list.count())]

    def test_review_accept_mark_correct_and_rescan(self):
        w = self.window
        self.scan()
        self.assertEqual(self.summaries(), [["TEST123-4 - Sample", "Needs review · 1 to check"],
                                            ["TEST555-1 - Other", "Needs review · 1 to check"]])
        # A whole-km odometer needs a person's acceptance.
        self.select(0, "odometer")
        self.assertIn("whole km", w.messages.text())
        self.assertTrue(w.accept_btn.isEnabled())
        w.accept_btn.click()
        self.assertEqual(self.summaries()[0][1], "Ready to file")
        # Evidence follows the selected row.
        self.select(0, "receipt")
        self.assertEqual(w.caption.text(), "Page 2 of a.pdf")
        self.select(0, "vin")
        self.assertEqual(w.caption.text(), "IMG_0001.JPG in ABC123")
        # A missing receipt can't be accepted, only marked.
        self.select(1, "receipt")
        self.assertFalse(w.accept_btn.isEnabled())
        self.assertEqual(w.edit_btn.text(), "Mark page…")
        with patch.object(QInputDialog, "getInt", return_value=(2, True)):
            w.edit_btn.click()
        self.assertEqual(self.summaries()[1][1], "Ready to file")
        self.assertEqual(w.current_review().claim.receipts, [])
        # Rescanning keeps staff decisions for unchanged PDFs.
        self.scan()
        self.assertEqual([s[1] for s in self.summaries()], ["Ready to file", "Ready to file"])
        # Correcting the plate looks for the job again. The form reading is kept.
        self.select(0, "plate")
        with patch.object(QInputDialog, "getText", return_value=("qqq 999", True)):
            w.edit_btn.click()
        self.wait()
        review = w.current_review()
        self.assertEqual((review.value("plate"), review.claim.plate), ("QQQ999", "ABC123"))
        self.assertIn("No exported job folder found for plate QQQ999.", w.messages.text())

    def test_repeat_visit_needs_a_choice(self):
        second = self.exports/"Batch-20261205-100000-bbbbbbbb"/"ABC123"
        second.mkdir(parents=True)
        with patch("claims.matching.read_photos", lambda folder, ocr, progress: ([], [])):
            self.scan()
        w = self.window
        w.list.setCurrentRow(0)
        self.assertEqual(w.visit_box.count(), 3)
        self.assertEqual(w.visit_box.currentIndex(), 0)
        self.assertIn("Choose the job folder (2 found).", w.messages.text())
        w.visit_box.setCurrentIndex(2)
        self.assertEqual(w.current_review().visit.folder.parent.name, "Batch-20261201-100000-aaaaaaaa")
        self.assertIn("Could not read a VIN in this job's photos.", w.messages.text())

    def test_pdf_without_claim_form_is_listed_last(self):
        self.packets["0001_slip.pdf"] = [SLIP]
        Image.new("RGB", (85, 110), "white").save(self.paperwork/"0001_slip.pdf")
        self.scan()
        self.assertEqual(self.summaries()[2], ["0001_slip.pdf", "No claim form found"])
        self.window.list.setCurrentRow(2)
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertIn("isn't a claim", self.window.messages.text())
        self.assertEqual(self.window.caption.text(), "Page 1 of 0001_slip.pdf")
        self.assertIn("2 claims • 0 ready to file • 2 need review • 1 other PDF without",
                      self.window.status.text())

    def test_file_a_ready_claim_once(self):
        w = self.window
        self.scan()
        self.select(1, "receipt")
        self.assertFalse(w.file_btn.isEnabled())
        self.select(0, "odometer")
        self.assertFalse(w.file_btn.isEnabled())
        w.accept_btn.click()
        self.assertTrue(w.file_btn.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as asked:
            w.file_btn.click()
            self.wait()
        self.assertIn("TEST123-4 - Sample", asked.call_args.args[2])
        target = self.filed/"TEST123-4 - Sample"
        self.assertEqual(sorted(p.name for p in target.iterdir()),
                         ["IMG_0001.JPG", "IMG_0002.JPG", "a.pdf", "claim-review.csv", "verified.csv"])
        self.assertEqual(self.summaries()[0][1], "Filed")
        self.assertIn(f"Filed in {target}", w.messages.text())
        for b in (w.file_btn, w.accept_btn, w.edit_btn):
            self.assertFalse(b.isEnabled())
        # A rescan, or a fresh window, still sees the filed folder.
        self.scan()
        self.assertEqual(self.summaries()[0][1], "Filed")

    def test_main_window_opens_claims(self):
        from sorter.window import Window
        main = Window()
        main.claims_btn.click()
        self.assertTrue(main.claims.isVisible())
        main.claims.close()

    def test_evidence_zoom_rotate_and_drag(self):
        w, view = self.window, self.window.preview
        self.app.processEvents()
        self.assertFalse(w.rotate_btn.isEnabled())
        wide = QPixmap(400, 200)
        wide.fill(Qt.gray)
        view.display(wide)
        port, fitted = view.viewport().size(), view.image.size()
        self.assertTrue(fitted.width() <= port.width() and fitted.height() <= port.height())
        self.assertEqual(w.zoom_label.text(), "100%")
        self.assertFalse(w.zoom_out_btn.isEnabled())
        w.zoom_in_btn.click()
        self.assertEqual(w.zoom_label.text(), "150%")
        self.assertAlmostEqual(view.image.width(), fitted.width() * 1.5, delta=1)
        w.zoom_out_btn.click()
        self.assertEqual(view.image.size(), fitted)
        # Double-click zooms to 150% at that point, and again returns to fit.
        middle = QPoint(port.width() // 2, port.height() // 2)
        QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=middle)
        self.assertEqual(w.zoom_label.text(), "150%")
        QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=middle)
        self.assertEqual(w.zoom_label.text(), "100%")
        # Dragging moves a zoomed image the same distance as the mouse.
        for _ in range(4):
            w.zoom_in_btn.click()
        self.assertFalse(w.zoom_in_btn.isEnabled())
        across, down = view.horizontalScrollBar(), view.verticalScrollBar()
        x, y = across.value(), down.value()
        QTest.mousePress(view.viewport(), Qt.LeftButton, pos=middle)
        QTest.mouseMove(view.viewport(), middle - QPoint(40, 30))
        QTest.mouseRelease(view.viewport(), Qt.LeftButton, pos=middle - QPoint(40, 30))
        self.assertEqual((across.value(), down.value()), (x + 40, y + 30))
        # Rotate turns the wide image upright at fit size; new evidence starts upright.
        w.rotate_btn.click()
        self.assertEqual(w.zoom_label.text(), "400%")
        view.zoom_to(0)
        self.assertGreater(view.image.height(), view.image.width())
        view.display(wide)
        self.assertEqual((view.zoom, view.turns), (0, 0))
        self.assertGreater(view.image.width(), view.image.height())
        view.setText("Nothing to show for this row")
        self.assertFalse(w.rotate_btn.isEnabled())
        self.assertEqual(w.zoom_label.text(), "")


if __name__ == "__main__":
    unittest.main()
