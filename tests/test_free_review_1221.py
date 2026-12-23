"""Free-tier fixes from the 2026-12-21 external review. Offline fixtures only."""
from contextlib import redirect_stdout
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from yichen_research.cli import main
from yichen_research.core.doctor import render_doctor_markdown, run_doctor
from yichen_research.core.interface import NormalizedItem, ResearchEnvelope
from yichen_research.core.registry import default_registry
from yichen_research.providers.social_free import hot, http_utils, platforms_cn, source_policy
from yichen_research.providers.social_free.adapter import SocialFreeProvider
from yichen_research.providers.social_free.catalog import link_kind
from yichen_research.providers.social_free.discovery import PublicSourceError
from yichen_research.providers.social_free.http_utils import HttpResponse


def _scope():
    provider = Mock(commercial=False, platform_only=False, allow_sources=(), free_source="",
                    no_index=False, no_primary_index=False)
    return source_policy.ReadScope(provider, {})


def _chart(n):
    return ([NormalizedItem("social", "social_free", "zhihu", "hot_topic", f"https://www.zhihu.com/question/{100 + i}",
                            title=f"t{i}", extra={"hot_rank": i + 1}) for i in range(n)], {}, {"backend": "fixture"})


class SourcePolicyMessages(unittest.TestCase):
    def test_disabled_index_names_the_flag_and_keeps_the_platform_answer(self):
        scope = _scope()
        scope.blocked.add("anysearch")
        scope.reasons["anysearch"] = "opt_in"
        errors = [{"code": "public_search_unavailable"}, {"code": "public_login_required", "message": "Login."}]
        scope.finish([], {}, errors, [])
        self.assertEqual(errors[0]["code"], "source_restricted")
        self.assertIn("--allow-source anysearch", errors[0]["message"])
        self.assertIn("public_search_unavailable", errors[0]["message"])
        self.assertEqual(errors[1]["code"], "public_login_required")  # the real cause survives
        self.assertIn("--allow-source anysearch", errors[1]["message"])

    def test_a_redirect_is_not_blamed_on_platform_only_mode(self):
        scope = _scope()
        scope.blocked.add("fx")
        scope.reasons["fx"] = "redirect"
        errors = [{"code": "hot_fetch_failed"}]
        scope.finish([], {}, errors, [])
        self.assertIn("redirected", errors[0]["message"])
        self.assertNotIn("--platform-only", errors[0]["message"])


class HotLimit(unittest.TestCase):
    def setUp(self):
        failing = Mock(side_effect=RuntimeError("no mirror"))
        self.transport = failing

    def test_a_large_page_that_fails_is_retried_once_at_twenty(self):
        calls = []

        def zhihu(*, limit, **_):
            calls.append(limit)
            if limit > 20:
                raise RuntimeError("upstream rejects large pages")
            return _chart(limit)

        with patch.object(hot, "_hot_zhihu", zhihu):
            env = hot.fetch_hot("zhihu", limit=50, transport=self.transport, retry_smaller=True)
            self.assertEqual((env.status, len(env.items)), ("completed", 20))
            self.assertIn("limit_capped", env.coverage["warnings"])
            self.assertEqual(calls, [50, 20])
            calls.clear()
            internal = hot.fetch_hot("zhihu", limit=50, transport=self.transport)
            self.assertEqual((internal.status, calls), ("failed", [50]))  # internal callers never double requests

    def test_no_retry_after_a_rate_limit_or_at_the_default_size(self):
        for limit, exc in ((50, PublicSourceError("public_read_limited", "slow down")), (30, RuntimeError("x"))):
            with self.subTest(limit=limit), patch.object(hot, "_hot_zhihu", Mock(side_effect=exc)) as fn:
                env = hot.fetch_hot("zhihu", limit=limit, transport=self.transport, retry_smaller=True)
                self.assertEqual(env.status, "failed")
                self.assertEqual(fn.call_count, 1)

    def test_a_short_chart_is_capped_not_failed(self):
        with patch.object(hot, "_hot_zhihu", Mock(return_value=_chart(6))):
            env = hot.fetch_hot("zhihu", limit=50, transport=self.transport, retry_smaller=True)
        self.assertEqual((env.status, len(env.items), env.coverage["requested"]), ("completed", 6, 50))
        self.assertIn("limit_capped", env.coverage["warnings"])


