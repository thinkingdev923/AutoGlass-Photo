"""Launch screen: the shop password opens the app. There is no way past it without one."""
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLineEdit, QVBoxLayout
from shared.interface import app_icon, apply_theme, button, label
from security import access


def password_field(name):
    field = QLineEdit()
    field.setEchoMode(QLineEdit.Password)
    field.setAccessibleName(name)
    return field


class PasswordDialog(QDialog):
    """Sets the first password, or changes it with the current one."""
    def __init__(self, parent, path, needs_current):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle("Change shop password" if needs_current else "Set shop password")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 16)
        layout.addWidget(label(self.windowTitle(), "heading"))
        note = label(f"Only the administrator's Windows account can save the password file:\n{path}", "detail")
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        self.current = password_field("Current password") if needs_current else None
        if self.current:
            form.addRow("Current password", self.current)
        self.new = password_field("New password")
        self.confirm = password_field("Repeat new password")
        form.addRow("New password", self.new)
        form.addRow("Repeat new password", self.confirm)
        layout.addLayout(form)
        self.error = label("", "detail")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Cancel", self.reject))
        self.save_btn = button("Save", self.save, "primary")
        buttons.addWidget(self.save_btn)
        layout.addLayout(buttons)

    def save(self):
        if self.new.text() != self.confirm.text():
            self.error.setText("The new passwords don't match.")
            return
        try:
            access.set_password(self.path, self.new.text(), self.current.text() if self.current else None)
        except (ValueError, access.AccessError) as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class UnlockDialog(QDialog):
    def __init__(self, config=access.CONFIG):
        super().__init__()
        self.setWindowTitle("Autoglass Photo Sorter")
        self.setWindowIcon(app_icon())
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Autoglass Photo Sorter", "title"))
        self.message = label("", "detail")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.password = password_field("Shop password")
        self.password.setPlaceholderText("Shop password")
        self.password.returnPressed.connect(self.unlock)
        layout.addWidget(self.password)
        buttons = QHBoxLayout()
        self.change_btn = button("Change password…", self.change)
        buttons.addWidget(self.change_btn)
        buttons.addStretch()
        self.quit_btn = button("Quit", self.reject)
        self.retry_btn = button("Retry", self.refresh)
        self.unlock_btn = button("Open", self.unlock, "primary")
        for b in (self.quit_btn, self.retry_btn, self.unlock_btn):
            buttons.addWidget(b)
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
        self.change_btn.setText("Change password…" if ready else "Set password…")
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

    def change(self):
        dialog = PasswordDialog(self, self.path, needs_current=self.kind == "ready")
        if dialog.exec() == QDialog.Accepted:
            self.refresh()
            self.message.setText("Password saved. Enter the new password to open the app.")


def unlock(config=access.CONFIG):
    """True once the shop password is entered. The app must not open otherwise."""
    theme = QSettings("Autoglass Photo Sorter", "Photo Sorter").value("appearance/theme")
    apply_theme("light" if theme == "light" else "dark")
    return UnlockDialog(config).exec() == QDialog.Accepted
