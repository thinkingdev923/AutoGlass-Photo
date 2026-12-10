import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from sorter.review import Review
from sorter.workflow import clear_card, discover, export, sha


class ReviewedExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.card,self.out = root/'card',root/'destination'
        self.out.mkdir()
        self.card.mkdir()
        for i in range(6):
            Image.new('RGB',(48,32),(20*i,60,80)).save(self.card/f'IMG_{i}.JPG')
        self.photos,_ = discover(self.card)
        for i,p in enumerate(self.photos):
            p.start = i % 2 == 0
            p.name = 'PLATE' if i in (0,4) else 'OTHER'
        self.review = Review(self.photos)

    def test_named_selection_exports_in_its_own_safe_folder(self):
        a,b,c = self.review.jobs
        target = self.review.start_job(a,[1],"  Bay 2 / recheck  ")
        self.assertEqual(target.name,"Bay 2 / recheck")
        self.assertEqual(self.review.assignments(6),[a,target,b,b,c,c])
        _, records = export(self.photos,self.card,self.out,review=self.review)
        self.assertEqual([t.parent.name for _,t,_ in records],
                         ["PLATE","Bay 2 _ recheck","OTHER","OTHER","PLATE_02","PLATE_02"])
        self.assertTrue(all(sha(s)==sha(t)==h for s,t,h in records))

    def test_concurrent_noncontiguous_export(self):
        a,b,c = self.review.jobs
        self.review.move(a,c,[0])
        def save(_):
            return export(self.photos,self.card,self.out,review=self.review)
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(save,range(2)))
        self.assertNotEqual(results[0][0],results[1][0])
        expected=['PLATE_02','PLATE','OTHER','OTHER','PLATE_02','PLATE_02']
        for batch,records in results:
            self.assertEqual([t.parent.name for _,t,_ in records],expected)
            self.assertEqual([s for s,_,_ in records],[p.path for p in self.photos])
            self.assertTrue(all(sha(s)==sha(t)==h for s,t,h in records))

    def test_card_clear_preflight_rejects_tampered_copy(self):
        _,records=export(self.photos,self.card,self.out,review=self.review)
        records[-1][1].write_bytes(b"changed")
        # Simulate separate removable and export volumes with local disposable files.
        with patch('sorter.workflow.removable',return_value=True), patch.object(type(self.card),'anchor',
                  new=property(lambda p:'card' if p.is_relative_to(self.card) else 'disk')):
            with self.assertRaises(ValueError):clear_card(self.card,records,self.photos)
        self.assertTrue(all(p.path.exists() for p in self.photos))

    def test_partial_clear_can_resume_only_remaining_files(self):
        _,records=export(self.photos,self.card,self.out,review=self.review)
        cleared=set()
        original=Path.unlink
        def interrupt(path):
            if len(cleared)==2:raise OSError('simulated card failure')
            original(path)
        other=self.card/'unimported.txt'
        other.write_text('keep')
        with patch('sorter.workflow.removable',return_value=True), patch.object(type(self.card),'anchor',
                  new=property(lambda p:'card' if p.is_relative_to(self.card) else 'disk')):
            with patch.object(Path,'unlink',interrupt), self.assertRaises(IOError):
                clear_card(self.card,records,self.photos,cleared)
            self.assertEqual(len(cleared),2)
            self.assertEqual(clear_card(self.card,records,self.photos,cleared),6)
        self.assertTrue(other.exists())
        self.assertTrue(all(t.exists() for _,t,_ in records))
