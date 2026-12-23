"""The save command: routes, files, partial results, companions. No test touches the network or a real program."""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from yichen_research import cli
from yichen_research.archive import command, companions, files, media, video, x_post
from yichen_research.archive.files import SaveError
from yichen_research.providers.social_free.adapter import SocialFreeProvider
from yichen_research.providers.social_free.http_utils import HttpResponse, PublicTransportError

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
POST = "https://x.com/someone/status/1234567890"
ARTICLE = "https://mp.weixin.qq.com/s/AbCdEfGhIjKlMnOpQrSt"
PAGE = ('<html><head><meta property="og:title" content="一篇 | 文章"></head><body><a id="js_name">某公众号</a>'
        '<div id="js_content"><p>正文内容足够长，用来通过最短正文门槛的检查，避免被当作摘要处理。</p>'
        '<p><img data-src="https://mmbiz.qpic.cn/a/640?wx_fmt=png"></p></div></body></html>')


def status(**changes):
    row = {"id": "1234567890", "text": "第一行\n第二行", "author": {"screen_name": "someone", "name": "某人"},
           "created_timestamp": 1782365516, "likes": 3, "views": None,
           "media": {"photos": [{"url": "https://pbs.twimg.com/media/a.jpg"}], "videos": []}}
    row.update(changes)
    return row


def wire(answers):
    """Answer by address fragment. Anything not listed fails the test."""
    def transport(method, url, headers, body, timeout, follow=True):
        transport.seen.append(url)
        for part, value in answers.items():
            if part in url:
                if isinstance(value, list):
                    value = value.pop(0) if len(value) > 1 else value[0]
                if isinstance(value, Exception):
                    raise value
                code, text = value if isinstance(value, tuple) else (200, value)
                kind = "application/json" if text[:1] == "{" else "text/html; charset=utf-8"
                return HttpResponse(status=code, url=url, headers={"content-type": kind}, body=text.encode())
        raise AssertionError("unexpected request " + url)
    transport.seen = []
    return transport


def fx(row):
    return json.dumps({"code": 200, "status": row})


class SaveCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for target in (patch.object(media.time, "sleep"), patch.object(command.time, "sleep"),
                       patch.object(media, "fetch_image", return_value=(".png", PNG))):
            target.start()
            self.addCleanup(target.stop)

    def save(self, *argv, answers=None, code=0, out="run"):
        self.wire = wire(answers or {})
        reader = SocialFreeProvider(self.wire)
        text = io.StringIO()
        with patch.object(cli, "default_registry") as registry, redirect_stdout(text):
            registry.return_value.get.return_value = reader
            result = cli.main(["save", *argv, *(["--output-dir", str(self.root / out)] if out else [])])
        self.assertEqual(result, code, text.getvalue())
        return json.loads(text.getvalue())

    def item(self, payload, number=0):
        row = payload["items"][number]
        folder = Path(payload["output_dir"]) / row["path"]
        return row, (folder / "content.md").read_text(encoding="utf-8"), json.loads((folder / "metadata.json").read_text(encoding="utf-8"))


