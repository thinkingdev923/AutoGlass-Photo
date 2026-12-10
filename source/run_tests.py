"""Runs every automated test: the unit tests, then the UI smoke test.

    python run_tests.py
"""
from pathlib import Path
import os
import subprocess
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here / "src"), str(here / "tests")]
# Tests open real Qt windows; keep them off screen.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

result = unittest.TextTestRunner().run(unittest.defaultTestLoader.discover(str(here / "tests")))
if not result.wasSuccessful():
    sys.exit(1)
# The smoke test makes its own QApplication, so it needs a process of its own.
smoke = subprocess.run([sys.executable, str(here / "tests" / "test_sorter" / "test_ui_smoke.py")],
                       env={**os.environ, "PYTHONPATH": str(here / "src")})
sys.exit(smoke.returncode)
