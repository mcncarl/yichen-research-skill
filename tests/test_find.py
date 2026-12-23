"""GitHub and Xiaoyuzhou discovery, plus the spoken track of newer Xiaohongshu pages. Offline."""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from yichen_research import cli
from yichen_research.providers.social_free import source_policy
from yichen_research.providers.social_free.adapter import SocialFreeProvider
from yichen_research.providers.social_free.http_utils import HttpResponse
from yichen_research.providers.social_free.platforms_cn import _xhs_subtitle

REPO = {"full_name": "a/b", "private": False, "description": "d", "stargazers_count": 5, "forks_count": 1, "open_issues_count": 0,
        "language": "Python", "license": {"spdx_id": "NOASSERTION"}, "topics": ["x"], "archived": False, "fork": False}


class FindTests(unittest.TestCase):
    def find(self, *argv, answer=None, code=0):
        self.calls = []

        def wire(method, url, headers, body, timeout, follow=True):
            self.calls.append((method, url, headers, body, follow))
            status, payload, extra = answer
            return HttpResponse(status=status, url=url, headers={"content-type": "application/json", **extra}, body=json.dumps(payload).encode())
        text = io.StringIO()
        with patch.object(cli, "default_registry") as registry, redirect_stdout(text):
            registry.return_value.get.return_value = SocialFreeProvider(wire)
            self.assertEqual(cli.main(["find", *argv]), code, text.getvalue())
        return json.loads(text.getvalue())

    def test_only_public_repositories_are_listed_and_no_key_is_sent(self):
        rows = [REPO, {**REPO, "full_name": "secret/one", "private": True}, {**REPO, "full_name": "bad name"}, "junk"]
        out = self.find("github", "agent  skills", "--limit", "5", "--sort", "stars", answer=(200, {"items": rows, "incomplete_results": True}, {}))
        self.assertEqual([row["name"] for row in out["items"]], ["a/b"])
        self.assertIsNone(out["items"][0]["license"])
        self.assertTrue(out["notes"])
        method, url, headers, body, follow = self.calls[0]
        self.assertEqual((method, body, follow), ("GET", None, False))
        self.assertIn("q=agent+skills&per_page=5&sort=stars&order=desc", url)
        self.assertNotIn("authorization", {name.lower() for name in headers})

    def test_rate_limits_and_bad_queries_are_told_apart(self):
        limited = self.find("github", "x", answer=(403, {}, {"x-ratelimit-reset": "1"}), code=2)
        self.assertEqual((limited["errors"][0]["code"], limited["errors"][0]["retry_after_seconds"]), ("public_read_limited", 1))
        self.assertEqual(self.find("github", "x", answer=(422, {}, {}), code=2)["errors"][0]["code"], "unsupported_filter")
        self.assertEqual(self.find("github", "x", answer=(200, {"items": []}, {}))["status"], "empty")

    def test_podcast_search_needs_consent_and_keeps_only_podcast_pages(self):
        episode = "https://www.xiaoyuzhoufm.com/episode/680aeb4adf742084c44ced53"
        answer = (200, {"code": 0, "data": {"results": [{"url": episode + "?s=1", "title": "一期"}, {"url": episode, "title": "重复"},
                                                         {"url": "https://www.xiaoyuzhoufm.com/", "title": "首页"},
                                                         {"url": "https://evil.example/episode/680aeb4adf742084c44ced53", "title": "别处"}]}}, {})
        for argv in (("xiaoyuzhou", "AI"), ("xiaoyuzhou", "AI", "--allow-source", "nitter"), ("xiaoyuzhou", "AI", "--platform-only"),
                     ("xiaoyuzhou", "AI", "--allow-source", "anysearch", "--commercial"), ("github", "AI", "--allow-source", "anysearch")):
            with self.subTest(argv=argv):
                self.assertFalse(self.find(*argv, answer=answer, code=2)["ok"])
                self.assertEqual(self.calls, [])
        out = self.find("xiaoyuzhou", "AI", "--allow-source", "anysearch", answer=answer)
        self.assertEqual([(row["kind"], row["url"]) for row in out["items"]], [("episode", episode)])
        self.assertIn("site:xiaoyuzhoufm.com AI", json.loads(self.calls[0][3])["query"])

    def test_private_text_paid_tiers_and_limits_are_refused(self):
        for argv in (("github", "token: abcdef"), ("github", " "), ("github", "x", "--tier", "sba"), ("github", "x", "--limit", "51"),
                     ("xiaoyuzhou", "x", "--limit", "11", "--allow-source", "anysearch"), ("github", "x", "--format", "markdown")):
            with self.subTest(argv=argv):
                self.assertFalse(self.find(*argv, answer=(200, {}, {}), code=2)["ok"])
                self.assertEqual(self.calls, [])

    def test_new_recipients_are_disclosed(self):
        catalog = source_policy.catalog()
        self.assertIn("api.github.com", [row["host"] for row in catalog["auxiliary_http"]])
        self.assertEqual(catalog["optional_skills"][0]["skill"], "yichen-asr")


class SpokenTrackTests(unittest.TestCase):
    def test_the_original_language_track_wins(self):
        packed = {"video": {"subtitles": {"en": [{"language": "en", "url": "https://a/en"}], "source": [{"language": "zh-CN", "url": "https://a/zh"}]}}}
        for note in ({"mediaV2": json.dumps(packed)}, {"consumer": {"mediaV2": packed}}):
            self.assertEqual(_xhs_subtitle(note), "https://a/zh")
        for note in ({}, {"mediaV2": "not json"}, {"mediaV2": {"video": {"subtitles": []}}}, {"mediaV2": "[1]"}):
            self.assertIsNone(_xhs_subtitle(note))


if __name__ == "__main__":
    unittest.main()
