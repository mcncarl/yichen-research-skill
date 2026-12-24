"""The packaged doctor explains what is missing on this computer."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / "skills/yichen-research"


class DoctorHints(unittest.TestCase):
    def test_missing_downloader_is_explained(self):
        with tempfile.TemporaryDirectory() as home:
            proc = subprocess.run([sys.executable, "-IB", "scripts/run.py", "--tier", "free", "doctor"], cwd=SKILL,
                                  env={"HOME": home, "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"},
                                  capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertIsInstance(report["hints"], list)
        if not report["free_tier"]["yt_dlp"]:
            self.assertTrue(any("yt-dlp" in hint for hint in report["hints"]))


if __name__ == "__main__":
    unittest.main()
