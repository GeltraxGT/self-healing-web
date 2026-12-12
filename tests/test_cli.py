"""Tests for bin/heal: exit codes, help, check on a temp directory.

demo/bench/check need the real healweb package (parallel slice); when
it is absent the CLI must exit 2 with a clear message, and these tests
assert exactly that instead of failing.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEAL = ROOT / "bin" / "heal"
sys.path.insert(0, str(ROOT))


def healweb_present():
    try:
        import healweb  # noqa: F401
    except ImportError:
        return False
    return True


def run_heal(*args):
    return subprocess.run(
        [sys.executable, str(HEAL), *args],
        capture_output=True, text=True, timeout=60)


class TestCliSurface(unittest.TestCase):
    def test_heal_is_executable(self):
        import os
        self.assertTrue(os.access(HEAL, os.X_OK))

    def test_help_exits_0_and_names_commands(self):
        result = run_heal("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for word in ("demo", "bench", "check"):
            self.assertIn(word, result.stdout)

    def test_no_args_is_usage_error_2(self):
        result = run_heal()
        self.assertEqual(result.returncode, 2)
        self.assertIn("demo", result.stdout + result.stderr)

    def test_unknown_command_is_usage_error_2(self):
        result = run_heal("explode")
        self.assertEqual(result.returncode, 2)

    def test_check_missing_directory_is_2(self):
        result = run_heal("check", "/nonexistent-heal-dir-xyz")
        self.assertEqual(result.returncode, 2)


class TestCliWithOrWithoutHealweb(unittest.TestCase):
    def test_demo(self):
        result = run_heal("demo", "--seed", "1")
        if healweb_present():
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("synthetic", result.stdout)
            self.assertIn("refusals", result.stdout)
        else:
            self.assertEqual(result.returncode, 2)
            self.assertIn("healweb", result.stderr)

    def test_bench(self):
        result = run_heal("bench", "--cases", "6", "--seed", "1")
        if healweb_present():
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("repair_rate", result.stdout)
        else:
            self.assertEqual(result.returncode, 2)
            self.assertIn("healweb", result.stderr)

    def test_check_clean_and_broken_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text(
                '<a href="about.html">About</a>'
                '<img src="assets/logo.svg">', encoding="utf-8")
            (root / "about.html").write_text("<p>hi</p>", encoding="utf-8")
            (root / "assets").mkdir()
            (root / "assets" / "logo.svg").write_text(
                "<svg></svg>", encoding="utf-8")

            clean = run_heal("check", str(root))
            if not healweb_present():
                self.assertEqual(clean.returncode, 2)
                self.assertIn("healweb", clean.stderr)
                return
            self.assertEqual(clean.returncode, 0, clean.stderr)
            self.assertIn("no issues", clean.stdout)

            (root / "assets" / "logo.svg").unlink()
            broken = run_heal("check", str(root))
            self.assertEqual(broken.returncode, 1)
            self.assertIn("missing_asset", broken.stdout)
            self.assertIn("assets/logo.svg", broken.stdout)


if __name__ == "__main__":
    unittest.main()
