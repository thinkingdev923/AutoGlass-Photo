import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QDialog
from security import access
from security.access import AccessError, check, password_file, read_record, set_password
from security.unlock_dialog import GuideDialog, PasswordDialog, UnlockDialog


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.server = self.base/"server"/"Autoglass"
        self.server.mkdir(parents=True)
        self.path = self.server/"password.json"
        self.config = self.base/"access.ini"
        self.config.write_text(f"[access]\npassword_file = {self.path}\n", encoding="utf-8")

    def kind(self, path):
        with self.assertRaises(AccessError) as caught:
            read_record(path)
        return caught.exception.kind


class PasswordFileTests(Base):
    def test_salted_hash_only(self):
        set_password(self.path, "correct horse")
        self.assertTrue(check(self.path, "correct horse"))
        self.assertFalse(check(self.path, "correct horsE"))
        self.assertFalse(check(self.path, ""))
        text = self.path.read_text()
        self.assertNotIn("correct", text)
        first_salt = json.loads(text)["salt"]
        set_password(self.path, "correct horse", "correct horse")
        self.assertNotEqual(json.loads(self.path.read_text())["salt"], first_salt)
        self.assertEqual([p.name for p in self.server.iterdir()], ["password.json"])

    def test_change_needs_the_current_password(self):
        set_password(self.path, "first password")
        for current in (None, "wrong password"):
            with self.assertRaisesRegex(ValueError, "current password is not correct"):
                set_password(self.path, "second password", current)
        set_password(self.path, "second password", "first password")
        # The next launch on any workstation accepts only the new password.
        self.assertFalse(check(self.path, "first password"))
        self.assertTrue(check(self.path, "second password"))

    def test_short_password_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least 8"):
            set_password(self.path, "short")
        self.assertFalse(self.path.exists())

    def test_every_failure_is_named(self):
        self.assertEqual(self.kind(self.base/"offline"/"password.json"), "unreachable")
        self.assertEqual(self.kind(self.path), "unset")
        for text in ("not json", "{}", '{"algorithm": "md5"}',
                     json.dumps({**access.make_record("password1"), "n": 2**30}),
                     json.dumps({**access.make_record("password1"), "r": 8.0})):
            self.path.write_text(text)
            self.assertEqual(self.kind(self.path), "damaged")

    def test_unreadable_file_or_server_is_unreachable(self):
        set_password(self.path, "password1")
        with patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertEqual(self.kind(self.path), "unreachable")
        with patch.object(Path, "read_text", side_effect=OSError("network name no longer available")):
            self.assertEqual(self.kind(self.path), "unreachable")
        with self.assertRaises(AccessError):
            set_password(self.base/"offline"/"password.json", "password1")

    def test_damaged_file_can_be_reset_by_the_administrator(self):
        self.path.write_text("garbage")
        set_password(self.path, "fresh password")
        self.assertTrue(check(self.path, "fresh password"))

    def test_staff_without_write_permission_cannot_change_it(self):
        set_password(self.path, "password1")
        with patch("tempfile.mkstemp", side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, "administrator's account"):
                set_password(self.path, "password2", "password1")
        self.assertTrue(check(self.path, "password1"))

    def test_location_comes_from_access_ini(self):
        self.assertEqual(password_file(self.config), self.path)
        for text in (None, "[access]\n", "[other]\npassword_file = x\n"):
            missing = self.base/"missing.ini"
            if text is not None:
                missing.write_text(text)
            with self.assertRaises(AccessError) as caught:
                password_file(missing)
            self.assertEqual(caught.exception.kind, "setup")


class UnlockDialogTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def shown(self, dialog):
        return {name for name in ("password", "unlock_btn", "retry_btn", "change_btn", "quit_btn")
                if not getattr(dialog, name).isHidden()}

    def test_right_password_opens_wrong_one_does_not(self):
        set_password(self.path, "shop password")
        dialog = UnlockDialog(self.config)
        self.assertEqual(self.shown(dialog), {"password", "unlock_btn", "change_btn", "quit_btn"})
        dialog.password.setText("guess guess")
        dialog.unlock_btn.click()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("isn't right", dialog.message.text())
        self.assertEqual(dialog.password.text(), "")
        dialog.password.setText("shop password")
        dialog.unlock_btn.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_unreachable_server_offers_retry_never_a_way_in(self):
        set_password(self.path, "shop password")
        moved = self.base/"server-offline"
        (self.base/"server").rename(moved)
        dialog = UnlockDialog(self.config)
        self.assertEqual(self.shown(dialog), {"retry_btn", "quit_btn"})
        self.assertIn("Can't reach", dialog.message.text())
        moved.rename(self.base/"server")
        dialog.retry_btn.click()
        self.assertEqual(dialog.kind, "ready")

    def test_server_lost_while_typing(self):
        set_password(self.path, "shop password")
        dialog = UnlockDialog(self.config)
        self.path.unlink()
        dialog.password.setText("shop password")
        dialog.unlock_btn.click()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.kind, "unset")

    def test_missing_setup_only_allows_quit(self):
        dialog = UnlockDialog(self.base/"no-such.ini")
        self.assertEqual(self.shown(dialog), {"quit_btn"})
        self.assertIn("access.ini", dialog.message.text())

    def test_help_is_available_before_signing_in(self):
        set_password(self.path, "shop password")
        for config in (self.config, self.base/"no-such.ini"):
            dialog = UnlockDialog(config)
            self.assertFalse(dialog.help_btn.isHidden())
            opened = []
            with patch.object(GuideDialog, "exec", lambda guide: opened.append(guide)):
                dialog.help_btn.click()
            guide, = opened
            topics = [guide.topics.item(n).text() for n in range(guide.topics.count())]
            self.assertEqual(topics[:2], ["About this app", "Open the app"])

    def test_first_password_then_change(self):
        dialog = UnlockDialog(self.config)
        self.assertEqual(dialog.kind, "unset")
        self.assertEqual(dialog.change_btn.text(), "Set password…")
        first = PasswordDialog(dialog, self.path, needs_current=False)
        first.new.setText("first password")
        first.confirm.setText("first passw0rd")
        first.save_btn.click()
        self.assertIn("don't match", first.error.text())
        first.confirm.setText("first password")
        first.save_btn.click()
        self.assertEqual(first.result(), QDialog.Accepted)
        dialog.refresh()
        self.assertEqual(dialog.change_btn.text(), "Change password…")
        change = PasswordDialog(dialog, self.path, needs_current=True)
        change.current.setText("not it at all")
        change.new.setText("second password")
        change.confirm.setText("second password")
        change.save_btn.click()
        self.assertIn("not correct", change.error.text())
        change.current.setText("first password")
        change.save_btn.click()
        self.assertTrue(check(self.path, "second password"))


if __name__ == "__main__":
    unittest.main()
