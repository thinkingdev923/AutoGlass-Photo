import logging
import time
from collections import Counter
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal, QSize, QSettings, QItemSelectionModel, QPointF
from PySide6.QtGui import QImageReader, QPixmap, QIcon, QPainter, QColor, QPen, QTransform
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QListWidgetItem, QFileDialog, QMessageBox, QInputDialog,
    QDialog, QMenu, QSplitter, QLineEdit, QScrollArea)
from PySide6.QtWidgets import QFrame
from shared.interface import (ActivityDialog, GuideDialog, apply_theme, app_icon, button, camera_mark, label,
                       line_icon, theme_colors, theme_icon)
from sorter.photo_lists import JobList, PhotoList
from sorter.job_dialogs import DestinationDialog, StartJobDialog
from sorter.review import Review
from sorter.workflow import discover, export, clear_card, removable, plate_name

review_log = logging.getLogger("photosorter.review")

# Preview zoom steps, as multiples of the size that fits the view. Double-click goes to 150%.
ZOOMS = (1, 1.5, 2, 3, 4, 5)


class Task(QThread):
    progress = Signal(int,int,str)
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.result = None
        self.error = ""
    def run(self):
        try:
            self.result = self.operation(self.progress.emit)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Autoglass Photo Sorter")
        self.resize(1180,760)
        self.photos = []
        self.records = []
        self.cleared = set()
        self.task = None
        self.review = Review([])
        self.root = None
        self.exported = False
        self.batch_start = 0
        self.corrections = 0
        self.settings = QSettings("Autoglass Photo Sorter", "Photo Sorter")
        self.theme = "light" if self.settings.value("appearance/theme") == "light" else "dark"
        apply_theme(self.theme)
        QApplication.instance().setWindowIcon(app_icon())
        self.setWindowIcon(app_icon())
        self.activity = None
        self.review_dialog = None
        self.claims = None
        self.photo_actions = QMenu(self)
        self.move_actions = self.photo_actions.addMenu("Move to Job")
        self.split_action = self.photo_actions.addAction("Split a Job")
        self.menu_selection = (None, ())
        self.photo_actions.triggered.connect(self.run_photo_action)
        body = QWidget()
        body.setObjectName("workspace")
        self.setCentralWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(14,14,14,10)
        outer.setSpacing(10)
        header = QFrame()
        header.setObjectName("mast")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(18,14,18,14)
        mark = QLabel()
        mark.setPixmap(camera_mark())
        bar.addWidget(mark)
        bar.addSpacing(6)
        name = QVBoxLayout()
        name.setSpacing(1)
        name.addWidget(label("Autoglass Photo Sorter","title"))
        self.summary = label("Select a folder or SD card to begin","summary")
        name.addWidget(self.summary)
        bar.addLayout(name,1)
        self.open_btn = button("Import",self.pick,"primary")
        self.export_btn = button("Export",self.write)
        self.theme_btn = button("", self.toggle_theme)
        self.theme_btn.setFixedSize(38, 36)
        self.theme_btn.setIconSize(QSize(18, 18))
        self.update_theme_button()
        bar.addWidget(self.theme_btn)
        bar.addWidget(self.open_btn)
        bar.addWidget(self.export_btn)
        self.claims_btn = button("Claims", self.open_claims)
        bar.addSpacing(12)
        bar.addWidget(self.claims_btn)
        outer.addWidget(header)
        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(8)
        split.setChildrenCollapsible(False)
        outer.addWidget(split,1)

        def panel(title):
            frame = QFrame()
            frame.setObjectName("card")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(12,14,12,12)
            layout.setSpacing(8)
            layout.addWidget(label(title,"heading"))
            if title == "Vehicle jobs":
                # The search box gets its own full-width row under the heading.
                self.search = QLineEdit()
                self.search.setMinimumWidth(65)
                self.search.setClearButtonEnabled(True)
                self.search.setPlaceholderText("Search")
                self.search.setAccessibleName("Search vehicle jobs")
                layout.addWidget(self.search)
            split.addWidget(frame)
            return layout

        jobs = panel("Vehicle jobs")
        self.files = PhotoList(self.editable_job)
        self.jobs = JobList(self.files, self.job_at, self.apply_transfer)
        jobs.addWidget(self.jobs,1)
        self.rename_btn = button("Edit",self.rename_job)
        self.merge_btn = button("Merge",self.merge_job)
        jobs.addWidget(self.rename_btn)
        jobs.addWidget(self.merge_btn)

        files = panel("Shooting order")
        files.addWidget(self.files,1)
        hint = label("Drag a photo onto its vehicle job.","detail")
        hint.setWordWrap(True)
        files.addWidget(hint)
        self.split_btn = button("Split a job",self.split_job)
        files.addWidget(self.split_btn)

        image = panel("Photo preview")
        self.scroll = QScrollArea()
        self.scroll.setObjectName("viewerArea")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setAlignment(Qt.AlignCenter)
        # A zoomed photo is moved by dragging it, so the scroll bars stay hidden.
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview = QLabel("Import a batch to preview photos")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setObjectName("viewer")
        self.preview.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.scroll.setWidget(self.preview)
        self.scroll.setWidgetResizable(False)
        image.addWidget(self.scroll,1)
        self.original = QPixmap()
        self.zoom_level = 0
        self.turns = 0
        self.full_detail = False
        self.pan_start = None
        self.scroll.viewport().installEventFilter(self)
        tools = QHBoxLayout()
        tools.addStretch()
        self.viewer_buttons = []
        for title, slot in (("Previous photo",lambda:self.navigate(-1)),("Next photo",lambda:self.navigate(1)),
                            ("Zoom out",lambda:self.zoom(-1)),("Zoom in",lambda:self.zoom(1)),
                            ("Rotate",self.rotate_preview)):
            b = button("",slot)
            b.setFixedSize(38,34)
            b.setToolTip(title)
            b.setAccessibleName(title)
            tools.addWidget(b)
            self.viewer_buttons.append(b)
        image.addLayout(tools)
        self.filename = label("","imageTitle")
        image.addWidget(self.filename)
        self.info = label("","detail")
        self.info.setWordWrap(True)
        image.addWidget(self.info)
        split.setSizes([245,295,590])
        split.setStretchFactor(2,1)
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.status = label("Ready to import","status")
        self.status.setWordWrap(True)
        footer.addWidget(self.status,1)
        self.clear_btn = button("Clear card",self.clear,"danger")
        footer.addWidget(self.clear_btn)
        self.help_btn = button("Help",self.show_help,"primary")
        self.help_btn.setStyleSheet("QPushButton {border-radius:16px;padding:7px 16px;}")
        footer.addWidget(self.help_btn)
        self.guide = None
        self.search.textChanged.connect(self.filter_jobs)
        self.action_icons()
        self.jobs.currentRowChanged.connect(self.show_job)
        self.files.currentRowChanged.connect(self.show_photo)
        self.files.itemSelectionChanged.connect(self.controls)
        self.files.actions_requested.connect(self.photo_menu)
        self.controls()

    def update_theme_button(self):
        to_light = self.theme == "dark"
        text = "Light theme" if to_light else "Dark theme"
        self.theme_btn.setIcon(theme_icon(to_light))
        self.theme_btn.setAccessibleName(f"Switch to {text.lower()}")
        self.theme_btn.setToolTip(self.theme_btn.accessibleName())

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        apply_theme(self.theme)
        self.settings.setValue("appearance/theme", self.theme)
        self.update_theme_button()
        self.action_icons()
        if self.claims is not None:
            self.claims.restyle()
        # The guide's text colours are set when it is built, so build it again.
        if self.guide is not None:
            self.guide.deleteLater()
            self.guide = None

    def job_at(self, row):
        item = self.jobs.item(row)
        return item.data(Qt.UserRole) if item is not None else None

    def editable_job(self):
        if self.task or self.exported:
            return None
        return self.current_job()

    def controls(self):
        idle = not self.task
        edit = idle and bool(self.photos) and not self.exported
        self.open_btn.setEnabled(idle)
        self.export_btn.setEnabled(edit)
        self.rename_btn.setEnabled(edit)
        self.split_btn.setEnabled(edit and self.files.currentRow()>0)
        visible = self.current_job() is not None
        self.rename_btn.setEnabled(edit and visible)
        row = self.files.currentRow()
        shown = not self.original.isNull()
        for btn, active in zip(self.viewer_buttons,(row>0,0<=row<self.files.count()-1,self.zoom_level>0,
                                                    shown and self.zoom_level<len(ZOOMS)-1,shown)):
            btn.setEnabled(idle and active)
        multiple = len(self.review.jobs) > 1
        self.merge_btn.setEnabled(edit and multiple and visible)
        self.files.setDragEnabled(edit and multiple)
        self.clear_btn.setVisible(bool(self.records and removable(self.root)
                                      and self.records[0][1].anchor != self.root.anchor))
        self.clear_btn.setEnabled(idle)

    def work(self, operation, done, label, total=None):
        task = Task(operation)
        self.task = task
        self.controls()
        self.status.setText(label)
        activity = ActivityDialog(self,label,total)
        self.activity = activity
        activity.show()
        task.progress.connect(self.tick)
        def finish():
            self.task = None
            activity.hide()
            activity.deleteLater()
            self.activity = None
            if task.error:
                self.status.setText(task.error)
                QMessageBox.warning(self,"Operation stopped",task.error)
            else:
                done(task.result)
            self.controls()
            task.deleteLater()
        task.finished.connect(finish)
        task.start()

    def tick(self,n,total,msg):
        if self.activity:
            self.activity.update_progress(n,total,msg)

    def pick(self):
        dialog = QFileDialog(self, "Select a batch folder (JPEGs shown for reference)")
        dialog.setOption(QFileDialog.DontUseNativeDialog)
        dialog.setFileMode(QFileDialog.Directory)
        dialog.setOption(QFileDialog.ShowDirsOnly, False)
        dialog.setLabelText(QFileDialog.Accept, "Scan folder")
        try:
            if dialog.exec():
                self.scan(Path(dialog.selectedFiles()[0]).resolve())
        finally:
            dialog.deleteLater()

    def scan(self, root):
        started = time.monotonic()
        def scanned(result):
            photos, clock = result
            sample = "\n".join(p.path.name for p in photos[:4])
            prompt = f"Found {len(photos)} JPEG photos in {root} and its subfolders.\n\n{sample}"
            if self.photos and not self.exported:
                prompt += "\n\nImporting replaces your current unexported review."
            prompt += "\n\nImport this batch?"
            if QMessageBox.question(self, "Import batch", prompt) != QMessageBox.Yes:
                self.status.setText("Batch import cancelled.")
                return
            def recognize(progress):
                from sorter.recognition import inspect_batch
                inspect_batch(photos, progress)
            def ready(_):
                self.photos = photos
                self.root = root
                self.records = []
                self.cleared = set()
                self.review = Review(photos)
                self.exported = False
                self.batch_start = started
                self.corrections = 0
                self.search.clear()
                self.refresh()
                order = "EXIF capture time" if clock else "Camera folder and filename (missing EXIF time)"
                self.status.setText(order + " • Select photos to move or a job to merge.")
            self.work(recognize,ready,"Reading photos",len(photos))
        self.work(lambda _:discover(root),scanned,"Scanning folder")

    def current_job(self):
        return self.job_at(self.jobs.currentRow())

    def refresh(self, select=None):
        self.jobs.blockSignals(True)
        self.jobs.clear()
        display_jobs = sorted(self.review.jobs, key=lambda job: bool(job.name))
        for job in display_jobs:
            first = self.photos[job.members[0]].path.name
            count = len(job.members)
            item = QListWidgetItem(f"{job.name or 'Check opening photo'}\n{count} {'photo' if count == 1 else 'photos'}  ·  {first}")
            item.setToolTip(job.label(self.photos))
            item.setData(Qt.UserRole, job)
            self.jobs.addItem(item)
        if select is not None and not self.matches(select):
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self.filter_jobs()
        row = display_jobs.index(select) if select is not None else self.jobs.currentRow()
        self.jobs.setCurrentRow(row)
        self.jobs.blockSignals(False)
        missing = sum(not job.name for job in self.review.jobs)
        self.summary.setText(f"{len(self.photos)} photos   /   {len(self.review.jobs)} jobs   /   {missing} to name")
        self.show_job(self.jobs.currentRow())

    def show_job(self,j):
        self.files.blockSignals(True)
        self.files.clear()
        job = self.job_at(j)
        if job is not None:
            for i in job.members:
                self.files.add_photo(i, self.photos[i].path.name)
            # Preview the opening without adding it to a bulk move.
            self.files.setCurrentRow(0, QItemSelectionModel.ClearAndSelect)
        self.files.blockSignals(False)
        self.show_photo(self.files.currentRow())
        self.controls()

    def show_photo(self,row):
        item = self.files.item(row)
        self.zoom_level = 0
        self.turns = 0
        self.full_detail = False
        if item is None:
            self.original = QPixmap()
            self.preview.setText("No photo selected")
            self.fit_preview()
            self.filename.clear()
            self.info.clear()
            self.controls()
            return
        p = self.photos[item.data(Qt.UserRole)]
        reader = QImageReader(str(p.path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(QSize(900,650),Qt.KeepAspectRatio))
        pix = QPixmap.fromImage(reader.read())
        self.original = pix
        if pix.isNull():
            self.preview.setText("Preview unavailable")
        self.fit_preview()
        self.filename.setText(p.path.name)
        self.info.setText(f"{p.captured.replace('T','  ') or 'No capture time'}   ·   {p.note}")
        self.controls()

    def matches(self, job):
        query = self.search.text().strip().casefold()
        return query in (job.name or "Check opening photo").casefold() or query in self.photos[job.members[0]].path.name.casefold()

    def filter_jobs(self, *_):
        current = self.current_job()
        chosen = -1
        for row in range(self.jobs.count()):
            job = self.job_at(row)
            visible = self.matches(job)
            self.jobs.item(row).setHidden(not visible)
            if visible and (chosen < 0 or job is current):
                chosen = row
        self.jobs.setCurrentRow(chosen)

    def navigate(self, step):
        row = self.files.currentRow() + step
        if 0 <= row < self.files.count():
            self.files.setCurrentRow(row,QItemSelectionModel.ClearAndSelect)
            self.files.scrollToItem(self.files.currentItem())
            self.files.setFocus(Qt.OtherFocusReason)

    def zoom(self, step, focus=None):
        if not self.original.isNull() and 0 <= self.zoom_level + step < len(ZOOMS):
            if not self.full_detail:
                item = self.files.currentItem()
                reader = QImageReader(str(self.photos[item.data(Qt.UserRole)].path))
                reader.setAutoTransform(True)
                detail = QPixmap.fromImage(reader.read())
                if not detail.isNull():
                    self.original = detail
                self.full_detail = True
            self.zoom_level += step
            self.fit_preview(focus)
            self.controls()

    def rotate_preview(self):
        """Turn the preview a quarter turn clockwise. The photo file is not changed."""
        if not self.original.isNull():
            self.turns = (self.turns + 1) % 4
            self.preview.resize(0, 0)
            self.fit_preview()

    def fit_preview(self, focus=None):
        if self.original.isNull():
            self.preview.adjustSize()
            self.update_pan_cursor()
            return
        view = self.scroll.viewport().size()
        old = self.preview.geometry()
        across, down = self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()
        # Keep the same point of the photo under the focus (the middle of the view,
        # or where it was double-clicked) while zooming.
        focus = focus or QPointF(view.width()/2, view.height()/2)
        fx = min(max((focus.x() - old.x()) / old.width(), 0), 1) if old.width() > 0 else .5
        fy = min(max((focus.y() - old.y()) / old.height(), 0), 1) if old.height() > 0 else .5
        source = self.original.transformed(QTransform().rotate(90*self.turns)) if self.turns else self.original
        size = source.size().scaled(self.scroll.maximumViewportSize(),Qt.KeepAspectRatio)
        size *= ZOOMS[self.zoom_level]
        pix = source.scaled(size,Qt.KeepAspectRatio,Qt.SmoothTransformation)
        self.preview.setPixmap(pix)
        self.preview.resize(pix.size())
        across.setValue(round(fx*pix.width() - focus.x()))
        down.setValue(round(fy*pix.height() - focus.y()))
        self.update_pan_cursor()

    def pannable(self):
        view, size = self.scroll.viewport().size(), self.preview.size()
        return not self.original.isNull() and (size.width() > view.width() or size.height() > view.height())

    def update_pan_cursor(self):
        if self.pannable():
            self.scroll.viewport().setCursor(Qt.ClosedHandCursor if self.pan_start else Qt.OpenHandCursor)
        else:
            self.scroll.viewport().unsetCursor()

    def eventFilter(self, obj, event):
        if not hasattr(self,"scroll") or obj is not self.scroll.viewport():
            return super().eventFilter(obj,event)
        kind = event.type()
        if kind == event.Type.Resize:
            self.fit_preview()
        elif kind == event.Type.MouseButtonDblClick and event.button() == Qt.LeftButton and not self.original.isNull():
            # Double-click zooms to 150% at that point; double-click again to fit.
            self.pan_start = None
            self.zoom(1 if self.zoom_level == 0 else -self.zoom_level, event.position())
            return True
        elif kind == event.Type.MouseButtonPress and event.button() == Qt.LeftButton and self.pannable():
            # Press and hold, then drag, to move an enlarged photo inside the view.
            self.pan_start = (event.position(), self.scroll.horizontalScrollBar().value(),
                              self.scroll.verticalScrollBar().value())
            self.update_pan_cursor()
            return True
        elif kind == event.Type.MouseMove and self.pan_start is not None:
            if not event.buttons() & Qt.LeftButton:
                self.pan_start = None
                self.update_pan_cursor()
                return False
            start, x, y = self.pan_start
            moved = event.position() - start
            self.scroll.horizontalScrollBar().setValue(x - round(moved.x()))
            self.scroll.verticalScrollBar().setValue(y - round(moved.y()))
            return True
        elif kind == event.Type.MouseButtonRelease and event.button() == Qt.LeftButton and self.pan_start:
            self.pan_start = None
            self.update_pan_cursor()
            return True
        return super().eventFilter(obj,event)

    def action_icons(self):
        colors = theme_colors(self.theme)
        # Import sits on the accent fill and Clear card is a warning, so each takes that colour.
        self.open_btn.setIcon(line_icon("M12 3v12 m-4-4 4 4 4-4 M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2",
                                        colors["onaccent"], colors["disabled"]))
        self.clear_btn.setIcon(line_icon("M3 6h18 M8 6V4h8v2 M6 6l1 15h10l1-15 M10 11v6 M14 11v6",
                                         colors["danger"], colors["disabled"]))
        for btn,path in ((self.export_btn,"M12 15V3 m-4 4 4-4 4 4 M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"),
                         (self.claims_btn,"M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z M14 3v6h6 M8 13h8 M8 17h5"),
                         (self.rename_btn,"m3 16-1 5 5-1L20 8l-4-4Z M13 7l4 4"),
                         (self.merge_btn,"M5 3v4c0 5 12 4 12 10v4 M17 3v18 m-4-4 4 4 4-4"),
                         (self.split_btn,"M12 21v-4c0-5-7-5-7-10V3 m-3 3 3-3 3 3 M12 17c0-5 7-5 7-10V3 m-3 3 3-3 3 3"),
                         (self.viewer_buttons[0],"M12 19l-7-7 7-7 M19 12H5"),
                         (self.viewer_buttons[1],"M5 12h14 M12 5l7 7-7 7"),
                         (self.viewer_buttons[2],"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Z m-2 5 6 6 M7 10h6"),
                         (self.viewer_buttons[3],"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Z m-2 5 6 6 M7 10h6 M10 7v6"),
                         (self.viewer_buttons[4],"M21 12a9 9 0 1 1-2.64-6.36 M21 3v6h-6")):
            btn.setIcon(line_icon(path, colors["ink"], colors["disabled"]))
        # Help sits on the accent fill, so its question mark uses the on-accent colour.
        self.help_btn.setIcon(line_icon("M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0Z "
                                        "M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3 M12 17h.01",
                                        colors["onaccent"], colors["disabled"]))

    def show_help(self):
        if self.guide is None:
            path = Path(__file__).resolve().parents[2] / "Staff-Guide.txt"
            self.guide = GuideDialog(self, path, theme_colors(self.theme))
        self.guide.open()

    def rename_job(self):
        p = self.current_job()
        name,ok = QInputDialog.getText(self,"Job name","Plate or temporary job label",text=p.name)
        if ok:
            try:
                if p.custom_name and name.strip():
                    p.name = name.strip()
                else:
                    p.name = plate_name(name)
            except ValueError as exc:
                QMessageBox.warning(self,"Check name",str(exc))
                return
            self.corrections += 1
            self.refresh(p)

    def split_job(self):
        row = self.files.currentRow()
        job = self.editable_job()
        if row <= 0 or job is None:
            return
        self.split_at(job, job.members[row])

    def split_at(self, job, index):
        """Move the photo at index and every later photo in its job into a new job.
        The Split a job button and the Split a Job menu item both use this."""
        if self.editable_job() is not job or index not in job.members[1:]:
            return
        def split(dialog):
            new_job = self.review.split(job, index, dialog.name_field.text())
            self.photos[index].note = "Opening set by reviewer"
            self.finish_transfer(new_job, new_job.members, created=True)
        self.open_review_dialog(StartJobDialog(self), job, split)

    def destinations_for(self, source):
        destinations = [job for job in self.review.jobs if job is not source]
        previous = self.review.jobs[max(0,self.review.jobs.index(source)-1)]
        destinations.sort(key=lambda job: (not source.name or job.name != source.name, job is not previous))
        return destinations

    def photo_menu(self, point):
        source = self.editable_job()
        selected = self.files.selected_indices()
        if source is None or not selected or self.review_dialog is not None:
            return
        self.menu_selection = (source, selected)
        destinations = self.move_actions
        destinations.clear()
        names = Counter(job.name.casefold() for job in self.review.jobs)
        for target in self.destinations_for(source):
            name = target.name or "Check opening photo"
            if not target.name or names[target.name.casefold()] > 1:
                opening = target.members[0]
                name += f"  ·  #{opening+1:03d} {self.photos[opening].path.name}"
            action = destinations.addAction(name.replace("&", "&&"))
            action.setData(target)
        destinations.menuAction().setEnabled(bool(destinations.actions()))
        # Like the Split a job button, splitting needs a photo after the job's first.
        self.split_action.setEnabled(selected[0] in source.members[1:])
        self.photo_actions.popup(point)

    def run_photo_action(self, action):
        source, selected = self.menu_selection
        if source is None or self.editable_job() is not source:
            return
        if action is self.split_action:
            self.split_at(source, selected[0])
        else:
            target = action.data()
            if target is not None:
                self.apply_transfer(source, target, selected)

    def open_review_dialog(self, dialog, source, on_accept):
        # Keep the dialog alive through its native close event. No nested event
        # loop runs inside a QAction callback, and rejection never edits a job.
        if self.review_dialog is not None:
            dialog.deleteLater()
            self.review_dialog.raise_()
            return
        self.review_dialog = dialog
        def finished(result):
            if self.review_dialog is not dialog:
                return
            self.review_dialog = None
            try:
                review_log.info("%s %s", dialog.windowTitle(), "confirmed" if result == QDialog.Accepted else "cancelled")
                if result == QDialog.Accepted and self.editable_job() is source:
                    on_accept(dialog)
            except ValueError as exc:
                self.status.setText(str(exc))
            finally:
                dialog.deleteLater()
        dialog.finished.connect(finished)
        review_log.info("Opening %s", dialog.windowTitle())
        dialog.open()

    def transfer(self, merge):
        source = self.editable_job()
        if source is None:
            return
        selected = tuple(source.members) if merge else self.files.selected_indices()
        destinations = self.destinations_for(source)
        if not selected or not destinations:
            return
        dialog = DestinationDialog(self, destinations, self.photos, source, len(selected), merge)
        self.open_review_dialog(dialog, source, lambda chosen: self.apply_transfer(source, chosen.target, selected))

    def apply_transfer(self, source, target, selected):
        if self.editable_job() is not source or source is None:
            return False
        try:
            self.review.move(source,target,selected)
        except ValueError:
            return False
        self.finish_transfer(target, selected)
        return True

    def finish_transfer(self, target, selected, created=False):
        self.corrections += 1
        self.refresh(target)
        count = len(selected)
        quantity = f"{count} {'photo' if count == 1 else 'photos'}"
        self.status.setText(f"Created {target.name} with {quantity}." if created else
                            f"Moved {quantity} to {target.name or 'unnamed job'}.")
        # Land on the first transferred photo, even in a long destination job.
        self.files.setCurrentRow(target.members.index(min(selected)), QItemSelectionModel.ClearAndSelect)
        self.files.scrollToItem(self.files.currentItem())

    def move_photos(self):
        self.transfer(False)

    def merge_job(self):
        self.transfer(True)

    def write(self):
        for row in range(self.jobs.count()):
            if not self.job_at(row).name:
                if self.jobs.item(row).isHidden():
                    self.search.clear()
                self.jobs.setCurrentRow(row)
                QMessageBox.information(self,"Check opening photo","Name this job or merge it into the correct job before exporting.")
                return
        folder = QFileDialog.getExistingDirectory(self,"Choose export destination",options=QFileDialog.DontUseNativeDialog | QFileDialog.ShowDirsOnly)
        if not folder:
            return
        def complete(result):
            batch,self.records = result
            self.exported = True
            elapsed = int(time.monotonic()-self.batch_start)
            self.status.setText(f"Verified {len(self.records)} photos • {elapsed//60}m {elapsed%60}s from import"
                                f" • {self.corrections} review edits\n{batch}")
        self.work(lambda progress:export(self.photos,self.root,Path(folder),progress,self.review),complete,"Verifying copies",len(self.photos))

    def clear(self):
        n = len(self.records) - len(self.cleared)
        if QMessageBox.question(self,"Clear removable card?",
                f"Permanently delete {n} verified original JPEGs from {self.root}? "
                "Exported copies will be checked again.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        def done(count):
            self.records = []
            self.status.setText(f"Cleared {count} verified photos from the card.")
        self.work(lambda _:clear_card(self.root,self.records,self.photos,self.cleared),done,"Checking card copies")

    def open_claims(self):
        if self.claims is None:
            from claims.window import ClaimWindow
            self.claims = ClaimWindow(self)
        self.claims.showNormal()
        self.claims.raise_()
        self.claims.activateWindow()

    def closeEvent(self,event):
        if self.task or self.review_dialog is not None or (self.claims and self.claims.busy()):
            event.ignore()
        elif self.corrections and not self.exported:
            answer = QMessageBox.question(self,"Close review?",
                "Close without exporting your review edits?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
            if answer == QMessageBox.Yes:
                event.accept()
            else:
                event.ignore()
        else:
            super().closeEvent(event)
