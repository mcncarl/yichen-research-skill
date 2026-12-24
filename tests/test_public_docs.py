"""The introduction once grew to 33,000 characters because every release added a section. Keep it a front page."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("README.md", "README.zh-CN.md", "CONTRIBUTING.md", "docs/cli.md", "docs/cli.zh-CN.md",
         "examples/first-time-campers.md", "examples/first-time-campers.zh-CN.md")


def anchors(text):
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    titles = re.findall(r"^#{1,6} (.+)$", text, re.M)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


class PublicDocs(unittest.TestCase):
    def test_introductions_stay_short(self):
        for name in ("README.md", "README.zh-CN.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertLess(len(text), 12_000, f"{name}: move reference material to docs/cli")
            self.assertIn("npx skills add mcncarl/yichen-research-skill", text)

    def test_local_links_images_and_sections_exist(self):
        for name in PAGES:
            page = ROOT / name
            text = page.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"```.*?```", "", text, flags=re.S)):
                if re.match(r"[a-z][a-z0-9+.-]*:", target):
                    continue
                path, _, section = target.partition("#")
                linked = (page.parent / path).resolve() if path else page
                with self.subTest(page=name, target=target):
                    self.assertTrue(linked.exists())
                    if section and linked.suffix == ".md":
                        self.assertIn(section.lower(), anchors(linked.read_text(encoding="utf-8")))

    def test_both_languages_cover_the_same_sections(self):
        for one, other in (("README.md", "README.zh-CN.md"), ("docs/cli.md", "docs/cli.zh-CN.md")):
            count = [len(re.findall(r"^#{1,6} ", re.sub(r"```.*?```", "", (ROOT / name).read_text(encoding="utf-8"),
                                                      flags=re.S), re.M)) for name in (one, other)]
            self.assertEqual(*count, f"{one} and {other}")


if __name__ == "__main__":
    unittest.main()
