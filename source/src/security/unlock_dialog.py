"""Launch screen: the shop password opens the app. There is no way past it without one."""
from pathlib import Path
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout
from shared.interface import (GuideDialog, app_icon, apply_theme, button, camera_mark, label,
    line_icon, theme_colors)
from security import access

GUIDE = Path(__file__).resolve().parents[2] / "Staff-Guide.txt"


def current_theme():
    return QSettings("Autoglass Photo Sorter", "Photo Sorter").value("appearance/theme")


def password_field(name):
    field = QLineEdit()
    field.setObjectName("big")
    field.setEchoMode(QLineEdit.Password)
    field.setAccessibleName(name)
    return field


class PasswordDialog(QDialog):
    """Sets the first password, or changes it with the current one."""
    def __init__(self, parent, path, needs_current):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle("Change shop password" if needs_current else "Set shop password")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(10)
        layout.addWidget(label(self.windowTitle(), "heading"))
        note = label(f"Only the administrator's Windows account can save the password file:\n{path}", "detail")
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.current = password_field("Current password") if needs_current else None
        if self.current:
            form.addRow("Current password", self.current)
        self.new = password_field("New password")
        self.confirm = password_field("Repeat new password")
        form.addRow("New password", self.new)
        form.addRow("Repeat new password", self.confirm)
        layout.addLayout(form)
        self.error = label("", "notice")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Cancel", self.reject))
        self.save_btn = button("Save", self.save, "primary")
        buttons.addWidget(self.save_btn)
        layout.addLayout(buttons)

    def save(self):
        if self.new.text() != self.confirm.text():
            self.show_error("The new passwords don't match.")
            return
        try:
            access.set_password(self.path, self.new.text(), self.current.text() if self.current else None)
        except (ValueError, access.AccessError) as exc:
            self.show_error(str(exc))
            return
        self.accept()

    def show_error(self, text):
        self.error.setText(text)
        self.error.show()


class UnlockDialog(QDialog):
    def __init__(self, config=access.CONFIG):
        super().__init__()
        self.setWindowTitle("Autoglass Photo Sorter")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 30, 36, 20)
        layout.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(camera_mark(64))
        mark.setAlignment(Qt.AlignCenter)
        layout.addWidget(mark)
        layout.addSpacing(4)
        title = label("Autoglass Photo Sorter", "title")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.message = label("", "detail")
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.message)
        layout.addSpacing(10)
        self.password = password_field("Shop password")
        self.password.setPlaceholderText("Shop password")
        self.password.returnPressed.connect(self.unlock)
        layout.addWidget(self.password)
        self.unlock_btn = button("Open", self.unlock, "primary")
        self.retry_btn = button("Retry", self.refresh, "primary")
        for b in (self.unlock_btn, self.retry_btn):
            b.setMinimumHeight(38)
            layout.addWidget(b)
        layout.addSpacing(12)
        buttons = QHBoxLayout()
        self.change_btn = button("Change Password", self.change, "small")
        buttons.addWidget(self.change_btn)
        buttons.addStretch()
        # Help works before the password, so staff can read how to open the app.
        self.help_btn = button("Help", self.show_help, "small")
        buttons.addWidget(self.help_btn)
        self.quit_btn = button("Quit", self.reject, "small")
        buttons.addWidget(self.quit_btn)
        colors = theme_colors(current_theme())
        for b, path in ((self.change_btn, "M11 17a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z M10 14 21 3 M17 7l3 3 M15 9l2 2"),
                        (self.help_btn, "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0Z "
                                        "M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3 M12 17h.01"),
                        (self.quit_btn, "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4 M16 17l5-5-5-5 M21 12H9")):
            b.setIcon(line_icon(path, colors["ink"], colors["disabled"]))
        layout.addLayout(buttons)
        try:
            self.path = access.password_file(config)
            self.refresh()
        except access.AccessError as exc:
            self.path = None
            self.show_state(exc.kind, str(exc))

    def refresh(self):
        try:
            access.read_record(self.path)
            self.show_state("ready", "Enter the shop password to open the app.")
        except access.AccessError as exc:
            self.show_state(exc.kind, str(exc))

    def show_state(self, kind, message):
        self.kind = kind
        self.message.setText(message)
        ready = kind == "ready"
        self.password.setVisible(ready)
        self.unlock_btn.setVisible(ready)
        self.retry_btn.setVisible(kind in ("unreachable", "unset", "damaged"))
        self.change_btn.setVisible(kind in ("ready", "unset", "damaged"))
        self.change_btn.setText("Change Password" if ready else "Set Password")
        (self.password if ready else self.retry_btn if not self.retry_btn.isHidden() else self.quit_btn).setFocus()

    def unlock(self):
        try:
            correct = access.check(self.path, self.password.text())
        except access.AccessError as exc:
            self.show_state(exc.kind, str(exc))
            return
        if correct:
            self.accept()
        else:
            self.password.clear()
            self.message.setText("That password isn't right. Try again.")

    def show_help(self):
        GuideDialog(self, GUIDE, theme_colors(current_theme())).exec()

    def change(self):
        dialog = PasswordDialog(self, self.path, needs_current=self.kind == "ready")
        if dialog.exec() == QDialog.Accepted:
            self.refresh()
            self.message.setText("Password saved. Enter the new password to open the app.")


def unlock(config=access.CONFIG):
    """True once the shop password is entered. The app must not open otherwise."""
    apply_theme("light" if current_theme() == "light" else "dark")
    return UnlockDialog(config).exec() == QDialog.Accepted
