"""Exercises the portable offline research layer without fetching or submitting anything."""
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from yichen_research import cli
from yichen_research.evidence import review

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/yichen-research"


def ledger():
    return {
        "decision": "Does the trial cover five reports a month?",
        "start_date": "2025-02-01", "as_of": "2025-05-31",
        "subjects": ["A"], "criteria": ["monthly"],
        "evidence": [{
            "subject": "A", "criterion": "monthly", "finding": "5 per month",
            "source_group": "release", "source": "fixture", "locator": "p2",
            "excerpt": "Free users get 5.", "checked": True, "relation": "supports",
            "event_date": "2025-04-24", "published_at": "2025-04-24",
        }]
    }


class EvidenceReviewTests(unittest.TestCase):
    def test_review_never_issues_truth_or_spending_approval(self):
        result = review(ledger())
        self.assertEqual(result["status"], "needs_judgment")
        self.assertEqual(result["cells"][0]["rows"][0]["issues"], [])
        self.assertNotIn("approved", result)

    def test_quota_typo_is_not_a_substring_match(self):
        for claim, excerpt in [("50", "5"), ("5", "50"), ("5", "5.3"), ("5%", "5"), ("5", "-5")]:
            data = ledger()
            data["evidence"][0].update(finding=claim, excerpt=excerpt)
            row = review(data)["cells"][0]["rows"][0]
            self.assertIn("number_not_in_excerpt", row["issues"])
            self.assertEqual(row["unmatched_numbers"], [claim])
        data = ledger()
        data["evidence"][0].update(finding="５０００", excerpt="5,000")
        self.assertEqual(review(data)["cells"][0]["rows"][0]["issues"], [])

    def test_labels_determine_missing_cells(self):
        data = ledger()
        data["subjects"].append("B")
        data["criteria"].append("sources")
        got = review(data)
        self.assertEqual(got["status"], "needs_evidence_review")
        self.assertEqual([(c["subject"], c["criterion"]) for c in got["cells"]
                          if c["status"] == "missing"],
                         [("A", "sources"), ("B", "monthly"), ("B", "sources")])
        data["evidence"][0]["subject"] = "Other"
        with self.assertRaises(ValueError):
            review(data)

    def test_missing_locator_snippet_and_time_leakage(self):
        for field, invalid, warning in [
                ("locator", " ", "missing_locator"), ("checked", "true", "unverified"),
                ("checked", 1, "unverified"), ("source", "", "missing_source"),
                ("excerpt", None, "missing_excerpt"), ("published_at", "", "missing_published_at"),
                ("published_at", "2025-06-01", "published_at_outside_window"),
                ("event_date", "2025-01-31", "event_date_outside_window"),
                ("event_date", "2025-06-01", "event_date_outside_window")]:
            data = ledger()
            data["evidence"][0][field] = invalid
            cell = review(data)["cells"][0]
            self.assertIn(warning, cell["rows"][0]["issues"])
            self.assertEqual((cell["support_groups"], cell["status"]), (0, "check_rows"))

    def test_same_origin_duplicate_and_counterevidence(self):
        data = ledger()
        first = data["evidence"][0]
        data["evidence"].append(dict(first, source="reprint"))
        self.assertEqual(review(data)["cells"][0]["support_groups"], 1)
        data["evidence"].append(dict(first, source="denial", relation="contradicts"))
        self.assertEqual(review(data)["cells"][0]["status"], "conflict_review")

    def test_later_change_is_not_a_conflict_at_cutoff(self):
        data = ledger()
        first = data["evidence"][0]
        later = dict(first, relation="contradicts", published_at="2025-06-02",
                     event_date="2025-06-02", source_group="second")
        data["evidence"].append(later)
        cell = review(data)["cells"][0]
        self.assertEqual(cell["status"], "check_rows")
        self.assertEqual(cell["excluded_by_date"], [2])
        self.assertEqual(cell["support_groups"], 1)
        # A retrospective article about an in-window event cannot establish
        # what was publicly known by the cutoff either.
        later["event_date"] = first["event_date"]
        self.assertEqual(review(data)["cells"][0]["excluded_by_date"], [2])
        later["published_at"] = first["published_at"]
        self.assertEqual(review(data)["cells"][0]["status"], "conflict_review")

    def test_unsupported_counterclaim_needs_review(self):
        data = ledger()
        data["evidence"][0]["relation"] = "contradicts"
        self.assertEqual(review(data)["cells"][0]["status"], "counterevidence_only")
        data["evidence"][0]["checked"] = False
        self.assertEqual(review(data)["cells"][0]["status"], "check_rows")

    def test_competitor_example_separates_conflict_from_newer_release(self):
        sample = json.loads((ROOT / "examples/competitor-review.json").read_text(encoding="utf-8"))
        result = review(sample)
        self.assertEqual([c["status"] for c in result["cells"]],
                         ["needs_judgment", "conflict_review", "counterevidence_only", "needs_judgment"])
        self.assertEqual(result["cells"][2]["excluded_by_date"], [6])

    def test_input_errors(self):
        for value in (None, [], {}, dict(ledger(), start_date="2025-12-10"),
                      dict(ledger(), criteria=["a", "a"]), dict(ledger(), evidence=[None]),
                      dict(ledger(), as_of="2025-02-29")):
            with self.assertRaises(ValueError):
                review(value)

    def test_cli_stdin_without_provider_or_state(self):
        data = ledger()
        data["evidence"][0]["extra"] = {"non_commercial_only": True}
        for flags, expected in [([], 0), (["--commercial"], 2)]:
            with patch("sys.stdin", io.StringIO(json.dumps(data))), redirect_stdout(io.StringIO()) as out, \
                    patch.object(cli, "default_registry", side_effect=AssertionError("provider created")):
                self.assertEqual(cli.main(["review-evidence", "-", *flags]), expected)
            result = json.loads(out.getvalue())
            if expected:
                self.assertIn("Restricted evidence", result["error"])
            else:
                self.assertTrue(result["restrictions"]["non_commercial_only"])

    def test_empty_methods_do_not_require_files_in_git_or_in_the_distribution(self):
        # Git drops empty directories. Building must not depend on a marker file.
        package = runpy.run_path(str(ROOT / "scripts/package_skill.py"))
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory).resolve()  # macOS serves /var through a link
            checkout = directory / "checkout"
            checkout.mkdir()
            for item in SKILL.rglob("*"):
                if item.is_file() and "__pycache__" not in item.parts:
                    rel = item.relative_to(SKILL)
                    self.assertNotEqual(rel.parts[0], "methods")
                    dest = checkout / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(item.read_bytes())
            target = directory / "bundle"
            with patch.dict(package["build"].__globals__, {"SKILL": checkout}):
                self.assertEqual(package["skill_drift"](), [])
                self.assertFalse((checkout / "methods").exists())
                package["build"](target)
                self.assertEqual(list((target / "methods").iterdir()), [])
                self.assertEqual(package["skill_drift"](write=True), [])
                self.assertEqual(list((checkout / "methods").iterdir()), [])
                stray = checkout / "methods/old-task.md"
                stray.write_text("unregistered", encoding="utf-8")
                self.assertTrue(package["skill_drift"]())
                self.assertEqual(stray.read_text(encoding="utf-8"), "unregistered")

    def test_packed_tasks_reachable_and_example_runs_from_fresh_home(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "yichen-research"
            runpy.run_path(str(ROOT / "scripts/package_skill.py"))["build"](target)
            seen, todo = set(), [target / "SKILL.md"]
            while todo:
                doc = todo.pop().resolve()
                if doc in seen:
                    continue
                seen.add(doc)
                doc.relative_to(target.resolve())
                body = doc.read_text(encoding="utf-8")
                for link in re.findall(r"\]\(([^)]+\.md)(?:#[^)]+)?\)", body):
                    if "://" not in link:
                        todo.append(doc.parent / link)
            packed = {p.relative_to(target.resolve()).as_posix() for p in seen}
            tasks = {"competitor-analysis", "product-research", "industry-research",
                     "user-research", "content-analysis", "brand-monitoring"}
            self.assertEqual({f"tasks/{task}.md" for task in tasks},
                             {path for path in packed if path.startswith("tasks/")})
            self.assertTrue({"providers/sources.md", "analysis/tools.md",
                             "references/social-data.md", "references/evidence.md"} <= packed)
            self.assertFalse(any(path.startswith("methods/") for path in packed))
            self.assertEqual(len([p for p in seen if p.parent.name == "templates"]), 3)
            doc = (target / "references/evidence.md").read_text(encoding="utf-8")
            payload = doc.split("```json\n")[1].split("```")[0]
            cmd = [sys.executable, "-IB", str(target / "scripts/run.py"), "review-evidence", "-"]
            opts = dict(input=payload, text=True, capture_output=True, cwd=directory,
                        env={"HOME": directory, "LANG": "en_US.UTF-8"}, timeout=15)
            proc = subprocess.run(cmd, check=True, **opts)
            self.assertEqual([c["status"] for c in json.loads(proc.stdout)["cells"]],
                             ["needs_judgment", "missing"])
            self.assertEqual(os.listdir(directory), ["yichen-research"])
