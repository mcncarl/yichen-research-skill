"""Impossible numbers are refused before any plan is made."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from yichen_research import cli


def run(*argv):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        code = cli.main(["--tier", "free", *argv])
    return code, out.getvalue() + err.getvalue()


class NumericValidation(unittest.TestCase):
    def test_zero_limit_is_refused_for_a_plan(self):
        code, out = run("search", "--query", "x", "--limit", "0", "--plan")
        self.assertEqual(code, 2)
        self.assertIn("Limit must be positive", out)

    def test_negative_token_budget_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "saved.json"
            path.write_text('{"items":[]}', encoding="utf-8")
            code, out = run("aggregate", str(path), "--token-budget", "-5")
        self.assertEqual(code, 2)
        self.assertIn("non-negative", out)


if __name__ == "__main__":
    unittest.main()
