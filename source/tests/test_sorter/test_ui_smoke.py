from sorter.window import *
from PIL import Image
import tempfile
from unittest.mock import patch
from sorter.workflow import sha
def main():
    app = QApplication([])
    w = Window()
    w.show()
    def wait():
        limit=time.monotonic()+20
        while w.task:
            assert time.monotonic()<limit,'worker timed out'
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
    def suggested(photos,progress):
        for i,p in enumerate(photos):
            p.start = i in (0,3,5)
            if p.start: p.name='ABC123' if i!=3 else 'SECOND'
    def choose(target):
        dialog = app.activeModalWidget()
        assert not dialog.confirm.icon().isNull()
        dialog.search.setText(target.label(w.photos))
        dialog.confirm.click()
    with tempfile.TemporaryDirectory() as temp, patch('sorter.recognition.inspect_batch',suggested):
        base=Path(temp)
        src=base/'card';src.mkdir();out=base/'dest';out.mkdir()
        for i in range(8):
            Image.new('RGB',(96,64),(i*20,60,80)).save(src/f'IMG_{i:04d}.JPG')
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes) as found:
            w.scan(src);wait()
            assert '8 JPEG photos' in found.call_args.args[2]
        a,b,c=w.review.jobs
        w.files.setCurrentRow(2)
        assert w.apply_transfer(a,c,w.files.selected_indices())
        assert c.members == [2,5,6,7] and a.members == [0,1]
        w.jobs.setCurrentRow(0)
        w.merge_btn.click()
        choose(c)
        assert w.review.jobs==[b,c] and c.members==[0,1,2,5,6,7]
        def confirm_split():
            dialog = app.activeModalWidget()
            dialog.name_field.setText("New visit")
            dialog.create_button.click()
        w.files.setCurrentRow(3)
        w.split_btn.click()
        confirm_split()
        assert w.current_job().name == "New visit" and w.current_job().members == [5,6,7]
        w.jobs.setCurrentRow(0)
        with patch.object(QInputDialog,'getText',return_value=('RETURN',True)):w.rename_btn.click()
        expected={p.path:job.name for p,job in zip(w.photos,w.review.assignments(8))}
        with patch.object(QFileDialog,'getExistingDirectory',return_value=str(out)):
            w.export_btn.click();wait()
        assert len(w.records)==8 and w.exported
        for s,t,h in w.records:assert t.parent.name==expected[s] and sha(s)==sha(t)==h
        assert all(target.parent.name == "New visit" for _,target,_ in w.records[5:])
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):w.scan(src);wait()
        assert w.review.jobs[0].members==[0,1,2] and not w.exported and not w.records
        with patch.object(QMessageBox,'question',return_value=QMessageBox.No):w.scan(src);wait()
        assert len(w.photos)==8 and len(w.review.jobs)==3
        empty=base/'empty';empty.mkdir();(empty/'batch.zip').touch()
        with patch.object(QMessageBox,'warning') as warning:w.scan(empty);wait()
        assert '.zip' in warning.call_args.args[2] and len(w.photos)==8
    print('PASS: folder scan, confirmation, single-photo move, targeted merge, split, rename, verified export, second batch, cancelled import, unsupported input.')


if __name__ == "__main__":
    main()
