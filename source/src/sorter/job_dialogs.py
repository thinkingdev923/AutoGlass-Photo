"""Dialogs for naming a job and choosing an existing visit."""
from collections import defaultdict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCompleter, QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout,
)
from shared.interface import line_icon, theme_colors


def primary_icon(button, parent, path):
    """Line icon in the on-accent colour, for a primary button."""
    colors = theme_colors(parent.theme)
    button.setIcon(line_icon(path, colors["onaccent"], colors["disabled"]))


class StartJobDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Split a job")
        self.setMinimumWidth(345)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        caption = QLabel("Job name", self)
        self.name_field = QLineEdit(self)
        self.name_field.setAccessibleName("Job name")
        caption.setBuddy(self.name_field)
        layout.addWidget(caption)
        layout.addWidget(self.name_field)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        self.error.setStyleSheet("color: #cf505c")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.create_button = buttons.addButton("Create Job", QDialogButtonBox.AcceptRole)
        self.create_button.setObjectName("primary")
        primary_icon(self.create_button, parent, "M12 5v14 M5 12h14")
        self.create_button.setDefault(True)
        self.create_button.setEnabled(False)
        self.name_field.textChanged.connect(self.validate_name)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.name_field.setFocus()

    def validate_name(self, name):
        error = self.parent().review.new_name_error(name)
        self.error.setText(error)
        self.error.setVisible(bool(error))
        valid = bool(name.strip()) and not error
        self.create_button.setEnabled(valid)
        return valid

    def accept(self):
        if self.validate_name(self.name_field.text()):
            super().accept()


class JobSearchEdit(QLineEdit):
    def show_matches(self):
        completer = self.completer()
        completer.setCompletionPrefix(self.text())
        completer.complete()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self.show_matches()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Down and not self.completer().popup().isVisible():
            self.show_matches()
            event.accept()
            return
        super().keyPressEvent(event)


class DestinationDialog(QDialog):
    def __init__(self, parent, jobs, photos, source, count, merge):
        super().__init__(parent)
        self.setWindowTitle("Merge entire job" if merge else "Move selected photos")
        self.setMinimumWidth(408)
        self.target = None
        self.by_label = {job.label(photos): job for job in jobs}
        self.by_name = defaultdict(list)
        for job in jobs:
            if job.name:
                self.by_name[job.name.casefold()].append(job)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(9)
        detail = QLabel()
        detail.setTextFormat(Qt.PlainText)
        detail.setWordWrap(True)
        detail.setText(f"{count} {'photo' if count == 1 else 'photos'} from {source.name or 'unnamed job'}")
        layout.addWidget(detail)
        caption = QLabel("Destination job")
        self.search = JobSearchEdit()
        caption.setBuddy(self.search)
        self.search.setAccessibleName("Search existing jobs")
        self.search.setPlaceholderText("Search by plate, job name or opening filename")
        self.search.setClearButtonEnabled(True)
        self.matches = QCompleter(list(self.by_label), self)
        self.matches.setCaseSensitivity(Qt.CaseInsensitive)
        self.matches.setFilterMode(Qt.MatchContains)
        self.matches.setMaxVisibleItems(5)
        self.search.setCompleter(self.matches)
        layout.addWidget(caption)
        layout.addWidget(self.search)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.confirm = buttons.addButton("Merge job" if merge else "Move photos", QDialogButtonBox.AcceptRole)
        self.confirm.setObjectName("primary")
        primary_icon(self.confirm, parent, "M5 3v4c0 5 12 4 12 10v4 M17 3v18 m-4-4 4 4 4-4" if merge
                     else "M5 12h14 M12 5l7 7-7 7")
        self.confirm.setDefault(True)
        self.confirm.setEnabled(False)
        self.search.textChanged.connect(self.resolve)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.setFocus()

    def resolve(self, text):
        self.target = self.by_label.get(text)
        if self.target is None:
            same_name = self.by_name.get(text.strip().casefold(), ())
            if len(same_name) == 1:
                self.target = same_name[0]
        self.confirm.setEnabled(self.target is not None)

    def accept(self):
        if self.target is not None:
            super().accept()