class LinkTypes(unittest.TestCase):
    def test_shapes(self):
        cases = {
            ("bilibili", "https://space.bilibili.com/946974"): "profile",
            ("bilibili", "https://www.bilibili.com/video/BV1GJ411x7h7"): "post",
            ("x", "https://x.com/elonmusk"): "profile",
            ("x", "https://x.com/explore"): "",
            ("x", "https://x.com/a/status/123"): "post",
            ("threads", "https://www.threads.com/@mosseri"): "profile",
            ("threads", "https://www.threads.com/@mosseri/post/Abc"): "post",
            ("tiktok", "https://www.tiktok.com/@scout2015"): "profile",
            ("youtube", "https://www.youtube.com/@3blue1brown"): "profile",
            ("youtube", "https://www.youtube.com/watch?v=FwOTs4UxQS4"): "post",
            ("instagram", "https://www.instagram.com/explore/"): "",
            ("bilibili", "BV1GJ411x7h7"): "",
            ("weibo", "https://weibo.com/u/1234567890"): "profile",
            # One post open on top of an account page.
            ("weibo", "https://weibo.com/u/1234567890?layerid=5000000000000000"): "",
            ("douyin", "https://www.douyin.com/user/MS4wLjABAAAA?from_tab=post&modal_id=7611845735025364265"): "",
            ("douyin", "https://www.douyin.com/user/MS4wLjABAAAA?modal_id="): "profile",
        }
        for (platform, url), kind in cases.items():
            with self.subTest(url=url):
                self.assertEqual(link_kind(platform, url), kind)

    def test_mixed_up_links_fail_before_any_request(self):
        transport = Mock(side_effect=AssertionError("no request expected"))
        p = SocialFreeProvider(transport=transport)
        for action, url, hint in (("post", "https://space.bilibili.com/946974", "profiles"),
                                  ("comments", "https://www.threads.com/@mosseri", "profiles"),
                                  ("profile", "https://www.bilibili.com/video/BV1GJ411x7h7", "posts")):
            with self.subTest(url=url):
                env = p.fetch(action, [url])
                self.assertEqual(env.errors[0]["code"], "wrong_link_type")
                self.assertIn(hint, env.errors[0]["message"])
        transport.assert_not_called()


class PlatformMessages(unittest.TestCase):
    def test_bilibili_412_on_comments_is_a_rate_limit_with_advice(self):
        calls = Mock(return_value=HttpResponse(412, "https://api.bilibili.com/", {}, b""))
        with self.assertRaises(PublicSourceError) as error:
            platforms_cn.bilibili_comments("https://www.bilibili.com/video/av99", transport=calls)
        self.assertEqual(error.exception.code, "public_read_limited")
        self.assertIn("412", str(error.exception))
        self.assertEqual(calls.call_count, 1)

    def test_linkedin_default_search_is_labelled_as_jobs(self):
        job = NormalizedItem("social", "social_free", "linkedin", "search_hit",
                             "https://www.linkedin.com/jobs/view/123456789/", title="AI Agent Engineer")
        with patch("yichen_research.providers.social_free.adapter.linkedin_search_jobs",
                   return_value=([job], {}, {"backend": "fixture"})):
            env = SocialFreeProvider(transport=Mock()).search(["linkedin:AI Agent"])
        public = env.to_public_dict()
        self.assertIn("linkedin_jobs_default", public["warnings"])
        self.assertEqual(public["items"][0]["extra"]["result_kind"], "job_posting")


class NetworkAndDoctor(unittest.TestCase):
    def test_connection_failures_are_reported_with_a_proxy_hint(self):
        def failed(self, action, targets, **kw):
            http_utils._note_network_failure("https://api.bilibili.com/x")
            return ResearchEnvelope("social_free", "social", "hot", "failed",
                                    errors=[{"platform": "bilibili", "code": "public_search_unavailable"}])
        out = io.StringIO()
        with patch.dict(os.environ, {"PATH": "/bin"}, clear=True), \
                patch.object(SocialFreeProvider, "fetch", failed), redirect_stdout(out):
            main(["--tier", "free", "hot", "--platform", "bilibili"])
        payload = json.loads(out.getvalue())
        self.assertIn("network_unreachable", payload["warnings"])
        self.assertEqual(payload["network"]["hosts"], ["api.bilibili.com"])
        self.assertIn("HTTPS_PROXY", payload["network"]["hint"])
        self.assertIsNone(http_utils.network_report())  # one report per command

    def test_doctor_explains_scope_and_never_prints_local_paths(self):
        reg = default_registry(api_key="")
        free = reg.get("social_free")
        free.fetch = Mock(side_effect=lambda action, ts, **kw: ResearchEnvelope("social_free", "social", action, "completed", items=[
            NormalizedItem("social", "social_free", ts[0].split(":")[0], {"profile": "profile", "hot": "hot_topic"}.get(action, "post"),
                           "https://example.org/", title="t")]))
        free.search = Mock(side_effect=lambda qs, **kw: ResearchEnvelope("social_free", "social", "search", "completed", items=[
            NormalizedItem("social", "social_free", qs[0].split(":")[0], "search_hit", "https://example.org/", title="t")]))
        with patch.object(http_utils, "ytdlp_command", return_value=["/Users/fixture/venv/bin/yt-dlp"]):
            report = run_doctor(reg, live=True, tier="free")
            text = render_doctor_markdown(report)
        self.assertNotIn("/Users/", json.dumps(report, ensure_ascii=False) + text)
        self.assertIn("抽测范围", text)
        self.assertIn("--probe search", text)
        self.assertIn("--allow-source anysearch", text)
        self.assertIn("代理", text)


if __name__ == "__main__":
    unittest.main()
