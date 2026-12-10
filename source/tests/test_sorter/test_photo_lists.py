import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import Qt, QSettings, QMimeData
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from sorter.window import Window
from sorter.photo_lists import MIME, PhotoDrag
from sorter.review import Review
from sorter.workflow import Photo, stamp


class PhotoSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        settings = QSettings(str(root/"settings.ini"), QSettings.IniFormat)
        settings_patch = patch("sorter.window.QSettings", return_value=settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        self.w = Window()
        for i in range(6):
            path = root/f"IMG_{i}.jpg"
            Image.new("RGB",(32,24)).save(path)
            self.w.photos.append(Photo(path,"",stamp(path),i in (0,3,5),"SAME"))
        self.w.review = Review(self.w.photos)
        self.w.refresh()
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.w.hide)

    def test_pending_jobs_stay_first_through_rename_and_export_check(self):
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        w = self.w
        a,b,c = w.review.jobs
        b.name = c.name = ""
        before = w.review.assignments(len(w.photos))
        w.refresh()
        def displayed():
            return [w.job_at(row) for row in range(w.jobs.count())]
        self.assertEqual(displayed(),[b,c,a])
        self.assertIs(w.current_job(),b)
        self.assertEqual(w.filename.text(),"IMG_3.jpg")
        with patch.object(QInputDialog,"getText",return_value=("SAME",True)):
            w.rename_btn.click()
        self.assertEqual(displayed(),[c,a,b])
        self.assertIs(w.current_job(),b)
        self.assertEqual(w.filename.text(),"IMG_3.jpg")
        with patch.object(QMessageBox,"information") as message:
            w.export_btn.click()
        message.assert_called_once()
        self.assertIs(w.current_job(),c)
        self.assertEqual(w.filename.text(),"IMG_5.jpg")
        with patch.object(QInputDialog,"getText",return_value=("DONE",True)):
            w.rename_btn.click()
        self.assertEqual(displayed(),[a,b,c])
        self.assertEqual(w.review.assignments(len(w.photos)),before)

    def test_split_and_move_follow_job_identity_after_reordering(self):
        w = self.w
        a,b,c = w.review.jobs
        c.name = ""
        w.refresh()
        self.assertIs(w.job_at(0),c)
        w.jobs.setCurrentRow(1)
        self.assertIs(w.current_job(),a)
        w.files.setCurrentRow(1)
        self.respond_to_job_dialog(w.split_btn.click)
        split = w.current_job()
        self.assertEqual(split.name, "Bay 2 / recheck")
        self.assertEqual(w.filename.text(), "IMG_1.jpg")
        self.assertEqual(w.review.assignments(6),[a,split,split,b,b,c])
        self.assertEqual(split.members,[1,2])
        self.assertEqual([w.job_at(i) for i in range(4)],[c,a,split,b])
        self.assertTrue(w.apply_transfer(split,w.job_at(0),(1,2)))
        self.assertIs(w.current_job(),c)
        self.assertEqual([w.job_at(i) for i in range(3)],[c,a,b])
        self.assertEqual(w.review.assignments(6),[a,c,c,b,b,c])

    def test_cancel_split_keeps_review_and_selection(self):
        w = self.w
        self.click_check(0)
        self.click_check(2)
        jobs = list(w.review.jobs)
        assignments = w.review.assignments(len(w.photos))
        notes = [p.note for p in w.photos]
        status = w.status.text()
        self.respond_to_job_dialog(w.split_btn.click, cancel=True)
        self.assertEqual(w.review.jobs,jobs)
        self.assertEqual(w.review.assignments(len(w.photos)),assignments)
        self.assertEqual([p.note for p in w.photos],notes)
        self.assertIs(w.current_job(),jobs[0])
        self.assertEqual(w.files.selected_indices(),(2,))
        self.assertEqual(w.filename.text(),"IMG_2.jpg")
        self.assertEqual(w.corrections,0)
        self.assertEqual(w.status.text(),status)

    def test_warning_at_right_disappears_after_name_review_in_both_themes(self):
        from PySide6.QtWidgets import QInputDialog
        w = self.w
        job = w.review.jobs[0]
        for mode in ("dark","light"):
            if w.theme != mode:
                w.theme_btn.click()
            job.name = ""
            w.refresh(job)
            rect = w.jobs.visualItemRect(w.jobs.currentItem())
            def capture():
                pix = w.jobs.viewport().grab(rect)
                return pix.toImage().scaled(rect.size())
            flagged = capture()
            # Compare the same row at the same location after completing review.
            with patch.object(QInputDialog,"getText",return_value=("READ123",True)):
                w.rename_btn.click()
            resolved = capture()
            width, height = rect.width(), rect.height()
            changed = [(x,y) for x in range(width-30,width) for y in range(height)
                       if flagged.pixel(x,y) != resolved.pixel(x,y)]
            self.assertGreater(len(changed),20)
            ys = [y for _,y in changed]
            self.assertAlmostEqual((min(ys)+max(ys))/2,(height-1)/2,delta=2)
            self.assertTrue(all(width-27 <= x <= width-8 for x,_ in changed))

    def click_check(self,row):
        self.w.files.setCurrentRow(row)

    def test_double_click_zoom_and_rotate(self):
        w = self.w
        self.app.processEvents()
        port = w.scroll.viewport()
        fitted = w.preview.size()
        middle = port.rect().center()
        # Double-click zooms to 150% at that point, and again returns to fit.
        QTest.mouseDClick(port, Qt.LeftButton, pos=middle)
        self.assertEqual(w.zoom_level, 1)
        self.assertAlmostEqual(w.preview.width(), fitted.width() * 1.5, delta=2)
        QTest.mouseDClick(port, Qt.LeftButton, pos=middle)
        self.assertEqual(w.zoom_level, 0)
        # Rotate turns only the preview, and the next photo starts upright.
        rotate = w.viewer_buttons[4]
        self.assertTrue(rotate.isEnabled())
        rotate.click()
        self.assertEqual(w.turns, 1)
        self.assertGreater(fitted.width(), fitted.height())
        self.assertGreater(w.preview.height(), w.preview.width())
        w.viewer_buttons[1].click()
        self.assertEqual(w.turns, 0)

    def test_search_navigation_zoom_help_and_duplicates(self):
        w = self.w
        for nav in (w.viewer_buttons[1],w.viewer_buttons[0]):
            QTest.mouseClick(nav,Qt.LeftButton)
            self.assertIs(self.app.focusWidget(),w.files)
            self.assertEqual(w.files.selectedItems(),[w.files.currentItem()])
            self.assertEqual(w.filename.text(),f"IMG_{w.files.currentRow()}.jpg")
        w.viewer_buttons[3].click()
        self.assertEqual(w.zoom_level,1)
        w.viewer_buttons[2].click()
        self.assertEqual(w.zoom_level,0)
        w.search.setText("img_3")
        self.assertIs(w.current_job(),w.review.jobs[1])
        w.search.setText("no match")
        self.assertEqual(w.files.count(),0)
        w.search.clear()
        w.files.setCurrentRow(1)
        w.split_btn.click()
        d = w.review_dialog
        d.name_field.setText(" Same ")
        self.assertTrue(d.error.isVisible())
        self.assertFalse(d.create_button.isEnabled())
        self.assertFalse(d.create_button.icon().isNull())
        d.close()
        w.help_btn.click()
        self.assertTrue(w.guide.isVisible())
        w.guide.close()
        self.assertEqual(w.corrections,0)

    def test_theme_reopens_and_selection_survives(self):
        w = self.w
        self.click_check(1)
        self.assertEqual(w.theme_btn.text(),"")
        self.assertEqual(w.theme_btn.toolTip(),"Switch to light theme")
        w.theme_btn.click()
        self.assertEqual(w.theme_btn.text(),"")
        self.assertEqual(w.theme_btn.accessibleName(),"Switch to dark theme")
        self.assertEqual(w.files.selected_indices(),(1,))
        self.assertGreater(w.palette().window().color().lightness(),180)
        other = Window()
        self.assertEqual(other.theme,"light")
        self.assertFalse(other.windowIcon().isNull())
        other.theme_btn.click()
        self.assertLess(other.palette().window().color().lightness(),80)
        other.close()

    def test_internal_drops_reject_wrong_source_and_stale_batch(self):
        w = self.w
        a, b, c = w.review.jobs
        files = w.files
        token = b"test-drag-session"
        files.active_drag = PhotoDrag(a,(2,),token)
        class InternalDrop(QDropEvent):
            def source(self):
                return files
        def drop(row, data=token, event_class=InternalDrop):
            mime = QMimeData()
            mime.setData(MIME,data)
            point = w.jobs.visualItemRect(w.jobs.item(row)).center()
            event = event_class(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
            w.jobs.dropEvent(event)
            return event.isAccepted()
        self.assertFalse(drop(0))
        self.assertFalse(drop(2,b"stale"))
        self.assertFalse(drop(2,event_class=QDropEvent))
        self.assertEqual(w.corrections,0)
        self.assertTrue(drop(2))
        self.assertTrue(w.current_job() is c)
        self.assertEqual((a.members,b.members,c.members),([0,1],[3,4],[2,5]))
        self.assertEqual(w.corrections,1)
        self.assertFalse(drop(1))
        w.exported = True
        files.active_drag = PhotoDrag(c,(0,),token)
        self.assertFalse(drop(1))

    def open_photo_menu(self, rows, already_checked=False):
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QMenu

        w = self.w
        if not already_checked:
            for row in rows:
                self.click_check(row)
        viewport = w.files.viewport()
        pos = w.files.visualItemRect(w.files.item(rows[0])).center()
        QTest.mouseClick(viewport, Qt.RightButton, pos=pos)
        if not isinstance(self.app.activePopupWidget(), QMenu):
            self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Mouse,pos,viewport.mapToGlobal(pos)))
        menu = self.app.activePopupWidget()
        self.assertIsInstance(menu,QMenu)
        self.assertEqual([action.text() for action in menu.actions()], ["Move to Job","Split a Job"])
        self.assertEqual(w.files.selected_indices(),tuple(sorted(rows)))
        return menu

    def assert_assignments(self, before, selected, target):
        w = self.w
        self.assertEqual(w.review.assignments(len(before)),
                         [target if i in selected else old for i,old in enumerate(before)])
        self.assertEqual(w.corrections,1)

    def move_from_menu(self, rows):
        w = self.w
        before = w.review.assignments(len(w.photos))
        target = w.review.jobs[2]
        menu = self.open_photo_menu(rows)
        move = menu.actions()[0]
        # Hover the parent item to open its submenu, then click the repeated visit.
        QTest.mouseMove(menu, menu.actionGeometry(move).center())
        QTest.qWait(450)
        submenu = move.menu()
        self.assertTrue(submenu.isVisible())
        self.assertEqual(len(submenu.actions()),2)
        action = next(a for a in submenu.actions() if "IMG_5.jpg" in a.text())
        QTest.mouseClick(submenu,Qt.LeftButton,pos=submenu.actionGeometry(action).center())
        self.assert_assignments(before, rows, target)
        self.assertIs(w.current_job(),target)

    def test_right_click_move_single(self):
        self.move_from_menu((1,))

    def respond_to_job_dialog(self, open_dialog, cancel=False):
        from PySide6.QtWidgets import QDialogButtonBox
        from sorter.job_dialogs import StartJobDialog
        open_dialog()
        dialog = self.app.activeModalWidget()
        self.assertIsInstance(dialog,StartJobDialog)
        self.assertEqual(dialog.windowTitle(),"Split a job")
        self.assertFalse(dialog.create_button.isEnabled())
        dialog.name_field.setText("   ")
        self.assertFalse(dialog.create_button.isEnabled())
        dialog.name_field.setText("  Bay 2 / recheck  ")
        self.assertTrue(dialog.create_button.isEnabled())
        box = dialog.findChild(QDialogButtonBox)
        self.assertEqual(sorted(b.text().replace("&","") for b in box.buttons()),["Cancel","Create Job"])
        button = box.button(QDialogButtonBox.Cancel) if cancel else dialog.create_button
        QTest.mouseClick(button,Qt.LeftButton)
        self.assertIsNone(self.w.review_dialog)

    def split_from_menu(self, rows, cancel=False):
        w = self.w
        starting_jobs = list(w.review.jobs)
        before = w.review.assignments(len(w.photos))
        source = w.current_job()
        # Like the Split a job button: the photo and every later photo in its job move.
        moved = source.members[source.members.index(rows[0]):]
        menu = self.open_photo_menu(rows)
        action = menu.actions()[1]
        QTest.mouseMove(menu,menu.actionGeometry(action).center())
        QTest.qWait(35)
        menu.setActiveAction(action)
        self.respond_to_job_dialog(lambda: QTest.keyClick(menu,Qt.Key_Return),cancel)
        if cancel:
            self.assertEqual(w.review.jobs,starting_jobs)
            self.assertEqual(before,w.review.assignments(len(before)))
            self.assertEqual(w.files.selected_indices(),tuple(sorted(rows)))
            self.assertEqual(w.corrections,0)
            return
        target = w.current_job()
        self.assertNotIn(target,starting_jobs)
        self.assertEqual(target.name,"Bay 2 / recheck")
        self.assertEqual(target.members,moved)
        self.assert_assignments(before,moved,target)

    def test_reopen_single_selection_menu_after_window_close(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from sorter.job_dialogs import StartJobDialog
        from shiboken6 import isValid
        w = self.w
        before = w.review.assignments(6)
        for i in range(20):
            menu = self.open_photo_menu((2,), already_checked=(i > 0))
            menu.setActiveAction(menu.actions()[1])
            QTest.keyClick(menu,Qt.Key_Return)
            dialog = self.app.activeModalWidget()
            self.assertIsInstance(dialog,StartJobDialog)
            dialog.name_field.setText("partial")
            self.assertIs(w.review_dialog,dialog)
            dialog.close()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertTrue(isValid(menu))
            self.assertFalse(isValid(dialog))
            self.assertIsNone(w.review_dialog)
            self.assertEqual(w.findChildren(StartJobDialog),[])
            self.assertEqual(w.files.selected_indices(),(2,))
            self.assertEqual(w.review.assignments(6),before)
            self.assertEqual(w.corrections,0)
        w.split_at(w.current_job(),w.files.selected_indices()[0])
        w.review_dialog.name_field.setText("Confirmed")
        w.review_dialog.create_button.click()
        self.assertEqual(w.current_job().members,[2])
        self.assertEqual(w.corrections,1)

    def test_duplicate_open_and_stale_source_cannot_commit(self):
        w = self.w
        w.files.setCurrentRow(1)
        w.split_btn.click()
        first = w.review_dialog
        w.split_job()
        self.assertIs(w.review_dialog,first)
        w.jobs.setCurrentRow(1)
        before = w.review.assignments(6)
        first.name_field.setText("Old source")
        first.create_button.click()
        self.assertIsNone(w.review_dialog)
        self.assertEqual(w.review.assignments(6),before)
        self.assertEqual(w.corrections,0)

    def test_right_click_split_moves_later_photos(self):
        self.split_from_menu((1,))

    def test_split_menu_item_disabled_on_opening_photo(self):
        menu = self.open_photo_menu((0,))
        self.assertFalse(menu.actions()[1].isEnabled())
        self.assertTrue(menu.actions()[0].isEnabled())
        menu.close()

    def test_autocomplete_with_long_list_and_repeat_visits(self):
        from sorter.job_dialogs import DestinationDialog
        from sorter.review import Job
        jobs = [Job(f"BC{i:03d}",[0]) for i in range(40)]
        jobs.extend([Job("REPEAT",[2]), Job("REPEAT",[4])])
        d = DestinationDialog(self.w,jobs,self.w.photos,self.w.current_job(),1,False)
        d.show()
        self.addCleanup(d.close)
        self.app.processEvents()
        QTest.mouseClick(d.search,Qt.LeftButton)
        popup = d.matches.popup()
        self.assertTrue(popup.isVisible())
        row_height = popup.sizeHintForRow(0)
        self.assertLessEqual(popup.height(),5*row_height+10)
        QTest.keyClicks(d.search,"ePeA")
        self.assertEqual(d.matches.completionCount(),2)
        self.assertFalse(d.confirm.isEnabled())
        d.search.setText("REPEAT")
        self.assertFalse(d.confirm.isEnabled())
        d.search.show_matches()
        index = popup.model().index(1,0)
        QTest.mouseClick(popup.viewport(),Qt.LeftButton,pos=popup.visualRect(index).center())
        self.assertIs(d.target,jobs[-1])
        self.assertTrue(d.confirm.isEnabled())
        d.search.setText("missing")
        self.assertIsNone(d.target)
        self.assertFalse(d.confirm.isEnabled())
        d.search.setText("bc038")
        self.assertIs(d.target,jobs[38])
