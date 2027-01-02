"""The optional Keenable index is opt-in, keyless and limited to the requested platform."""
import json
import unittest
from unittest.mock import Mock

from yichen_research import cli
from yichen_research.providers.social_free.adapter import SocialFreeProvider
from yichen_research.providers.social_free.discovery import MirrorHealthPool
from yichen_research.providers.social_free.http_utils import HttpResponse

URL = "https://api.keenable.ai/v1/search/public"
NOTE = "https://www.xiaohongshu.com/explore/6a9a8cf0000000000b0366f6"


def answer(status=200, rows=(), headers=None):
    return HttpResponse(status, URL, headers or {}, json.dumps({"results": list(rows)}).encode())


class KeenableIndexTest(unittest.TestCase):
    def search(self, wire, query="xiaohongshu:camping", allow=("keenable",), **options):
        provider = SocialFreeProvider(wire)
        provider.discovery_pool = MirrorHealthPool()
        return provider.search([query], limit=3, read_limit=0, explain=True, allow_sources=allow, **options)

    def index_calls(self, wire):
        return [call.args for call in wire.call_args_list if call.args[1] == URL]

    def test_sends_keyword_and_site_without_a_key(self):
        wire = Mock(return_value=answer(rows=[
            {"url": NOTE, "title": "Camping list", "description": "", "snippet": "camping tents compared"},
            {"url": "https://example.com/other", "title": "camping", "snippet": "off platform"},
        ]))
        result = self.search(wire)
        (method, _, headers, body, _, redirects), = self.index_calls(wire)
        self.assertEqual((method, redirects), ("POST", False))
        self.assertEqual(json.loads(body), {"query": "camping", "site": "xiaohongshu.com", "max_results": 10})
        self.assertFalse({"x-api-key", "authorization"} & {name.lower() for name in headers})
        item, = result.items
        self.assertEqual(item.text, "camping tents compared")
        self.assertEqual(item.extra["public_source"], "keenable")
        self.assertEqual(item.extra["query_match"], "literal")

    def test_is_off_by_default_and_anysearch_keeps_priority(self):
        for allow in ((), ("anysearch",), ("anysearch", "keenable")):
            with self.subTest(allow=allow):
                wire = Mock(return_value=answer(503))
                self.search(wire, allow=allow)
                self.assertEqual(self.index_calls(wire), [])

    def test_linkedin_is_refused_before_the_query_is_shared(self):
        wire = Mock(return_value=answer(503))
        self.search(wire, "linkedin:OpenAI", search_type="posts")
        self.assertEqual(self.index_calls(wire), [])

    def test_rate_limit_pauses_the_index(self):
        wire = Mock(return_value=answer(429, headers={"retry-after": "60"}))
        provider = SocialFreeProvider(wire)
        provider.discovery_pool = pool = MirrorHealthPool()
        for _ in range(2):
            provider.search(["xiaohongshu:camping"], read_limit=0, allow_sources=("keenable",))
        self.assertEqual(len(self.index_calls(wire)), 1)
        self.assertGreater(pool.remaining("keenable_anonymous"), 0)
        self.assertEqual(pool.remaining("anysearch_anonymous"), 0)

    def test_no_index_conflicts_with_permission(self):
        self.assertEqual(cli.main(["--tier", "free", "search", "--query", "x:OpenAI", "--no-index",
                                   "--allow-source", "keenable"]), 2)


if __name__ == "__main__":
    unittest.main()
