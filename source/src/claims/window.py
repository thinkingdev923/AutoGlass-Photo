"""Claims window: reads claim PDFs and matches them to exported job photos for staff review."""
from pathlib import Path
from PySide6.QtCore import QEvent, QPointF, Qt, QThread, Signal, QSettings, QUrl
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QImage, QImageReader, QPainter,
    QPixmap, QTransform)
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget)
from shared.interface import ActivityDialog, button, camera_mark, label, line_icon, theme_colors
from claims.filing import claim_folder_name, file_claim, filed_folder
from claims.matching import match_claim
from claims.review import scan_claims
from claims.paperwork import clean

STATUS = {"ok": "✓ OK", "check": "⚠ Check", "accepted": "✓ Accepted", "missing": "✗ Missing"}
# Theme colour for each row status.
TONE = {"ok": "ok", "check": "warn", "accepted": "ok", "missing": "danger"}


def dot(color):
    """A small filled circle that marks a claim's state in the list."""
    pix = QPixmap(20, 20)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(4, 4, 12, 12)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


class Worker(QThread):
    progress = Signal(int, int, str)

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


def page_pixmap(path, number):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(path))
    try:
        # 150 dpi keeps a page sharp when staff zoom in on it.
        image = pdf[number - 1].render(scale=150/72).to_pil().convert("RGB")
    finally:
        pdf.close()
    frame = QImage(image.tobytes(), image.width, image.height, 3*image.width, QImage.Format_RGB888)
    return QPixmap.fromImage(frame.copy())


def photo_pixmap(path):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    return QPixmap.fromImage(reader.read())


# Zoom steps, as multiples of the size that fits the view. Double-click goes to 150%.
ZOOMS = (1, 1.5, 2, 3, 4)


