import unittest
from PySide6.QtWidgets import QApplication
from shared.interface import ActivityDialog


class ActivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_count_and_completion(self):
        d = ActivityDialog(None,"Reading photos",3423)
        self.assertEqual(d.count.text(),"0 / 3423")
        d.update_progress(342,3423,"IMG_0342.JPG")
        self.assertEqual(d.bar.value(),342)
        self.assertEqual(d.count.text(),"342 / 3423")
        self.assertEqual(d.percent.text(),"10%")
        d.update_progress(3422,3423,"IMG_3422.JPG")
        self.assertNotEqual(d.percent.text(),"100%")
        d.update_progress(3423,3423,"IMG_3423.JPG")
        self.assertEqual(d.percent.text(),"100%")
        self.assertEqual(d.count.text(),"3423 / 3423")

    def test_indeterminate_scan_and_window_lifecycle(self):
        d = ActivityDialog(None,"Scanning folder")
        self.assertEqual(d.bar.maximum(),0)
        self.assertFalse(d.count.text())
        d.show()
        self.assertTrue(d.ring.timer.isActive())
        d.close()
        self.assertTrue(d.isVisible())
        d.hide()
        self.assertFalse(d.ring.timer.isActive())
