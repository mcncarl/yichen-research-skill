"""Saved results that were edited, truncated or written by another tool fail cleanly, never with a traceback."""
import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yichen_research import cli

ITEM = {"platform": "x", "item_type": "post", "url": "https://x.com/demo/status/123", "title": "Sample",
        "text": "Sample text", "metrics": {"views": 10, "likes": 2}, "missing_fields": [], "extra": {}}


class SavedJson(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["--tier", "free", *argv])
        return code, json.loads(out.getvalue())

    def aggregate(self, data):
        path = self.folder / "saved.json"
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return self.run_cli("aggregate", str(path))

    def test_byte_order_mark_is_accepted(self):
        code, result = self.aggregate(b"\xef\xbb\xbf" + json.dumps({"items": [ITEM], "count": 1}).encode())
        self.assertEqual((code, result["total_input_items"]), (0, 1))

    def test_unusable_numbers_are_refused(self):
        for value in (b"NaN", b"Infinity", b"-Infinity", b"1e999"):
            code, result = self.aggregate(b'{"items":[],"x":' + value + b"}")
            self.assertEqual(code, 2)
            self.assertIn("Invalid JSON constant", result["error"])

    def test_edited_or_truncated_lists_are_refused(self):
        for data in ({"items": [], "count": 5}, {"items": [ITEM, "text"], "count": 2}, {"items": [ITEM], "count": True},
                     {"items": [dict(ITEM, platform=["x"])]}, {"items": [dict(ITEM, metrics=[1])]},
                     {"items": [dict(ITEM, missing_fields="title")]}, [], None):
            with self.subTest(data=data):
                code, result = self.aggregate(data)
                self.assertEqual((code, result["ok"]), (2, False))

    def test_deep_nesting_and_oversized_files_are_refused(self):
        code, result = self.aggregate(b'{"items":' + b"[" * 200_000)
        self.assertEqual(code, 2)
        with patch.object(cli, "_MAX_JSON_INPUT_BYTES", 20):
            code, result = self.aggregate({"items": [ITEM]})
        self.assertEqual(code, 2)
        self.assertIn("too large", result["error"])

    def test_huge_metrics_do_not_overflow(self):
        rows = [dict(ITEM, url=f"https://x.com/demo/status/{n}", metrics={"views": views, "likes": 1})
                for n, views in ((1, 10**400), (2, 10**399), (3, 1), (4, 1))]
        code, result = self.aggregate({"items": rows})
        self.assertEqual((code, result["total_input_items"]), (0, 4))

    def test_random_edits_never_raise(self):
        rng = random.Random(20261224)
        junk = [None, True, -1, 10**400, 1.5, "", "text", [], ["x"], {}, {"a": 1}]
        for _ in range(300):
            row, doc = dict(ITEM), {"items": [], "count": 1, "action": "post", "extra": {}}
            row[rng.choice([*ITEM, "provider_id", "source_tier", "published_at", "author"])] = rng.choice(junk)
            doc["items"] = [row]
            if rng.random() < 0.4:
                doc[rng.choice(["items", "count", "extra", "billing", "warnings", "errors"])] = rng.choice(junk)
            code, _ = self.aggregate(doc)
            self.assertIn(code, (0, 2), doc)

    def test_merging_random_edits_never_raises(self):
        rng = random.Random(1224)
        junk = [None, True, 0, "", "text", [], [1], {}, {"plan": 1}]
        plan = "g1.1." + "a" * 32
        for _ in range(300):
            free = {"items": [], "count": 0, "action": "post", "follow_up": {"plan": plan}}
            paid = {"status": "completed", "items": [ITEM], "count": 1, "action": "post", "batch_id": "receipt",
                    "supplement_plan": plan, "supplement_inputs": [1], "billing": {"charged_credits": 1}}
            for doc in (free, paid):
                if rng.random() < 0.7:
                    doc[rng.choice(list(doc))] = rng.choice(junk)
            names = []
            for name, doc in (("free.json", free), ("paid.json", paid)):
                (self.folder / name).write_text(json.dumps(doc), encoding="utf-8")
                names.append(str(self.folder / name))
            code, _ = self.run_cli("merge-gaps", *names)
            self.assertIn(code, (0, 2), (free, paid))

    def test_our_own_bugs_are_not_hidden(self):
        with patch.object(cli, "setup_guide", side_effect=TypeError("bug")), self.assertRaises(TypeError):
            cli.main(["setup", "x"])


if __name__ == "__main__":
    unittest.main()