class EvidenceViewer(QScrollArea):
    """Shows the page or photo behind a row. Zoom, rotate, drag to move a zoomed
    image, and double-click to zoom to 150% at that point (again to fit)."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("viewerArea")
        self.setFrameShape(QFrame.NoFrame)
        self.setAlignment(Qt.AlignCenter)
        # A zoomed image is moved by dragging it, so the scroll bars stay hidden.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumSize(150, 100)
        self.image = QLabel()
        self.image.setObjectName("viewer")
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setWidget(self.image)
        self.original = QPixmap()
        self.turned = QPixmap()
        self.zoom = 0
        self.turns = 0
        self.pan = None
        self.viewport().installEventFilter(self)

    def setText(self, text):
        self.original = self.turned = QPixmap()
        self.image.setText(text)
        self.image.resize(self.viewport().size())
        self.update_cursor()
        self.changed.emit()

    def display(self, pix):
        """Show new evidence at fit size, upright."""
        if pix.isNull():
            self.setText("Preview unavailable")
            return
        self.original = self.turned = pix
        self.zoom = self.turns = 0
        self.image.resize(0, 0)
        self.fit()
        self.changed.emit()

    def has_image(self):
        return not self.original.isNull()

    def percent(self):
        return round(ZOOMS[self.zoom] * 100)

    def zoom_to(self, level, focus=None):
        level = max(0, min(level, len(ZOOMS) - 1))
        if self.has_image() and level != self.zoom:
            self.zoom = level
            self.fit(focus)
            self.changed.emit()

    def rotate(self):
        """Turn a quarter turn clockwise, for pages scanned sideways."""
        if self.has_image():
            self.turns = (self.turns + 1) % 4
            self.turned = self.original.transformed(QTransform().rotate(90 * self.turns),
                                                    Qt.SmoothTransformation)
            self.image.resize(0, 0)
            self.fit()
            self.changed.emit()

    def fit(self, focus=None):
        """Size the image for the zoom step, keeping the point under focus in place."""
        if not self.has_image():
            self.image.resize(self.viewport().size())
            return
        view = self.viewport().size()
        focus = focus or QPointF(view.width() / 2, view.height() / 2)
        old = self.image.geometry()
        fx = (focus.x() - old.x()) / old.width() if old.width() > 0 else .5
        fy = (focus.y() - old.y()) / old.height() if old.height() > 0 else .5
        size = self.turned.size().scaled(view, Qt.KeepAspectRatio) * ZOOMS[self.zoom]
        pix = self.turned.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.image.setPixmap(pix)
        self.image.resize(pix.size())
        self.horizontalScrollBar().setValue(round(min(max(fx, 0), 1) * pix.width() - focus.x()))
        self.verticalScrollBar().setValue(round(min(max(fy, 0), 1) * pix.height() - focus.y()))
        self.update_cursor()

    def pannable(self):
        view, size = self.viewport().size(), self.image.size()
        return self.has_image() and (size.width() > view.width() or size.height() > view.height())

    def update_cursor(self):
        if self.pannable():
            self.viewport().setCursor(Qt.ClosedHandCursor if self.pan else Qt.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    def eventFilter(self, obj, event):
        if obj is not self.viewport():
            return super().eventFilter(obj, event)
        kind = event.type()
        if kind == QEvent.Resize:
            self.fit()
        elif kind == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton and self.has_image():
            self.pan = None
            self.zoom_to(ZOOMS.index(1.5) if self.zoom == 0 else 0, event.position())
            return True
        elif kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and self.pannable():
            # Press and hold, then drag, to move a zoomed image inside the view.
            self.pan = (event.position(), self.horizontalScrollBar().value(),
                        self.verticalScrollBar().value())
            self.update_cursor()
            return True
        elif kind == QEvent.MouseMove and self.pan is not None:
            start, x, y = self.pan
            moved = event.position() - start
            self.horizontalScrollBar().setValue(x - round(moved.x()))
            self.verticalScrollBar().setValue(y - round(moved.y()))
            return True
        elif kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self.pan:
            self.pan = None
            self.update_cursor()
            return True
        return super().eventFilter(obj, event)


class ClaimWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Autoglass Claims")
        self.resize(1240, 780)
        self.settings = QSettings("Autoglass Photo Sorter", "Photo Sorter")
        self.reviews = []
        self.exports = None
        self.task = None
        self.activity = None
        self.ocr = None
        body = QWidget()
        body.setObjectName("workspace")
        self.setCentralWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(14, 14, 14, 10)
        outer.setSpacing(10)
        header = QFrame()
        header.setObjectName("mast")
        bar = QVBoxLayout(header)
        bar.setContentsMargins(18, 14, 18, 14)
        bar.setSpacing(12)
        top = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(camera_mark())
        top.addWidget(mark)
        top.addSpacing(6)
        name = QVBoxLayout()
        name.setSpacing(1)
        name.addWidget(label("Claims", "title"))
        name.addWidget(label("Match claim paperwork to exported job photos", "summary"))
        top.addLayout(name, 1)
        self.scan_btn = button("Scan claims", self.scan, "primary")
        top.addWidget(self.scan_btn)
        bar.addLayout(top)
        self.folders = {}
        self.choose_buttons = []
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        for column, (key, title) in enumerate((("paperwork", "Claim PDFs"), ("exports", "Exported photos"),
                                               ("filed", "Filed claims"))):
            grid.addWidget(label(title, "fieldCaption"), 0, column)
            row = QHBoxLayout()
            row.setSpacing(6)
            field = QLineEdit()
            field.setObjectName("path")
            field.setReadOnly(True)
            field.setPlaceholderText("Choose a folder")
            field.setAccessibleName(f"{title} folder")
            field.textChanged.connect(field.setToolTip)
            field.setText(self.settings.value(f"claims/{key}", "") or "")
            row.addWidget(field, 1)
            choose = button("Choose…", lambda _=False, k=key, t=title: self.choose_folder(k, t), "small")
            row.addWidget(choose)
            self.choose_buttons.append(choose)
            grid.addLayout(row, 1, column)
            grid.setColumnStretch(column, 1)
            self.folders[key] = field
        bar.addLayout(grid)
        outer.addWidget(header)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(8)
        split.setChildrenCollapsible(False)
        outer.addWidget(split, 1)

        def panel(title):
            frame = QFrame()
            frame.setObjectName("card")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(12, 14, 12, 12)
            layout.setSpacing(8)
            layout.addWidget(label(title, "heading"))
            split.addWidget(frame)
            return layout

        claims = panel("Claims")
        self.list = QListWidget()
        self.list.setAccessibleName("Claims")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        claims.addWidget(self.list, 1)

        review = panel("Review")
        self.claim_title = label("Scan a folder of claim PDFs", "imageTitle")
        review.addWidget(self.claim_title)
        self.file_label = label("", "detail")
        review.addWidget(self.file_label)
        visit_row = QHBoxLayout()
        visit_row.addWidget(label("Job folder", "detail"))
        self.visit_box = QComboBox()
        self.visit_box.setAccessibleName("Job folder for this claim")
        visit_row.addWidget(self.visit_box, 1)
        review.addLayout(visit_row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Check", "Claim form", "Photos and packet", "Status"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        header_view = self.table.horizontalHeader()
        header_view.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header_view.setHighlightSections(False)
        for column, mode in enumerate((QHeaderView.ResizeToContents, QHeaderView.Stretch,
                                       QHeaderView.Stretch, QHeaderView.ResizeToContents)):
            header_view.setSectionResizeMode(column, mode)
        review.addWidget(self.table, 1)
        self.messages = label("", "notice")
        self.messages.setWordWrap(True)
        self.messages.hide()
        review.addWidget(self.messages)
        actions = QHBoxLayout()
        self.edit_btn = button("Correct…", self.edit_row)
        self.accept_btn = button("Accept", self.accept_row)
        self.open_btn = button("Open PDF", self.open_pdf)
        self.file_btn = button("File claim", self.file, "primary")
        for b in (self.edit_btn, self.accept_btn, self.open_btn):
            actions.addWidget(b)
        actions.addStretch()
        actions.addWidget(self.file_btn)
        review.addLayout(actions)

        evidence = panel("Evidence")
        self.preview = EvidenceViewer()
        self.preview.setText("Select a row to see its page or photo")
        evidence.addWidget(self.preview, 1)
        tools = QHBoxLayout()
        self.zoom_label = label("", "detail")
        tools.addWidget(self.zoom_label)
        tools.addStretch()
        self.viewer_buttons = []
        for title, slot in (("Zoom out", lambda: self.preview.zoom_to(self.preview.zoom - 1)),
                            ("Zoom in", lambda: self.preview.zoom_to(self.preview.zoom + 1)),
                            ("Rotate", self.preview.rotate)):
            b = button("", slot)
            b.setFixedSize(38, 34)
            b.setToolTip(title)
            b.setAccessibleName(title)
            tools.addWidget(b)
            self.viewer_buttons.append(b)
        self.zoom_out_btn, self.zoom_in_btn, self.rotate_btn = self.viewer_buttons
        evidence.addLayout(tools)
        self.caption = label("", "detail")
        self.caption.setWordWrap(True)
        evidence.addWidget(self.caption)
        self.preview.changed.connect(self.viewer_controls)
        self.icons()
        self.viewer_controls()
        split.setSizes([260, 640, 340])
        split.setStretchFactor(1, 1)

        self.status = label("Choose the claim PDF and exported photo folders, then scan.", "status")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.list.currentRowChanged.connect(self.show_review)
        self.table.currentCellChanged.connect(self.row_changed)
        self.visit_box.currentIndexChanged.connect(self.choose_visit)
        self.controls()

    # Tasks

    def busy(self):
        return self.task is not None

    def work(self, operation, done, title, total=None):
        task = Worker(operation)
        self.task = task
        self.controls()
        self.status.setText(title)
        self.activity = ActivityDialog(self, title, total)
        self.activity.show()
        task.progress.connect(lambda n, t, m: self.activity and self.activity.update_progress(n, t, m))

        def finish():
            self.task = None
            self.activity.hide()
            self.activity.deleteLater()
            self.activity = None
            if task.error:
                self.status.setText(task.error)
                QMessageBox.warning(self, "Claims", task.error)
            else:
                done(task.result)
            self.controls()
            task.deleteLater()
        task.finished.connect(finish)
        task.start()

    def reader(self):
        if self.ocr is None:
            from claims.paperwork import make_ocr
            self.ocr = make_ocr()
        return self.ocr

    def closeEvent(self, event):
        if self.busy():
            event.ignore()
        else:
            super().closeEvent(event)

    # Folders and scanning

    def choose_folder(self, key, title):
        folder = QFileDialog.getExistingDirectory(self, f"Choose the {title.lower()} folder",
            self.folders[key].text(), QFileDialog.DontUseNativeDialog | QFileDialog.ShowDirsOnly)
        if folder:
            self.folders[key].setText(folder)
            self.settings.setValue(f"claims/{key}", folder)
            if key == "filed" and self.reviews:
                current = self.current_review()
                self.mark_filed()
                self.fill_list(current.path if current else None)

    def scan(self):
        paperwork, exports = (self.folders[k].text() for k in ("paperwork", "exports"))
        if not paperwork or not exports:
            QMessageBox.information(self, "Claims", "Choose both folders before scanning.")
            return
        if not Path(paperwork).is_dir() or not Path(exports).is_dir():
            QMessageBox.warning(self, "Claims", "A chosen folder can't be found. Check the server connection.")
            return
        if exports != self.exports:
            # Different photos: keep each claim's reading and edits, but look for its job again.
            for review in self.reviews:
                review.visits, review.visit = [], None
        self.exports = exports
        known = {r.path: r for r in self.reviews}

        def run(progress):
            return scan_claims(Path(paperwork), Path(exports), known, progress, self.reader())

        def done(reviews):
            current = self.current_review()
            self.reviews = reviews
            self.mark_filed()
            self.fill_list(current.path if current else None)
            claims = sum(r.is_claim() for r in reviews)
            ready = sum(r.ready() for r in reviews)
            others = len(reviews) - claims
            counted = f"{claims} {'claim' if claims == 1 else 'claims'}"
            pdfs = f"{others} other {'PDF' if others == 1 else 'PDFs'} without a claim form"
            self.status.setText(f"{counted} • {ready} ready to file • {claims - ready} need review"
                                + (f" • {pdfs}" if others else "") + ".")
        self.work(run, done, "Reading claims", None)

    # Display

    def fill_list(self, select=None):
        self.list.blockSignals(True)
        self.list.clear()
        for review in self.reviews:
            item = QListWidgetItem(f"{review.title()}\n{review.summary()}")
            item.setToolTip(str(review.path))
            item.setIcon(self.state_dot(review))
            self.list.addItem(item)
        self.list.blockSignals(False)
        rows = [r.path for r in self.reviews]
        self.list.setCurrentRow(rows.index(select) if select in rows else 0 if rows else -1)
        if not rows:
            self.show_review(-1)

    def current_review(self):
        row = self.list.currentRow()
        return self.reviews[row] if 0 <= row < len(self.reviews) else None

    def current_row(self):
        review, row = self.current_review(), self.table.currentRow()
        if review is None or review.error or not review.is_claim() or row < 0:
            return None
        return review.rows()[row]

    def refresh(self):
        """Show the current claim again after an edit, keeping the selected row."""
        row = self.table.currentRow()
        item = self.list.currentItem()
        review = self.current_review()
        if item and review:
            item.setText(f"{review.title()}\n{review.summary()}")
            item.setIcon(self.state_dot(review))
        self.show_review(self.list.currentRow(), row)

    def colors(self):
        return theme_colors(self.settings.value("appearance/theme"))

    def state_dot(self, review):
        """Green when ready or filed, amber when it needs review, grey when it isn't a claim."""
        if review.error or not review.is_claim():
            tone = "fieldline"
        else:
            tone = "ok" if review.filed or review.ready() else "warn"
        return dot(self.colors()[tone])

    def show_notes(self, text, good=False):
        self.messages.setText(text)
        self.messages.setObjectName("noticeOk" if good else "notice")
        self.messages.style().unpolish(self.messages)
        self.messages.style().polish(self.messages)
        self.messages.setVisible(bool(text))

    def show_review(self, index, table_row=0):
        review = self.current_review() if index >= 0 else None
        self.table.blockSignals(True)
        self.visit_box.blockSignals(True)
        self.table.setRowCount(0)
        self.visit_box.clear()
        if review is None:
            self.claim_title.setText("Scan a folder of claim PDFs")
            self.file_label.clear()
            self.show_notes("")
        else:
            self.claim_title.setText(review.title())
            pages = f" • {review.page_count} pages" if review.page_count else ""
            self.file_label.setText(f"{review.path.name}{pages} • {review.summary()}")
            if review.error:
                self.show_notes(review.error)
            elif not review.is_claim():
                self.show_notes("This PDF has no ICBC claim form, so it isn't a claim. "
                                "If it is a loose receipt or slip, scan it with its claim packet.")
            else:
                self.visit_box.addItem("Choose the job folder…")
                for visit in review.visits:
                    plate = "" if visit.exact else " (look-alike plate)"
                    self.visit_box.addItem(f"{visit.folder.parent.name} / {visit.folder.name}{plate}")
                if review.visit in review.visits:
                    self.visit_box.setCurrentIndex(review.visits.index(review.visit) + 1)
                rows = review.rows()
                self.table.setRowCount(len(rows))
                colors = self.colors()
                strong = QFont(self.table.font())
                strong.setBold(True)
                for r, row in enumerate(rows):
                    for c, text in enumerate((row.name, row.form, row.evidence, STATUS[row.status])):
                        cell = QTableWidgetItem(text)
                        cell.setToolTip(row.message or text)
                        if c == 0:
                            cell.setForeground(QColor(colors["muted"]))
                        if c == 3:
                            cell.setForeground(QColor(colors[TONE[row.status]]))
                            cell.setFont(strong)
                        self.table.setItem(r, c, cell)
                notes = [f"• {row.message}" + (" (accepted)" if row.status == "accepted" else "")
                         for row in rows if row.status != "ok"]
                if review.filed:
                    notes.insert(0, f"Filed in {review.filed}")
                self.show_notes("\n".join(notes) or "Everything matches. Ready to file.",
                                good=not notes or bool(review.filed))
        self.table.blockSignals(False)
        self.visit_box.blockSignals(False)
        if self.table.rowCount():
            self.table.setCurrentCell(min(table_row, self.table.rowCount() - 1), 0)
        self.show_evidence()
        self.controls()

    def row_changed(self, *_):
        self.show_evidence()
        self.controls()

    def evidence(self, review, row):
        """('page', number) or ('photo', path) that backs a row, or None."""
        claim, visit = review.claim, review.visit
        form = ("page", claim.pages[0]) if claim.pages else None
        if row.key == "vin" and visit and visit.vins:
            return "photo", visit.folder / visit.vins[0][0]
        if row.key == "odometer" and visit and visit.odometers:
            return "photo", visit.folder / visit.odometers[0][0]
        if row.key == "receipt":
            return ("page", review.receipts()[0]) if review.receipts() else None
        if row.key == "slip":
            return ("page", review.slips()[0][0]) if review.slips() else None
        if row.key == "visit":
            photos = sorted(p for p in visit.folder.iterdir()
                            if p.suffix.lower() in {".jpg", ".jpeg"}) if visit else []
            return ("photo", photos[0]) if photos else None
        return form

    def show_evidence(self):
        review, row = self.current_review(), self.current_row()
        shown = self.evidence(review, row) if row else None
        if review and review.claim and not review.is_claim() and review.page_count:
            shown = ("page", 1)
        try:
            if shown and shown[0] == "page":
                self.preview.display(page_pixmap(review.path, shown[1]))
                self.caption.setText(f"Page {shown[1]} of {review.path.name}")
            elif shown:
                self.preview.display(photo_pixmap(shown[1]))
                self.caption.setText(f"{shown[1].name} in {shown[1].parent.name}")
            else:
                self.preview.display(QPixmap())
                self.preview.setText("Nothing to show for this row")
                self.caption.clear()
        except Exception as exc:
            self.preview.display(QPixmap())
            self.caption.setText(f"Could not show this evidence: {exc}")

    def icons(self):
        colors = self.colors()
        # Scan and File claim sit on the accent fill, so they use the on-accent colour.
        for b, path, ink in (
                (self.scan_btn, "M3 7V5a2 2 0 0 1 2-2h2 M17 3h2a2 2 0 0 1 2 2v2 M21 17v2a2 2 0 0 1-2 2h-2 "
                                "M7 21H5a2 2 0 0 1-2-2v-2 M7 12h10", "onaccent"),
                (self.file_btn, "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z M9 13l2 2 4-4", "onaccent"),
                (self.edit_btn, "m3 16-1 5 5-1L20 8l-4-4Z M13 7l4 4", "ink"),
                (self.accept_btn, "M20 6 9 17l-5-5", "ink"),
                (self.open_btn, "M15 3h6v6 M10 14 21 3 M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6", "ink"),
                *((b, "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z", "ink") for b in self.choose_buttons),
                (self.zoom_out_btn, "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Z m-2 5 6 6 M7 10h6", "ink"),
                (self.zoom_in_btn, "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Z m-2 5 6 6 M7 10h6 M10 7v6", "ink"),
                (self.rotate_btn, "M21 12a9 9 0 1 1-2.64-6.36 M21 3v6h-6", "ink")):
            b.setIcon(line_icon(path, colors[ink], colors["disabled"]))

    def viewer_controls(self):
        shown = self.preview.has_image()
        self.zoom_out_btn.setEnabled(shown and self.preview.zoom > 0)
        self.zoom_in_btn.setEnabled(shown and self.preview.zoom < len(ZOOMS) - 1)
        self.rotate_btn.setEnabled(shown)
        self.zoom_label.setText(f"{self.preview.percent()}%" if shown else "")

    def restyle(self):
        """Redraw the parts painted in theme colours after the theme changes."""
        self.icons()
        if self.reviews:
            for review, row in zip(self.reviews, range(self.list.count())):
                self.list.item(row).setIcon(self.state_dot(review))
            self.refresh()

    def controls(self):
        idle = not self.busy()
        review, row = self.current_review(), self.current_row()
        self.scan_btn.setEnabled(idle)
        # A filed claim's folder is final, so its review can no longer change.
        idle_open = idle and not (review and review.filed)
        self.edit_btn.setEnabled(idle_open and row is not None and row.key != "visit")
        self.edit_btn.setText("Mark page…" if row and row.key in ("receipt", "slip") else "Correct…")
        self.accept_btn.setEnabled(idle_open and row is not None and row.status == "check")
        self.open_btn.setEnabled(idle and review is not None)
        self.file_btn.setEnabled(idle and review is not None and review.ready() and not review.filed)
        self.visit_box.setEnabled(idle_open and review is not None and bool(review.visits))

    # Staff actions

    def choose_visit(self, index):
        review = self.current_review()
        if review is None or review.error:
            return
        review.choose(review.visits[index - 1] if index > 0 else None)
        self.refresh()

    def accept_row(self):
        review, row = self.current_review(), self.current_row()
        if row and row.status == "check":
            review.accept(row.key)
            self.status.setText(f"Accepted the {row.name.lower()} for {review.title()}.")
            self.refresh()

    def edit_row(self):
        review, row = self.current_review(), self.current_row()
        if row is None or row.key == "visit":
            return
        if row.key in ("receipt", "slip"):
            pages = review.receipts() if row.key == "receipt" else [p for p, _ in review.slips()]
            page, ok = QInputDialog.getInt(
                self, f"Mark the {row.name.lower()}",
                f"Page of {review.path.name} that holds the {row.name.lower()} (0 clears it):",
                pages[0] if pages else 0, 0, review.page_count)
            if not ok:
                return
            marked = [] if not page else [page] if row.key == "receipt" else [(page, "marked by staff")]
            review.edit(row.key, marked)
            self.status.setText(f"Marked the {row.name.lower()} for {review.title()}.")
            self.refresh()
            return
        text, ok = QInputDialog.getText(self, f"Correct the {row.name.lower()}",
                                        f"{row.name} as printed on the claim form:",
                                        QLineEdit.Normal, review.value(row.key))
        if not ok:
            return
        value = " ".join(text.split()) if row.key == "last_name" else clean(row.key, text)
        if not value:
            QMessageBox.warning(self, "Claims", f"That doesn't look like a {row.name.lower()}.")
            return
        review.edit(row.key, value)
        self.status.setText(f"Corrected the {row.name.lower()} for {review.title()}. "
                            f"The form read {getattr(review.claim, row.key) or 'nothing'}.")
        if row.key == "plate":
            exports = Path(self.exports or self.folders["exports"].text())

            def rematch(progress):
                return match_claim(review.effective_claim(), exports, self.reader(), progress)

            def matched(visits):
                review.set_visits(visits)
                self.refresh()
            self.work(rematch, matched, "Finding job photos")
        self.refresh()

    def mark_filed(self):
        root = self.folders["filed"].text()
        for review in self.reviews:
            review.filed = filed_folder(review, root) if root else None

    def file(self):
        review = self.current_review()
        root = self.folders["filed"].text()
        if not root:
            QMessageBox.information(self, "Claims", "Choose the filed claims folder first.")
            return
        if not Path(root).is_dir():
            QMessageBox.warning(self, "Claims", "The filed claims folder can't be found. "
                                                "Check the server connection.")
            return
        self.mark_filed()
        if review.filed:
            self.refresh()
            QMessageBox.information(self, "Claims", f"This claim is already filed in {review.filed}.")
            return
        photos = sum(p.is_file() for p in review.visit.folder.iterdir())
        if QMessageBox.question(self, "File claim",
                f"Copy {review.path.name} and {photos} photos from {review.visit.folder.name} "
                f"into a new folder?\n\n{Path(root) / claim_folder_name(review)}\n\n"
                "Every copy is checked. Nothing is moved or deleted.") != QMessageBox.Yes:
            return

        def filed(target):
            self.refresh()
            self.status.setText(f"Filed and verified {review.title()} • {target}")
        self.work(lambda progress: file_claim(review, root, progress), filed, "Filing claim", photos + 1)

    def open_pdf(self):
        review = self.current_review()
        if review:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(review.path)))
