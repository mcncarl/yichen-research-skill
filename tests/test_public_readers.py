"""Regression tests for public reading and optional bookmark-list input."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from yichen_research import cli
from yichen_research.core.link_input import read_links
from yichen_research.evidence import _numbers
from yichen_research.providers.social_free.adapter import SocialFreeProvider
from yichen_research.providers.social_free.catalog import link_kind
from yichen_research.providers.social_free.http_utils import HttpResponse, run_ytdlp_json
from yichen_research.providers.social_free.platforms_cn import _xhs_subtitle, zhihu_collection_or_post
from yichen_research.providers.social_free.platforms_global import tiktok_post

POST = "https://x.com/someone/status/1234567890"
ARTICLE = "https://mp.weixin.qq.com/s/AbCdEfGhIjKlMnOpQrSt"
TIKTOK = "https://www.tiktok.com/@someone/video/7300000000000000001"


class LinkFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_bookmark_exports_supply_links(self):
        path = self.root / "links.txt"
        path.write_text("\ufeff# 导出\n\n" + POST + "\n- 说明 " + ARTICLE + " 尾注\n" + POST + "\n", encoding="utf-8")
        self.assertEqual(read_links(str(path)), [POST, ARTICLE])
        path.write_text("没有链接", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_links(str(path))

    def test_posts_reads_three_platforms_without_archiving(self):
        weibo = "https://weibo.com/1234567890/5000000000000000"
        path = self.root / "links.txt"
        path.write_text("\n".join((POST, ARTICLE, weibo)), encoding="utf-8")

        def wire(method, url, *args, **kwargs):
            if url == ARTICLE:
                body = '<div id="js_content"><p>Public article</p></div><script></script>'
            elif url.startswith("https://api.fxtwitter.com/"):
                body = json.dumps({"code": 200, "tweet": {"id": "1234567890", "url": POST, "text": "X post",
                                                          "author": {"screen_name": "someone", "name": "Writer"}}})
            elif url.startswith("https://weibo.com/ajax/statuses/show"):
                body = json.dumps({"idstr": "5000000000000000", "text_raw": "Weibo post",
                                   "user": {"idstr": "1234567890", "screen_name": "Writer"}})
            else:
                self.fail("Unexpected request " + url)
            return HttpResponse(200, url, {}, body.encode())

        with patch.object(cli, "default_registry") as registry, redirect_stdout(io.StringIO()) as output, \
                patch("yichen_research.providers.social_free.platforms_cn._weibo_visitor_cookie", return_value=""):
            registry.return_value.get.return_value = SocialFreeProvider(wire)
            code = cli.main(["--tier", "free", "posts", POST, "--input-file", str(path)])
        self.assertEqual(code, 0, output.getvalue())
        items = json.loads(output.getvalue())["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual({item["platform"]: item["text"] for item in items},
                         {"x": "X post", "wechat": "Public article", "weibo": "Weibo post"})
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_empty_posts_request_explains_the_required_input(self):
        with redirect_stdout(io.StringIO()) as text:
            self.assertEqual(cli.main(["--tier", "free", "posts"]), 2)
        self.assertIn("--input-file", text.getvalue())

    def test_share_texts_and_several_links_on_a_line(self):
        path = self.root / "links.txt"
        path.write_text("68 某人发布了笔记 http://xhslink.com/a/AbCdEf，复制本条信息\n看https://x.com/a/status/1。\nhttps://x.com/a/status/2 https://x.com/a/status/3.\n",
                        encoding="utf-8")
        self.assertEqual(read_links(str(path)), ["http://xhslink.com/a/AbCdEf"] + [f"https://x.com/a/status/{n}" for n in (1, 2, 3)])


class ReaderTests(unittest.TestCase):
    def test_an_unknown_caption_shape_never_costs_the_note(self):
        for shape in ({}, {"mediaV2": "?"}, {"mediaV2": "[]"}, {"mediaV2": '{"video": [1]}'}, {"consumer": "x"}, {"mediaV2": '{"video": {"subtitles": [1]}}'}):
            with self.subTest(shape=shape):
                self.assertIsNone(_xhs_subtitle(shape))

    def test_a_range_is_two_numbers_whatever_dash_joins_them(self):
        self.assertEqual(_numbers("约 3–5 天"), _numbers("3-5 天"))
        self.assertEqual(_numbers("下降 -5%"), {"-5%"})

    def test_readers_report_the_pictures(self):
        class Answer:
            def __init__(self, body):
                self.status, self.headers, self.body = 200, {}, body.encode()

            def text(self):
                return self.body.decode()

            def json(self):
                return json.loads(self.body)
        link = "https://pic1.zhimg.com/v2-" + "c" * 32 + "_r.jpg"
        page = {"initialState": {"entities": {"answers": {"99999": {"content": f'<p>答</p><img src="{link}">', "question": {"title": "问"}}}}}}
        items = zhihu_collection_or_post("https://www.zhihu.com/question/11111/answer/99999",
                                         transport=lambda *a: Answer(f'<script id="js-initialData">{json.dumps(page)}</script>'))[0]
        self.assertEqual(items[0].extra["image_urls"], [link])
        data = {"data": {"id": "7300000000000000002", "title": "t", "images": [link, None]}}
        items = tiktok_post(TIKTOK.replace("7300000000000000001", "7300000000000000002"),
                            transport=lambda method, url, *a: Answer(json.dumps(data) if "tikwm" in url else "<html>"))[0]
        self.assertEqual(items[0].extra["image_urls"], [link])

    def test_public_reads_also_switch_plugins_off(self):
        calls = []

        def runner(argv, timeout):
            calls.append(argv)
            return (2, "", "yt-dlp: error: no such option: --no-plugin-dirs") if "--no-plugin-dirs" in argv else (0, '{"id": "x"}', "")
        self.assertEqual(run_ytdlp_json("jNQXAC9IVRw", cmd_runner=runner), {"id": "x"})
        self.assertEqual(["--no-plugin-dirs" in argv for argv in calls], [True, False])

    def test_an_overlay_is_not_just_an_account(self):
        url = "https://weibo.com/u/1234567890"
        self.assertEqual(link_kind("weibo", url), "profile")
        self.assertEqual(link_kind("weibo", url + "?layerid=5000000000000000"), "")


class SpokenTrackTests(unittest.TestCase):
    def test_the_original_language_track_wins(self):
        packed = {"video": {"subtitles": {"en": [{"language": "en", "url": "https://a/en"}], "source": [{"language": "zh-CN", "url": "https://a/zh"}]}}}
        for note in ({"mediaV2": json.dumps(packed)}, {"consumer": {"mediaV2": packed}}):
            self.assertEqual(_xhs_subtitle(note), "https://a/zh")
        for note in ({}, {"mediaV2": "not json"}, {"mediaV2": {"video": {"subtitles": []}}}, {"mediaV2": "[1]"}):
            self.assertIsNone(_xhs_subtitle(note))


if __name__ == "__main__":
    unittest.main()