class LinkTests(SaveCase):
    def test_article_and_post_share_one_layout(self):
        payload = self.save(ARTICLE, POST, answers={"mp.weixin.qq.com": PAGE, "fxtwitter": fx(status())})
        self.assertEqual((payload["status"], payload["counts"]["saved"]), ("completed", 2))
        for number, (platform, words) in enumerate((("wechat", "正文内容足够长"), ("x", "第一行\n第二行"))):
            row, text, facts = self.item(payload, number)
            self.assertEqual((row["platform"], row["status"]), (platform, "saved"))
            self.assertIn(words, text)
            self.assertIn("](images/001.png)", text)
            self.assertEqual({entry["path"].split("/", 1)[1] for entry in row["files"]},
                             {"content.md", "metadata.json", "images/001.png"})
            self.assertTrue(all(re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) for entry in row["files"]))
            self.assertEqual(facts["incomplete"], [])
        self.assertEqual(facts["metrics"], {"likes": 3})  # an unknown count stays absent, never zero
        manifest = json.loads((Path(payload["output_dir"]) / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn(str(self.root), json.dumps(manifest, ensure_ascii=False))
        self.assertIn("| 1 | 已保存 | wechat | [一篇 文章](001-wechat-", (Path(payload["output_dir"]) / "index.md").read_text(encoding="utf-8"))

    def test_preview_is_offline_and_names_every_recipient(self):
        with patch.object(cli, "default_registry", side_effect=AssertionError("provider created")), redirect_stdout(io.StringIO()) as text:
            self.assertEqual(cli.main(["save", POST, ARTICLE, "https://x.com/someone", "https://example.com/a",
                                       "https://www.xiaoyuzhoufm.com/episode/680aeb4adf742084c44ced53", "--media", "all", "--preview"]), 0)
        rows = json.loads(text.getvalue())["items"]
        self.assertEqual([row.get("reason") for row in rows], [None, None, "wrong_link_type", "ordinary_page", "companion_needed"])
        self.assertIn("api.fxtwitter.com", rows[0]["recipients"])
        self.assertEqual(rows[1]["recipients"], ["mp.weixin.qq.com", "mmbiz.qpic.cn", "res.wx.qq.com"])
        self.assertEqual([row["recipients"] for row in rows[2:]], [[], [], []])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_unsupported_failed_and_repeated_links_stay_visible(self):
        payload = self.save(POST, POST + "?s=20", "https://x.com/i/status/99", "https://example.com/a",
                            answers={"/99": (404, "{}"), "fxtwitter": fx(status())})
        self.assertEqual([row["status"] for row in payload["items"]], ["saved", "skipped", "failed", "unsupported"])
        self.assertEqual(payload["items"][2]["reason"], "not_found")
        self.assertEqual(payload["status"], "partial")
        index = (Path(payload["output_dir"]) / "index.md").read_text(encoding="utf-8")
        self.assertEqual(index.count("\n| "), 6)  # header, rule and one row per input

    def test_nothing_saved_is_a_failure_exit(self):
        payload = self.save(POST, answers={"fxtwitter": (404, "{}")}, code=2)
        self.assertEqual((payload["status"], payload["counts"]["failed"]), ("failed", 1))

    def test_a_dropped_connection_is_repeated_once_and_a_refusal_is_not(self):
        payload = self.save(POST, answers={"fxtwitter": [PublicTransportError("Network error contacting https://api.fxtwitter.com"), fx(status())]})
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(len(self.wire.seen), 2)
        payload = self.save(POST, answers={"fxtwitter": PublicTransportError("slow", is_timeout=True)}, code=2, out="again")
        self.assertEqual((payload["items"][0]["reason"], len(self.wire.seen)), ("timeout", 2))
        payload = self.save(POST, answers={"fxtwitter": (429, "{}")}, code=2, out="third")
        self.assertEqual((payload["items"][0]["reason"], len(self.wire.seen)), ("rate_limited", 1))

    def test_an_existing_directory_is_never_reused(self):
        (self.root / "run").mkdir()
        (self.root / "run/mine.txt").write_text("keep", encoding="utf-8")
        payload = self.save(POST, answers={"fxtwitter": fx(status())})
        self.assertEqual(Path(payload["output_dir"]).name, "run-run-2")
        self.assertEqual([p.name for p in (self.root / "run").iterdir()], ["mine.txt"])

    def test_repeated_blocking_stops_further_article_requests(self):
        blocked = "<html><head><title>环境异常</title></head><body>当前环境异常，完成验证后即可继续访问</body></html>"
        links = [ARTICLE[:-1] + letter for letter in "abcde"]
        payload = self.save(*links, answers={"mp.weixin.qq.com": blocked}, code=2)
        self.assertEqual([row["reason"] for row in payload["items"]], ["blocked_or_verification"] * 3 + ["stopped_after_blocking"] * 2)
        self.assertEqual(len(self.wire.seen), 3)

    def test_limits_modes_and_conflicts_are_checked_before_any_side_effect(self):
        for argv in ((), (POST, "--limit", "0"), (POST, ARTICLE, "--limit", "1"), (POST, "--from-results", "x.json"),
                     (POST, "--tier", "sba"), (POST, "--allow-source", "nitter"), (POST, "--transcribe", "whisper", "--platform-only"),
                     (POST, "--format", "markdown")):
            with self.subTest(argv=argv):
                self.assertFalse(self.save(*argv, code=2).get("ok", False))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_strict_modes_refuse_the_x_helper_and_local_programs(self):
        with patch.object(video, "run_tool", side_effect=AssertionError("program started")):
            payload = self.save(POST, "--platform-only", code=2)
            self.assertEqual((payload["items"][0]["reason"], self.wire.seen), ("source_restricted", []))


class MediaTests(SaveCase):
    def test_a_failed_image_keeps_the_text_and_a_clean_link(self):
        broken = status(media={"photos": [{"url": "https://pbs.twimg.com/media/a.jpg?token=SECRET&name=large"},
                                          {"url": "https://evil.example/b.jpg"}]})
        with patch.object(media, "fetch_image", side_effect=SaveError("http_error", "HTTP 403")):
            payload = self.save(POST, answers={"fxtwitter": fx(broken)})
        row, text, facts = self.item(payload)
        self.assertEqual((payload["status"], row["incomplete"]), ("partial", ["images_incomplete"]))
        self.assertIn("第一行", text)
        self.assertIn("](https://pbs.twimg.com/media/a.jpg?name=large)", text)
        self.assertEqual([record["reason"] for record in facts["images"]], ["http_error"])
        self.assertNotIn("SECRET", text + json.dumps(facts))

    def test_videos_are_optional_and_their_failure_keeps_the_text(self):
        clip = status(media={"videos": [{"url": "https://video.twimg.com/low.mp4", "formats": [
            {"container": "m3u8", "url": "https://video.twimg.com/a.m3u8", "bitrate": 9999999},
            {"container": "mp4", "url": "https://video.twimg.com/high.mp4", "bitrate": 2176000},
            {"container": "mp4", "url": "https://video.twimg.com/mid.mp4", "bitrate": 632000}]}]})
        with patch.object(media, "save_video", side_effect=AssertionError("video requested")):
            payload = self.save(POST, answers={"fxtwitter": fx(clip)})
        self.assertEqual(payload["follow_up"]["missing_transcripts"]["inputs"], [1])
        with patch.object(media, "save_video", side_effect=lambda url, platform, path: (path.write_bytes(b"mp4"), path)[1]) as saved:
            payload = self.save(POST, "--media", "all", answers={"fxtwitter": fx(clip)}, out="all")
        self.assertEqual(saved.call_args[0][0], "https://video.twimg.com/high.mp4")
        self.assertIn("[video.mp4](./video.mp4)", self.item(payload)[1])
        with patch.object(media, "save_video", side_effect=SaveError("video_too_large", "big")):
            payload = self.save(POST, "--media", "all", answers={"fxtwitter": fx(clip)}, out="big")
        self.assertEqual(payload["items"][0]["incomplete"], ["video:video_too_large"])

    def test_only_the_platforms_own_media_hosts_are_approved(self):
        good = media.approved("//sns-webpic-qc.xhscdn.com/a/b!nd_dft?sign=1", "xiaohongshu")
        self.assertEqual(good, "https://sns-webpic-qc.xhscdn.com/a/b!nd_dft?sign=1")
        for url in ("https://evilxhscdn.com/a", "https://xhscdn.com.evil.example/a", "https://u:p@sns.xhscdn.com/a", "file:///etc/passwd",
                    "https://sns.xhscdn.com:8443/a", "https://127.0.0.1/a", "https://pbs.twimg.com/a", None, "", "https://sns.xhscdn.com/a b"):
            with self.subTest(url=url):
                self.assertIsNone(media.approved(url, "xiaohongshu"))

    def test_redirects_to_other_hosts_and_private_addresses_are_refused(self):
        handler = media._MediaRedirects("x")
        request = type("Request", (), {"full_url": "https://pbs.twimg.com/a.jpg"})()
        with self.assertRaises(SaveError) as caught:
            handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, "https://evil.example/a.jpg")
        self.assertEqual(caught.exception.code, "redirect_rejected")
        with patch.object(media, "_check_resolved_host", side_effect=ValueError("private")), self.assertRaises(SaveError) as caught:
            media._guard("https://pbs.twimg.com/a.jpg")
        self.assertEqual(caught.exception.code, "non_public_host")


class FakeAnswer:
    def __init__(self, body, **headers):
        self.stream, self.headers = io.BytesIO(body), {name.replace("_", "-"): value for name, value in headers.items()}

    def read(self, size=-1):
        return self.stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class DownloadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def image(self, answer):
        with patch.object(media, "open_media", return_value=answer):
            return media.fetch_image("https://pbs.twimg.com/a", "x")

    def test_image_type_size_and_length_are_verified(self):
        self.assertEqual(self.image(FakeAnswer(PNG, Content_Type="image/png", Content_Length=str(len(PNG))))[0], ".png")
        self.assertEqual(self.image(FakeAnswer(PNG, Content_Type="application/octet-stream"))[0], ".png")
        for answer, code in ((FakeAnswer(PNG, Content_Type="image/png", Content_Length="999"), "incomplete_download"),
                             (FakeAnswer(b"", Content_Type="image/png"), "incomplete_download"),
                             (FakeAnswer(b"<svg/>", Content_Type="image/svg+xml"), "unexpected_type"),
                             (FakeAnswer(b"<html>", Content_Type="text/html"), "unexpected_type"),
                             (FakeAnswer(PNG, Content_Type="image/png", Content_Length=str(media.MAX_IMAGE_BYTES + 1)), "image_too_large")):
            with self.subTest(code=code), self.assertRaises(SaveError) as caught:
                self.image(answer)
            self.assertEqual(caught.exception.code, code)

    def test_a_short_video_stays_a_part_file(self):
        path = self.root / "video.mp4"
        with patch.object(media, "open_media", return_value=FakeAnswer(b"12345", Content_Type="video/mp4", Content_Length="9")):
            with self.assertRaises(SaveError) as caught:
                media.save_video("https://video.twimg.com/a.mp4", "x", path)
        self.assertEqual((caught.exception.code, path.exists(), (self.root / "video.mp4.part").exists()), ("incomplete_download", False, True))

    def test_nothing_is_ever_overwritten(self):
        path = self.root / "a.txt"
        files.write_text(path, "one")
        with self.assertRaises(FileExistsError):
            files.write_text(path, "two")
        with self.assertRaises(FileExistsError):
            files.write_bytes(path, b"two")
        self.assertEqual(path.read_text(encoding="utf-8"), "one")

    def test_names_cannot_leave_the_folder_or_inject_front_matter(self):
        for text in ("../../etc/passwd", "..", "\x00\u202e-evil:na/me*?", "标题" * 200, "", None):
            name = files.safe_name(text, "post")
            self.assertTrue(name and not name.startswith((".", "-")) and not re.search(r'[\x00-\x1f\u202e/\\:*?"<>|#\[\]]', name))
            self.assertLessEqual(len(name.encode("utf-8")), 150)
        page = files.document([("title", 'x"\n---\nsource: "evil')], "x\n---\nevil", "正文")
        self.assertEqual(page.count("\n---\n"), 1)


class YtdlpTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for target in (patch.object(video, "ytdlp_command", return_value=["/tool/yt-dlp"]), patch.object(video, "_check_resolved_host"),
                       patch.object(video, "resolve_binary", return_value="")):
            target.start()
            self.addCleanup(target.stop)
        self.info = {"id": "BV1", "webpage_url": "https://www.bilibili.com/video/BV1", "title": "t",
                     "requested_formats": [{"format_id": "v", "url": "https://a.bilivideo.com/v.m4s"}, {"format_id": "a", "url": "https://a.bilivideo.com/a.m4s"}],
                     "formats": [{"format_id": "v", "url": "https://a.bilivideo.com/v.m4s"}, {"format_id": "a", "url": "https://a.bilivideo.com/a.m4s"},
                                 {"format_id": "other", "url": "https://evil.example/x"}]}

    def run_with(self, produce=("video.mp4",), info=None):
        calls = []

        def tool(argv, timeout, text=None, watch=None, env=None):
            calls.append((argv, text))
            if "--dump-single-json" in argv:
                return 0, json.dumps(info or self.info), ""
            for name in produce:
                (self.root / name).write_bytes(b"data")
            return 0, "".join(f"{self.root / name}\n" for name in produce), ""
        with patch.object(video, "run_tool", side_effect=tool):
            return video.save_page_media("https://www.bilibili.com/video/BV1", "bilibili", self.root), calls

    def test_the_download_replays_exactly_the_checked_description(self):
        path, calls = self.run_with()
        self.assertEqual(path, self.root / "video.mp4")
        replay = json.loads(calls[1][1])
        self.assertEqual([row["format_id"] for row in replay["formats"]], ["v", "a"])
        self.assertNotIn("webpage_url", replay)
        for argv, _ in calls:
            self.assertTrue({"--ignore-config", "--no-cookies", "--no-cookies-from-browser", "--no-plugin-dirs", "--no-playlist"} <= set(argv))
            self.assertNotIn("--cookies-from-browser", argv)

    def test_foreign_hosts_playlists_and_oversized_media_are_refused_before_downloading(self):
        foreign = json.loads(json.dumps(self.info))
        foreign["formats"][0]["url"] = "https://evil.example/v.m4s"
        plain = json.loads(json.dumps(self.info).replace("https://a.bilivideo.com/v", "http://a.bilivideo.com/v"))
        big = json.loads(json.dumps(self.info))
        for row in big["requested_formats"]:
            row["filesize"] = media.MAX_VIDEO_BYTES
        for info, code in ((foreign, "host_not_allowed"), (plain, "host_not_allowed"), ({**self.info, "_type": "playlist"}, "video_unavailable"),
                           (big, "video_too_large")):
            with self.subTest(code=code), self.assertRaises(SaveError) as caught:
                self.run_with(info=info)
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_a_sign_in_request_is_reported_and_never_worked_around(self):
        with patch.object(video, "run_tool", return_value=(1, "", "ERROR: Sign in to confirm you're not a bot")) as tool:
            with self.assertRaises(SaveError) as caught:
                video.save_page_media("https://www.youtube.com/watch?v=jNQXAC9IVRw", "youtube", self.root)
        self.assertEqual((caught.exception.code, tool.call_count), ("login_required", 1))

    def test_results_outside_the_folder_are_refused(self):
        outside = self.root.parent / "elsewhere.mp4"
        with patch.object(video, "run_tool", side_effect=[(0, json.dumps(self.info), ""), (0, str(outside), "")]), self.assertRaises(SaveError):
            video.save_page_media("https://www.bilibili.com/video/BV1", "bilibili", self.root)


class XPostTests(unittest.TestCase):
    def article(self, blocks, entities=(), media_entities=()):
        return {"title": "长文", "content": {"blocks": blocks, "entityMap": [{"key": k, "value": v} for k, v in entities]}, "media_entities": list(media_entities)}

    def test_long_form_text_keeps_structure_links_styles_and_embeds(self):
        text, problems = x_post.article_markdown(self.article(
            [{"type": "header-two", "text": "小标题"},
             {"type": "unstyled", "text": "🚀看这里 重点 ", "entityRanges": [{"key": "0", "offset": 2, "length": 3}],
              "inlineStyleRanges": [{"style": "Bold", "offset": 6, "length": 3}]},
             {"type": "ordered-list-item", "text": "一"}, {"type": "ordered-list-item", "text": "二"}, {"type": "blockquote", "text": "引\n用"},
             {"type": "atomic", "text": " ", "entityRanges": [{"key": "1", "offset": 0, "length": 1}]},
             {"type": "atomic", "text": " ", "entityRanges": [{"key": "2", "offset": 0, "length": 1}]}],
            [("0", {"type": "LINK", "data": {"url": "https://example.com/a(b)"}}), ("1", {"type": "TWEET", "data": {"tweetId": "42"}}),
             ("2", {"type": "MEDIA", "data": {"mediaItems": [{"mediaId": "99887766"}]}})],
            [{"media_id": "3_99887766", "media_info": {"original_img_url": "https://pbs.twimg.com/media/z.jpg"}}]))
        self.assertEqual(problems, [])
        self.assertEqual(text.split("\n\n"), ["## 小标题", "🚀[看这里](https://example.com/a(b%29) **重点** ", "1. 一", "2. 二", "> 引\n> 用",
                                              "[嵌入的帖子](https://x.com/i/status/42)", "![](https://pbs.twimg.com/media/z.jpg)"])

    def test_an_incomplete_article_says_so(self):
        self.assertEqual(x_post.article_markdown({"content": None})[1], ["body_missing"])
        text, problems = x_post.article_markdown(self.article(
            [{"type": "unstyled", "text": "可读"}, {"type": "atomic", "text": " ", "entityRanges": [{"key": "9", "offset": 0, "length": 1}]},
             {"type": "poll", "text": "x"}, "junk"]))
        self.assertIn("可读", text)
        self.assertEqual(problems, ["block:poll", "block_invalid", "embed:None"])

    def test_the_returned_post_must_be_the_requested_one(self):
        with self.assertRaises(SaveError) as caught:
            x_post.read(POST, wire({"/status/": fx(status(id="42"))}))
        self.assertEqual(caught.exception.code, "target_mismatch")

    def test_article_links_resolve_only_to_the_exact_article(self):
        link = "https://x.com/i/article/555"
        hit = status(article={"id": "555", "title": "长文", "content": {"blocks": [{"text": "正文"}]}})
        found = json.dumps({"code": 200, "results": [status(id="7", article={"id": "554"}), hit]})
        self.assertEqual(x_post.read(link, wire({"/search": found, "/status/": fx(hit)}))["id"], "1234567890")
        for answer in ((404, "{}"), json.dumps({"code": 200, "results": []})):
            with self.assertRaises(SaveError) as caught:
                x_post.read(link, wire({"/search": answer}))
            self.assertEqual(caught.exception.code, "article_post_needed")

    def test_only_exact_post_links_are_accepted(self):
        for url in ("https://x.com/someone", "https://x.com/search?q=1", "https://x.com.evil.example/a/status/1", "https://x.com/a/status/abc",
                    "https://x.com/i/lists/1", "ftp://x.com/a/status/1", ""):
            with self.subTest(url=url), self.assertRaises(SaveError):
                x_post.parse(url)


class ResultTests(SaveCase):
    def results(self, items, **extra):
        path = self.root / "results.json"
        path.write_text(json.dumps({"items": items, **extra}, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_fetched_results_are_written_without_any_request(self):
        rows = [{"platform": "xiaohongshu", "item_type": "post", "title": "笔记", "text": "内容", "canonical_url": "https://www.xiaohongshu.com/explore/1",
                 "transcript": "口播", "extra": {"image_urls": ["https://sns.xhscdn.com/a?sign=SECRET"]}},
                {"platform": "tiktok", "item_type": "comment", "text": "多少钱\n?", "author_name": "A", "metrics": {"likes": 5}},
                {"platform": "tiktok", "item_type": "comment", "text": "想买"}]
        payload = self.save("--from-results", self.results(rows))
        self.assertEqual((self.wire.seen, payload["counts"]["saved"]), ([], 2))
        note = self.item(payload, 0)[1]
        self.assertIn("## 文字稿\n\n口播", note)
        self.assertNotIn("SECRET", note)
        self.assertIn("- **A**（5 赞）：多少钱 ?\n- **匿名**：想买", self.item(payload, 1)[1])

    def test_restricted_results_are_refused_for_commercial_work(self):
        path = self.results([{"platform": "x", "text": "t", "extra": {"usage_restricted": True}}])
        self.assertFalse(self.save("--from-results", path, "--commercial", code=2)["ok"])
        self.assertFalse((self.root / "run").exists())


class CompanionTests(SaveCase):
    def test_bookmark_exports_supply_links(self):
        path = self.root / "links.txt"
        path.write_text("\ufeff# 导出\n\n" + POST + "\n- 说明 " + ARTICLE + " 尾注\n" + POST + "\n", encoding="utf-8")
        self.assertEqual(companions.read_links(str(path)), [POST, ARTICLE])
        path.write_text("没有链接", encoding="utf-8")
        with self.assertRaises(ValueError):
            companions.read_links(str(path))

    def test_posts_reads_the_same_file(self):
        path = self.root / "links.txt"
        path.write_text(POST + "\n", encoding="utf-8")
        with patch.object(cli, "default_registry") as registry, redirect_stdout(io.StringIO()):
            registry.return_value.get.side_effect = ValueError("stop here")
            cli.main(["--tier", "free", "posts", "--input-file", str(path)])
        with redirect_stdout(io.StringIO()) as text:
            self.assertEqual(cli.main(["--tier", "free", "posts"]), 2)
        self.assertIn("--input-file", text.getvalue())

    def companion(self, script):
        home = self.root / "yichen-asr"
        (home / "scripts").mkdir(parents=True)
        (home / "scripts/transcribe.py").write_text(script, encoding="utf-8")
        os.chmod(home, 0o700)
        return patch.dict(os.environ, {"YICHEN_ASR_HOME": str(home), "STEP_API_KEY": "SECRET-KEY", "OTHER_SECRET": "no"})

    CLIP = status(media={"videos": [{"url": "https://video.twimg.com/a.mp4"}]})

    def transcribe(self, engine, out):
        with patch.object(media, "save_video", side_effect=lambda url, platform, path: (path.write_bytes(b"mp4"), path)[1]):
            return self.save(POST, "--media", "all", "--transcribe", engine, answers={"fxtwitter": fx(self.CLIP)}, out=out)

    def test_an_installed_engine_fills_a_missing_transcript(self):
        script = ("import json,os,sys\na=dict(zip(sys.argv[1::2],sys.argv[2::2]))\n"
                  "open(a['--output-dir']+'/whisper_transcript_full.txt','w',encoding='utf-8').write('转写 '+a['--asr-engine']+' '"
                  "+str(sorted(k for k in os.environ if 'SECRET' in os.environ[k] or 'SECRET' in k)))\n"
                  "print('进度'); print(json.dumps({'event':'DONE','asr_model':'m','paid':a['--asr-engine']!='whisper'}))\n")
        with self.companion(script), patch.object(companions, "trusted_tool_path", side_effect=lambda path: path.is_file()):
            payload = self.transcribe("whisper", "one")
            text, facts = self.item(payload)[1:]
            self.assertIn("## 文字稿\n\n转写 whisper []", text)  # the free engine receives no key at all
            self.assertEqual(facts["transcript"], {"source": "yichen-asr", "engine": "whisper", "paid": False, "model": "m"})
            self.assertNotIn("follow_up", payload)
            self.assertIn("转写 stepfun ['STEP_API_KEY']", self.item(self.transcribe("stepfun", "two"))[1])

    def test_a_missing_engine_keeps_the_video_and_says_how_to_continue(self):
        script = "import json,sys\nsys.stderr.write(json.dumps({'event':'REJECTED','category':'missing_dependency','install_commands':['uv tool install mlx-whisper']}))\nsys.exit(2)\n"
        with self.companion(script), patch.object(companions, "trusted_tool_path", side_effect=lambda path: path.is_file()):
            row = self.transcribe("whisper", "one")["items"][0]
        self.assertEqual((row["status"], row["incomplete"], row["install"]), ("partial", ["transcript:missing_dependency"], ["uv tool install mlx-whisper"]))
        with patch.dict(os.environ, {"YICHEN_ASR_HOME": str(self.root / "absent")}):
            row = self.transcribe("whisper", "two")["items"][0]
        self.assertEqual((row["incomplete"], row["install"]), (["transcript:companion_missing"], companions.ASR_INSTALL))


@unittest.skipIf(sys.platform == "win32", "process groups")
class ToolTests(unittest.TestCase):
    def test_a_stuck_program_is_stopped(self):
        with self.assertRaises(SaveError) as caught:
            video.run_tool([sys.executable, "-I", "-c", "import time; time.sleep(30)"], 0.3)
        self.assertEqual(caught.exception.code, "timeout")


if __name__ == "__main__":
    unittest.main()
