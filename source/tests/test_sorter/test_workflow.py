import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from sorter.workflow import discover, export, sha, clear_card


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.src = base/"card"
        self.dest = base/"server"
        self.dest.mkdir()
        for i in range(2):
            sub = self.src/str(i)
            sub.mkdir(parents=True)
            Image.new("RGB",(60,40),(i*200,20,100)).save(sub/"IMG_0001.JPG")
        self.ps,_ = discover(self.src)
        for p in self.ps:
            p.start,p.name = True,"TEST123"

    def test_repeat_visits_and_reexport(self):
        batch, records = export(self.ps,self.src,self.dest)
        self.assertEqual({t.parent.name for _,t,_ in records},{"TEST123","TEST123_02"})
        for s,t,h in records:
            self.assertEqual(sha(s),h)
            self.assertEqual(sha(t),h)
        again,_ = export(self.ps,self.src,self.dest)
        self.assertNotEqual(again,batch)
        self.assertTrue((batch/"verified.csv").is_file())

    def test_duplicate_photo_filenames(self):
        self.ps[1].start = False
        _, records = export(self.ps,self.src,self.dest)
        self.assertEqual(len({t for _,t,_ in records}),2)

    def test_changed_source_rolls_back(self):
        self.ps[1].path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"changed"):
            export(self.ps,self.src,self.dest)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertTrue(all(p.path.exists() for p in self.ps))

    def test_failed_verification_rolls_back(self):
        with patch("sorter.workflow.sha",side_effect=["source","different"]):
            with self.assertRaisesRegex(IOError,"Verification failed"):
                export(self.ps,self.src,self.dest)
        self.assertFalse(list(self.dest.iterdir()))

    def test_block_unsafe_destinations_and_names(self):
        with self.assertRaises(ValueError):
            export(self.ps,self.src,self.src)
        self.ps[0].name = "CON"
        with self.assertRaises(ValueError):
            export(self.ps,self.src,self.dest)

    def test_no_clear_on_fixed_disk(self):
        _, records = export(self.ps,self.src,self.dest)
        with patch("sorter.workflow.removable",return_value=False), self.assertRaises(ValueError):
            clear_card(self.src,records,self.ps)
        self.assertTrue(all(p.path.exists() for p in self.ps))


if __name__ == "__main__":
    unittest.main()
