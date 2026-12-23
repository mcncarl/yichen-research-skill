"""What a saved copy must never do: leave its folder, keep a signature, hide a gap or outlive its run. All offline."""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_save_command import ARTICLE, POST, FakeAnswer, SaveCase, fx, status
from yichen_research import cli
from yichen_research.comment_evidence import public_post
from yichen_research.archive import command, companions, files, media, video, wechat
from yichen_research.archive.files import SaveError
from yichen_research.evidence import _numbers
from yichen_research.providers.social_free.http_utils import run_ytdlp_json
from yichen_research.providers.social_free.platforms_cn import _xhs_subtitle, zhihu_collection_or_post
from yichen_research.providers.social_free.platforms_global import tiktok_post
from yichen_research.providers.social_sba.adapter import SocialBatchProvider

BILI, TIKTOK = "https://www.bilibili.com/video/BV1xx411c7mD", "https://www.tiktok.com/@someone/video/7300000000000000001"
YOUTUBE = {"platform": "youtube", "item_type": "post", "item_id": "jNQXAC9IVRw", "text": "说明",
           "canonical_url": "https://www.youtube.com/watch?v=jNQXAC9IVRw"}
BLOCKED = "<html><head><title>环境异常</title></head><body>当前环境异常，完成验证后即可继续访问</body></html>"


def article(body, title="一篇文章"):
    return (f'<html><head><meta property="og:title" content="{title}"></head><body><a id="js_name">某公众号</a>'
            f'<div id="js_content"><p>正文内容足够长，用来通过最短正文门槛的检查，避免被当作摘要处理。</p>{body}</div></body></html>')


def tiktok_page(**changes):
    row = {"id": "7300000000000000001", "desc": "短片", "createTime": 1700000000, "stats": {},
           "author": {"uniqueId": "someone", "nickname": "S", "id": "1"},
           "video": {"playAddr": "https://v16-webapp-prime.tiktok.com/x.mp4?signature=S"}, **changes}
    scope = {"__DEFAULT_SCOPE__": {"webapp.video-detail": {"itemInfo": {"itemStruct": row}}}}
    return f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{json.dumps(scope)}</script>'


class BoundaryCase(SaveCase):
    def results(self, *rows, **extra):
        path = self.root / "results.json"
        path.write_text(json.dumps({"items": rows, **extra}, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def disk(self, payload):
        return "\n".join(p.read_text(encoding="utf-8") for p in sorted(Path(payload["output_dir"]).rglob("*"))
                         if p.suffix in {".md", ".json"})

    def clip(self, folder, name="audio.m4a"):
        (folder / name).write_bytes(b"x")
        return folder / name


class StrictModeTests(BoundaryCase):
    def test_platform_only_and_commercial_never_start_a_program(self):
        view = {"code": 0, "data": {"View": {"bvid": "BV1xx411c7mD", "aid": 170001, "cid": 1, "title": "测试", "desc": "简介", "pubdate": 1600000000,
                                             "stat": {"view": 1}, "owner": {"name": "UP", "mid": 1}, "subtitle": {"list": []}}, "Tags": []}}
        play = {"code": 0, "data": {"dash": {"video": [{"baseUrl": "https://a.bilivideo.com/v.m4s", "bandwidth": 1}],
                                             "audio": [{"baseUrl": "https://a.bilivideo.com/a.m4s", "bandwidth": 1}]}}}
        answers = {BILI: {"view/detail": json.dumps(view), "player/v2": '{"code": 0, "data": {}}', "playurl": json.dumps(play)},
                   TIKTOK: {"tiktok.com": tiktok_page()}}
        with patch.object(video, "run_tool", side_effect=AssertionError("program started")):
            for flag in ("--platform-only", "--commercial"):
                for link, answer in answers.items():
                    with self.subTest(flag=flag, link=link):
                        row = self.save(link, "--media", "all", flag, answers=answer)["items"][0]
                        self.assertEqual((row["status"], row["incomplete"]), ("partial", ["video:source_restricted"]))
            row = self.save("--from-results", self.results(YOUTUBE), "--media", "all", "--platform-only")["items"][0]
            self.assertEqual(row["incomplete"], ["video:source_restricted"])

    def test_the_preview_names_what_this_mode_really_does(self):
        def preview(*argv):
            with redirect_stdout(io.StringIO()) as text:
                self.assertEqual(cli.main(["save", "--preview", POST, YOUTUBE["canonical_url"], *argv]), 0)
            return json.loads(text.getvalue())["items"]
        post, clip = preview("--platform-only", "--media", "all")
        self.assertEqual((post["route"], post["reason"], post["recipients"]), (None, "source_restricted", []))
        self.assertEqual(clip["recipients"], ["youtube public pages", "ytimg.com"])
        for row in preview("--transcribe", "stepfun"):
            self.assertTrue(any("StepFun" in name for name in row["recipients"]), row)
        self.assertIn("yt-dlp (local program)", preview("--transcribe", "whisper")[1]["recipients"])
        self.assertFalse(any("StepFun" in name for row in preview("--transcribe", "whisper") for name in row["recipients"]))

    def test_a_podcast_search_respects_every_switch_against_indexes(self):
        for flag in ("--no-index", "--no-primary-index", "--platform-only", "--commercial"):
            with self.subTest(flag=flag), patch.object(cli, "default_registry", side_effect=AssertionError("requested")), \
                    redirect_stdout(io.StringIO()) as text:
                self.assertEqual(cli.main(["find", "xiaoyuzhou", "创业", "--allow-source", "anysearch", flag]), 2)
            self.assertIn("index", text.getvalue())


class FolderTests(BoundaryCase):
    def test_imported_names_cannot_choose_the_folder(self):
        rows = ({"platform": "x", "text": "a", "item_id": "../../escaped/one"}, {"platform": "x/../../../two", "title": "t", "text": "b"},
                {"platform": "..", "text": "c", "item_id": ".."})
        payload = self.save("--from-results", self.results(*rows), out="a/b/run")
        self.assertEqual([row["status"] for row in payload["items"]], ["saved"] * 3)
        run = Path(payload["output_dir"])
        self.assertEqual({path.parent for path in self.root.rglob("content.md")}, {run / row["path"] for row in payload["items"]})
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["a", "results.json"])

    def test_a_shell_variable_in_a_title_does_not_move_the_video(self):
        self.assertNotIn("$", files.safe_name("What is $HOME in bash", "post"))
        with patch.dict(os.environ, {"YR_TEST_DIR": "elsewhere"}), patch.object(video, "run_tool", side_effect=AssertionError("started")), \
                self.assertRaises(SaveError) as caught:
            video.save_page_media(BILI, "bilibili", self.root / "$YR_TEST_DIR")
        self.assertEqual(caught.exception.code, "output_unavailable")


class SignatureTests(BoundaryCase):
    SIGNED = {"instagram": "https://a.cdninstagram.com/1.jpg?stp=dst&oh=SIGN1&oe=66F0", "threads": "https://a.fbcdn.net/1.jpg?oh=SIGN1&oe=1",
              "weibo": "https://wx1.sinaimg.cn/a.jpg?KID=imgbed&Expires=1&ssig=SIGN1", "reddit": "https://preview.redd.it/a.jpg?width=640&s=SIGN1",
              "linkedin": "https://media.licdn.com/a?e=1&t=SIGN1", "youtube": "https://i.ytimg.com/a.jpg?sqp=a&rs=SIGN1",
              "tiktok": "https://p16.tiktokcdn.com/a.jpeg?x-expires=1&x-signature=SIGN1", "zhihu": "https://pic1.zhimg.com/a.jpg?auth_key=SIGN1",
              "x": "https://pbs.twimg.com/media/a?format=jpg&name=orig&key=SIGN1", "wechat": "https://mmbiz.qpic.cn/a/640?wx_fmt=png&tp=SIGN1"}

    def test_no_platform_leaves_its_signature_on_disk(self):
        rows = [{"platform": name, "text": "正文", "item_id": str(number), "extra": {"image_urls": [link]}}
                for number, (name, link) in enumerate(self.SIGNED.items())]
        for mode in ("images", "none"):
            payload = self.save("--from-results", self.results(*rows), "--media", mode, out=mode)
            self.assertNotIn("SIGN1", self.disk(payload) + json.dumps(payload))
        self.assertIn("](https://pbs.twimg.com/media/a?format=jpg&name=orig)", self.disk(payload))  # needed to open the picture
        self.assertEqual(media.recorded("https://a.example/x?accessToken=1&apikey=2&X-Amz-Credential=3&jwt=4&code=5&v=ok"), "https://a.example/x?v=ok")

    def test_a_cleaned_link_still_names_the_same_work(self):
        number = "7300000000000000001"
        for link in ("https://www.bilibili.com/video/BV1xx411c7mD?p=3&", "https://www.youtube.com/watch?v=jNQXAC9IVRw&",
                     "https://mp.weixin.qq.com/s?__biz=MzA3MDM3NjE5NQ==&mid=2650846993&idx=2&sn=0123456789abcdef0123456789abcdef&",
                     f"https://www.douyin.com/user/abc?modal_id={number}&", f"https://www.douyin.com/discover?vid={number}&",
                     "https://weixin.qq.com/sph/AbCdEf12Gh?", "https://channels.weixin.qq.com/finder-preview/pages/sph?id=AbCdEf12Gh&",
                     "https://channels.weixin.qq.com/web/pages/feed?eid=export%2FUzFfAgtgekIEAQAAAAAA1234&",
                     "https://channels.weixin.qq.com/web/pages/feed?objectId=14000000000000000001&",
                     "https://www.kuaishou.com/x?photoId=3xabcdefghij12&", "https://www.facebook.com/watch/?v=1234567890123&",
                     f"{TIKTOK}?", f"{POST}?", "https://www.reddit.com/r/a/comments/1abcde/title/?"):
            with self.subTest(link=link):
                cleaned = media.recorded(link + "xsec_token=T&share_id=T")
                self.assertNotIn("=T", cleaned)
                self.assertEqual(public_post(cleaned), public_post(link.rstrip("?&")))

    def test_share_tokens_stay_in_memory(self):
        link = "https://www.xiaohongshu.com/explore/65aa00000000000000000001?xsec_token=TOKEN1&xsec_source=pc"
        payload = self.save("--from-results", self.results({"platform": "xiaohongshu", "title": "笔记", "text": "a", "canonical_url": link},
                                                           {"platform": "xiaohongshu", "item_type": "comment", "text": "b", "canonical_url": link}))
        self.assertEqual(payload["counts"]["saved"], 2)
        self.assertNotIn("TOKEN1", self.disk(payload) + json.dumps(payload))
        self.assertEqual(payload["items"][0]["source"], link.partition("?")[0])

    def test_session_parameters_inside_an_article_are_dropped_and_album_links_still_work(self):
        body = ('<p><a href="https://mp.weixin.qq.com/s?__biz=MzA&amp;mid=1&amp;idx=1&amp;sn=abcdef12&amp;key=KEY1&amp;uin=U&amp;pass_ticket=KEY1">前文</a>'
                '<a href="https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzA&amp;action=getalbum&amp;album_id=42">合集</a>'
                '<a href="https://example.com/?key=kept">外链</a>'
                '<a href="https://mp.weixin.qq.com/s?__biz=MzB&amp;amp;mid=2&amp;amp;idx=3&amp;amp;sn=fedcba98&amp;amp;scene=21">旧文</a></p>')
        text = self.item(self.save(ARTICLE, answers={"mp.weixin": article(body)}))[1]
        self.assertNotIn("KEY1", text)
        for part in ("__biz=MzA&mid=1&idx=1&sn=abcdef12)", "action=getalbum&album_id=42)", "https://example.com/?key=kept)",
                     "__biz=MzB&mid=2&idx=3&sn=fedcba98)"):
            self.assertIn(part, text)


class CompletenessTests(BoundaryCase):
    def test_comments_are_not_a_duplicate_of_their_work(self):
        result = {"articles": [{"url": ARTICLE, "title": "文章", "content": {"text": "文章正文"}, "delivered": ["content", "comments"],
                                "comments": [{"id": 1, "text": "付费评论", "author": {"name": "读者"}}]}]}
        rows = [item.to_public_dict() for item in SocialBatchProvider._normalize_result("post", "wechat", ARTICLE, result)]
        payload = self.save("--from-results", self.results(*rows))
        self.assertEqual([row["status"] for row in payload["items"]], ["saved", "saved"])
        self.assertIn("付费评论", self.disk(payload))

    def test_comments_stay_with_the_work_they_discuss(self):
        def comment(platform, text, link, **extra):
            return {"platform": platform, "item_type": "comment", "text": text, "canonical_url": link, "extra": extra}
        payload = self.save("--from-results", self.results(
            comment("tiktok", "关于甲", TIKTOK), comment("bilibili", "关于乙", BILI), comment("tiktok", "还是甲", TIKTOK + "?lang=en"),
            comment("x", "回复一", "https://x.com/a/status/11", parent_id="1234567890"), comment("x", "回复二", "https://x.com/b/status/12", parent_id="1234567890")))
        found = [(row["title"], row["source"]) for row in payload["items"]]
        self.assertEqual(found, [("评论 2 条", TIKTOK), ("评论 1 条", BILI), ("评论 2 条", "https://x.com/i/status/1234567890")])

    def test_replies_with_links_of_their_own_make_one_readable_list(self):
        rows = [{"platform": "threads", "item_type": "comment", "text": f"回复{n}", "canonical_url": f"https://www.threads.com/@u{n}/post/Cabc{n}",
                 "extra": {"parent_id": "DEfgh1234"}} for n in range(4)]
        payload = self.save("--from-results", self.results(*rows))
        self.assertEqual([(row["title"], row["source"]) for row in payload["items"]], [("评论 4 条", "https://www.threads.com/t/DEfgh1234")])
        rows = [{"platform": "youtube", "item_type": "comment", "text": f"评论{n}", "canonical_url": f"https://www.youtube.com/watch?v=jNQXAC9IVR{n}&lc=TOKEN"}
                for n in range(3)]
        text = self.item(self.save("--from-results", self.results(*rows), out="own"))[1]
        self.assertIn("评论2 [原文](https://www.youtube.com/watch?v=jNQXAC9IVR2)", text)
        self.assertNotIn("TOKEN", text)

    def test_each_part_of_a_long_video_is_its_own_work(self):
        view = {"code": 0, "data": {"View": {"bvid": "BV1xx411c7mD", "aid": 1, "cid": 11, "title": "课程", "desc": "简介", "pubdate": 1600000000, "stat": {}, "owner": {},
                                             "subtitle": {"list": [{"lan": "zh", "subtitle_url": "https://a.hdslb.com/first"}]},
                                             "pages": [{"cid": 11, "page": 1, "part": "开篇"}, {"cid": 22, "page": 2, "part": "第二讲", "duration": 9}]}}}
        answers = {"b23.tv": "", "view/detail": json.dumps(view), "cid=22&fnval": '{"code": 0}', "cid=11&fnval": '{"code": 0}', "/first": '{"body": [{"content": "第一集的话"}]}',
                   "player/v2?aid=1&cid=22": json.dumps({"code": 0, "data": {"subtitle": {"subtitles": [{"lan": "zh", "subtitle_url": "https://a.hdslb.com/second"}]}}}),
                   "/second": '{"body": [{"content": "第二集的话"}]}'}
        payload = self.save(BILI, BILI + "?p=2", BILI + "?p=9", answers=answers)
        self.assertEqual([(row["status"], row["source"]) for row in payload["items"]],
                         [("partial", BILI + "/"), ("partial", BILI + "/?p=2"), ("failed", BILI + "?p=9")])
        self.assertEqual([row.get("incomplete") for row in payload["items"][:2]], [["part_1_of_2_only"], ["part_2_of_2_only"]])
        first, second = (self.item(payload, number) for number in (0, 1))
        self.assertIn("第一集的话", first[1])
        self.assertIn("第二集的话", second[1])
        self.assertNotIn("第一集的话", second[1])
        self.assertEqual((second[2]["title"], second[2]["duration"]), ("课程 P2 第二讲", 9))

    def test_use_restrictions_travel_with_the_copy(self):
        rows = ({"platform": "reddit", "source_tier": "free", "item_type": "comment", "text": "c", "extra": {"non_commercial_only": True}},
                {"platform": "x", "text": "p", "item_id": "1"})
        payload = self.save("--from-results", self.results(*rows))
        self.assertNotIn("non_commercial_only", self.item(payload, 0)[2])
        self.assertTrue(self.item(payload, 1)[2]["non_commercial_only"])
        payload = self.save("--from-results", self.results(rows[1], usage_restricted=True), out="whole")
        self.assertTrue(self.item(payload)[2]["usage_restricted"])

    def test_nothing_to_keep_is_a_failure_and_a_bare_title_says_so(self):
        payload = self.save("--from-results", self.results({"platform": "x", "item_id": "5"}, {"platform": "linkedin", "title": "只有标题"}))
        self.assertEqual([(row["status"], row.get("reason"), row.get("incomplete")) for row in payload["items"]],
                         [("failed", "empty_result", None), ("partial", None, ["text_missing"])])

    def test_pictures_of_zhihu_and_tiktok_photo_posts_are_kept(self):
        first, second = ("https://pic1.zhimg.com/v2-" + letter * 32 for letter in "ab")
        markup = (f'<p>第一段</p><noscript><img src="{first}_720w.jpg"></noscript><img src="data:image/svg+xml;utf8,x" data-original="{first}_r.jpg">'
                  f'<p>见下图</p><img data-actualsrc="{second}_720w.jpg">')
        entity = {"id": "123456", "title": "文章", "content": markup, "author": {"name": "作者"}}
        page = f'<script id="js-initialData" type="text/json">{json.dumps({"initialState": {"entities": {"articles": {"123456": entity}}}})}</script>'
        payload = self.save("https://zhuanlan.zhihu.com/p/123456", answers={"/p/123456": page})
        row, text, facts = self.item(payload)
        self.assertEqual((row["status"], len(facts["images"]), text.count("](images/")), ("saved", 2, 2))
        self.assertIn("位置没有保留", text)
        photos = {"code": 0, "data": {"id": "7300000000000000002", "title": "图集", "author": {"unique_id": "someone"},
                                      "images": ["https://p16.tiktokcdn-us.com/1.jpeg", "https://p16.tiktokcdn-us.com/2.jpeg"]}}
        payload = self.save(TIKTOK.replace("video/7300000000000000001", "photo/7300000000000000002"), "--media", "all", out="photos",
                            answers={"tikwm.com": json.dumps(photos), "www.tiktok.com": "<html></html>"})
        row, _, facts = self.item(payload)
        self.assertEqual((row["status"], row["video"], len(facts["images"])), ("saved", False, 2))

    def test_voice_and_drawn_text_leave_a_trace(self):
        body = '<mpvoice name="第一期音频" voice_encode_fileid="abc"></mpvoice><svg><style>.a{}</style><text>图里的字</text></svg>'
        row, text, facts = self.item(self.save(ARTICLE, answers={"mp.weixin": article(body)}))
        self.assertEqual((row["status"], row["incomplete"], facts["embedded_audio"]), ("partial", ["audio_not_saved", "svg_text_skipped"], ["第一期音频"]))
        self.assertIn("[音频：第一期音频，未下载]", text)
        clip = '<iframe class="video_iframe" data-mpvid="wxv_123"></iframe><svg><path d="M0 0"></path></svg>'
        self.assertEqual(self.save(ARTICLE, answers={"mp.weixin": article(clip)}, out="plain")["items"][0]["status"], "saved")
        row = self.save(ARTICLE, "--media", "all", answers={"mp.weixin": article(clip)}, out="all")["items"][0]
        self.assertEqual(row["incomplete"], ["video:embedded_not_supported"])

    def test_polls_and_quoted_pictures_belong_to_the_post(self):
        row = status(poll={"choices": [{"label": "选项甲", "percentage": 60}, {"label": "选项乙", "percentage": 40}], "total_votes": 10},
                     quote={"id": "42", "text": "被引用", "author": {"screen_name": "q"}, "media": {"photos": [{"url": "https://pbs.twimg.com/media/q.jpg"}]}})
        text, facts = self.item(self.save(POST, answers={"fxtwitter": fx(row)}))[1:]
        self.assertIn("投票（共 10 票）：\n\n- 选项甲（60%）\n- 选项乙（40%）", text)
        self.assertIn("> ![](images/002.png)", text)
        self.assertEqual(self.save(POST, answers={"fxtwitter": fx(status(poll={"choices": "?"}))}, out="odd")["items"][0]["incomplete"], ["poll_unreadable"])

    def test_a_column_link_is_refused_instead_of_saving_its_first_article(self):
        rows = [{"id": n, "title": f"第{n}篇", "url": f"https://zhuanlan.zhihu.com/p/{n}", "content": "<p>正文</p>", "author": {"name": "A"}} for n in (1, 2)]
        payload = self.save("https://www.zhihu.com/column/c_1234567", code=2, answers={"/api/columns/": json.dumps({"data": rows})})
        self.assertEqual(payload["items"][0]["reason"], "wrong_link_type")
        self.assertIn("collection", payload["items"][0]["message"])

    def test_a_readable_path_is_encoded_and_an_odd_one_costs_only_the_picture(self):
        self.assertEqual(media.approved("https://mmbiz.qpic.cn/图片/640?a=%2F&b=图", "wechat"), "https://mmbiz.qpic.cn/%E5%9B%BE%E7%89%87/640?a=%2F&b=%E5%9B%BE")
        page = article('<p><img data-src="https://mmbiz.qpic.cn/a/640"></p>')
        with patch.object(media, "fetch_image", side_effect=UnicodeEncodeError("ascii", "图", 0, 1, "x")):
            row, text, facts = self.item(self.save(ARTICLE, answers={"mp.weixin": page}))
        self.assertEqual((row["status"], row["incomplete"], facts["images"][0]["reason"]), ("partial", ["images_incomplete"], "unreadable_address"))
        self.assertIn("正文内容足够长", text)


    def test_a_picture_survives_two_dropped_connections_but_not_a_refusal(self):
        def attempts(*codes):
            with patch.object(media, "fetch_image", side_effect=[*(SaveError(code, "x") for code in codes), (".png", b"data")]) as fetch:
                stored, records = media.save_images(["https://pbs.twimg.com/a.jpg"], "x", Path(tempfile.mkdtemp(dir=self.root)))
            return len(stored), fetch.call_count, records[0].get("reason")
        self.assertEqual(attempts("network_error", "network_error"), (1, 3, None))
        self.assertEqual(attempts("network_error", "network_error", "network_error"), (0, 3, "network_error"))
        self.assertEqual(attempts("timeout", "timeout"), (0, 2, "timeout"))
        self.assertEqual(attempts("http_error"), (0, 1, "http_error"))

    def test_a_video_connection_is_repeated_before_the_first_byte_only(self):
        good = FakeAnswer(b"1234", Content_Type="video/mp4", Content_Length="4")
        with patch.object(media, "open_media", side_effect=[ConnectionResetError(), OSError("EOF"), good]) as opened:
            self.assertEqual(media.save_video("https://video.twimg.com/a.mp4", "x", self.root / "a.mp4").read_bytes(), b"1234")
        self.assertEqual(opened.call_count, 3)
        short = FakeAnswer(b"12", Content_Type="video/mp4", Content_Length="4")
        with patch.object(media, "open_media", side_effect=[short]) as opened, self.assertRaises(SaveError):
            media.save_video("https://video.twimg.com/a.mp4", "x", self.root / "b.mp4")
        self.assertEqual(opened.call_count, 1)


class BatchTests(BoundaryCase):
    def test_only_consecutive_article_blocks_stop_the_articles(self):
        page, links = article("<p>x</p>"), [ARTICLE[:-1] + letter for letter in "abcdef"]
        posts = [f"https://x.com/a/status/{number}" for number in (111, 222, 333)]
        payload = self.save(*posts, ARTICLE, answers={"fxtwitter": (429, "{}"), "mp.weixin": page})
        self.assertEqual([row["status"] for row in payload["items"]], ["failed"] * 3 + ["saved"])
        gone = "<html><body>该内容已被发布者删除</body></html>"
        payload = self.save(*links, out="mixed", answers=dict(zip(links, (BLOCKED, gone, BLOCKED, gone, BLOCKED, page))))
        self.assertEqual(payload["items"][-1]["status"], "saved")

    def test_an_odd_response_costs_one_item(self):
        payload = self.save(ARTICLE, POST, answers={"mp.weixin": article("<p>x</p>"), "fxtwitter": fx(status(author=7, media=[1], quote={"id": "42", "article": "?"}))})
        self.assertEqual([row["status"] for row in payload["items"]], ["saved", "saved"])
        with patch.object(command, "_read_once", side_effect=[AttributeError("odd"), command.Content(platform="wechat", url=ARTICLE, body="正文")]):
            payload = self.save(POST, ARTICLE, out="odd")
        self.assertEqual([(row["status"], row.get("reason")) for row in payload["items"]], [("failed", "unexpected_response"), ("saved", None)])
        self.assertTrue((Path(payload["output_dir"]) / "index.md").is_file())

    def test_an_interrupted_run_keeps_the_text_and_its_list(self):
        clip = status(media={"videos": [{"url": "https://video.twimg.com/a.mp4"}]})
        with patch.object(media, "save_video", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.save(ARTICLE, POST, "--media", "all", answers={"mp.weixin": article("<p>x</p>"), "fxtwitter": fx(clip)})
        manifest = json.loads((self.root / "run/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([(row["status"], row.get("reason")) for row in manifest["items"]], [("saved", None), ("failed", "interrupted")])
        texts = [path.read_text(encoding="utf-8") for path in self.root.rglob("content.md")]
        self.assertTrue(any("第一行" in text and "interrupted" in text for text in texts))

    def test_an_interruption_does_not_wait_for_running_pictures(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def fetch(url, platform):
            if url.endswith("1"):
                raise KeyboardInterrupt
            release.wait(20)
            return ".png", b"late"
        page = article("".join(f'<p><img data-src="https://mmbiz.qpic.cn/a/{n}"></p>' for n in (1, 2, 3)))
        started = time.monotonic()
        with patch.object(media, "fetch_image", side_effect=fetch), self.assertRaises(KeyboardInterrupt):
            self.save(ARTICLE, answers={"mp.weixin": page})
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("正文内容足够长", next(self.root.rglob("content.md")).read_text(encoding="utf-8"))
        self.assertTrue((self.root / "run/index.md").is_file())
        release.set()  # let the two late pictures land before the folder is removed
        for worker in threading.enumerate():
            if worker.name.startswith("ThreadPoolExecutor"):
                worker.join(10)

    def test_an_older_article_link_is_not_called_an_account(self):
        link = ARTICLE.replace("https", "http")
        self.assertEqual(self.save(link, answers={ARTICLE: article("<p>x</p>")})["items"][0]["status"], "saved")
        self.assertEqual(command.route("https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=abc")[1:], ("", "wrong_link_type"))

    def test_a_post_opened_over_an_account_page_is_a_post(self):
        self.assertEqual(command.route("https://weibo.com/u/1234567890?layerid=5000000000000000"), ("weibo", "public_reader", ""))
        self.assertEqual(command.route("https://weibo.com/u/1234567890")[2], "wrong_link_type")


class MarkdownTests(BoundaryCase):
    def test_foreign_text_never_becomes_live_html(self):
        tag = "<img src=https://evil.example/t.png>"
        body = f"<p><code>`` {tag.replace('<', '&lt;')} ``</code></p><p><code>a ` {tag.replace('<', '&lt;')}<section>x</section></code></p>"
        text = self.item(self.save(ARTICLE, answers={"mp.weixin": article(body, title=tag.replace("<", "&lt;"))}))[1]
        self.assertIn("``` `` " + tag + " `` ```", text)
        self.assertIn("`` a ` " + tag + " ``", text)
        shown = tag.replace("<", "&lt;")
        self.assertIn("\n# " + shown, text)
        essay = {"title": "长文", "content": {"blocks": [{"text": "看 " + tag}, {"type": "code-block", "text": "```\n" + tag}]}}
        text = self.item(self.save(POST, answers={"fxtwitter": fx(status(article=essay))}, out="essay"))[1]
        self.assertIn("看 " + shown, text)
        self.assertIn("````\n```\n" + tag + "\n````", text)
        rows = ({"platform": "weibo", "text": tag, "item_id": "1"}, {"platform": "weibo", "item_type": "comment", "text": tag, "author_name": tag})
        payload = self.save("--from-results", self.results(*rows), out="rows")
        self.assertEqual(self.disk(payload).count(shown), 3)
        self.assertEqual(files.plain("\\" + tag), "\\" + shown)  # a backslash in the text cannot undo it
        self.assertNotIn("<img", (Path(payload["output_dir"]) / "index.md").read_text(encoding="utf-8"))


    def test_bars_in_a_table_and_escaped_emoji_survive(self):
        table = ('<table><tr><th>A</th><th>B</th></tr><tr><td><code>a|b</code></td><td><a href="https://example.com/?q=a|b">k</a></td></tr></table>')
        page = article(table).replace('<meta property="og:title" content="一篇文章">', "<script>var msg_title = '\\uD83D\\uDE00 标题';</script>")
        row, text, _ = self.item(self.save(ARTICLE, answers={"mp.weixin": page}))
        self.assertEqual((row["status"], row["title"]), ("saved", "😀 标题"))
        self.assertIn("| `a\\|b` | [k](https://example.com/?q=a\\|b) |", text)


class TranscriptTests(BoundaryCase):
    CLIP = status(media={"videos": [{"url": "https://video.twimg.com/a.mp4"}]})

    def test_an_x_video_is_fetched_when_only_the_words_are_wanted(self):
        with patch.object(companions, "find_asr", return_value=Path("/x")), patch.object(companions, "transcribe", return_value=("转写", {"engine": "whisper"})), \
                patch.object(media, "save_video", side_effect=lambda url, platform, path: self.clip(path.parent, path.name)):
            row, text, _ = self.item(self.save(POST, "--transcribe", "whisper", answers={"fxtwitter": fx(self.CLIP)}))
        self.assertEqual((row["status"], row["has_transcript"]), ("saved", True))
        self.assertIn("## 文字稿\n\n转写", text)

    def test_nothing_is_downloaded_for_a_missing_companion(self):
        with patch.object(companions, "find_asr", return_value=None), patch.object(media, "save_video", side_effect=AssertionError("downloaded")):
            row = self.save(POST, "--transcribe", "whisper", answers={"fxtwitter": fx(self.CLIP)})["items"][0]
        self.assertEqual((row["incomplete"], row["install"]), (["transcript:companion_missing"], companions.ASR_INSTALL))

    def test_a_title_can_start_with_a_dash_and_a_paid_engine_is_named_in_the_bill(self):
        def run(engine, out, answer):
            with patch.object(companions, "find_asr", return_value=Path("/x/transcribe.py")), patch.object(companions, "run_tool", side_effect=answer) as tool, \
                    patch.object(video, "save_page_media", side_effect=lambda url, platform, folder, kind="video": self.clip(folder)):
                return self.save("--from-results", self.results({**YOUTUBE, "title": "-5度挑战"}), "--transcribe", engine, out=out), tool.call_args[0][0]

        def words(argv, timeout, env=None):
            (Path(argv[argv.index("--output-dir") + 1]) / "a_transcript_full.txt").write_text("词", encoding="utf-8")
            return 0, json.dumps({"event": "DONE", "paid": True}), ""
        payload, argv = run("stepfun", "one", words)
        self.assertEqual((payload["status"], argv[-1]), ("completed", "--title=-5度挑战"))
        self.assertEqual((payload["billing"]["charged_credits"], payload["billing"]["stepfun"]["inputs"]), (0, [1]))
        self.assertNotIn("charged_elsewhere", json.dumps(payload))
        self.assertNotIn("stepfun", run("whisper", "two", words)[0]["billing"])
        self.assertIn("stepfun", run("stepfun", "three", lambda *a, **k: (1, "", "{}"))[0]["billing"])  # it ran, so it may have charged
        self.assertNotIn("stepfun", run("stepfun", "four", lambda *a, **k: (2, "", "{}"))[0]["billing"])  # refused before sending
        with self.assertRaises(SaveError) as caught, patch.object(companions, "find_asr", return_value=Path("/x")), \
                patch.object(companions, "run_tool", side_effect=SaveError("timeout", "slow")):
            companions.transcribe(self.root / "a.m4a", self.root, "stepfun")
        self.assertTrue(caught.exception.details["started"])

    def test_a_plain_save_does_not_start_a_program_for_captions(self):
        class Reader:
            transport = None
            asked = []

            def fetch(self, action, urls, **options):
                self.asked.append((options["include_media"], options["include_transcript"]))
                return type("Envelope", (), {"items": [], "errors": [{"code": "empty_result", "message": "x"}]})()
        for link, argv, expected in (("https://weibo.com/1234567890/OaBcDeFgH", (), (True, False)), ("https://weibo.com/1234567890/OaBcDeFgH", ("--media", "all"), (True, True)),
                                     (TIKTOK, ("--media", "none"), (False, True))):
            with self.subTest(argv=argv), patch.object(cli, "default_registry") as registry, redirect_stdout(io.StringIO()):
                registry.return_value.get.return_value = reader = Reader()
                cli.main(["save", link, *argv, "--output-dir", str(self.root / str(len(reader.asked)))])
                self.assertEqual(reader.asked[-1], expected)

    def test_tiktok_captions_are_read_before_anything_paid_is_suggested(self):
        page = tiktok_page(video={"playAddr": "https://v16-webapp-prime.tiktok.com/x.mp4",
                                  "subtitleInfos": [{"Url": "https://v16-webapp.tiktok.com/cap.vtt", "LanguageCodeName": "eng-US"}]})
        payload = self.save(TIKTOK, answers={"cap.vtt": "WEBVTT\n\n00:00.000 --> 00:01.000\nHELLO CAPTION\n", "www.tiktok.com": page})
        self.assertIn("HELLO CAPTION", self.item(payload)[1])
        self.assertNotIn("follow_up", payload)


class LinkFileTests(BoundaryCase):
    def test_share_texts_and_several_links_on_a_line(self):
        path = self.root / "links.txt"
        path.write_text("68 某人发布了笔记 http://xhslink.com/a/AbCdEf，复制本条信息\n看https://x.com/a/status/1。\nhttps://x.com/a/status/2 https://x.com/a/status/3.\n",
                        encoding="utf-8")
        self.assertEqual(companions.read_links(str(path)), ["http://xhslink.com/a/AbCdEf"] + [f"https://x.com/a/status/{n}" for n in (1, 2, 3)])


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


class ToolTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "no SIGHUP")
    def test_a_run_started_with_nohup_keeps_ignoring_the_closed_window(self):
        before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGHUP, before)
        with video.stop_signals():
            self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
            self.assertIsNot(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    @unittest.skipIf(sys.platform == "win32", "process groups")
    def test_a_signal_during_the_start_still_ends_the_new_program(self):
        real, started = subprocess.Popen, []

        def slow_start(*argv, **options):
            started.append(real(*argv, **options))
            os.kill(os.getpid(), number)  # arrives before the caller holds the process
            time.sleep(0.01)
            return started[-1]
        for number, expected in ((signal.SIGINT, KeyboardInterrupt), (signal.SIGTERM, SystemExit), (signal.SIGHUP, SystemExit)):
            before = signal.signal(number, signal.default_int_handler if number == signal.SIGINT else signal.SIG_DFL)
            self.addCleanup(signal.signal, number, before)
            with self.subTest(signal=number.name), patch.object(video.subprocess, "Popen", side_effect=slow_start), self.assertRaises(expected):
                video.run_tool([sys.executable, "-I", "-c", "import time; time.sleep(20)"], 30)
            self.assertIsNotNone(started[-1].returncode)
        self.assertIsNone(video._held)

    def test_public_reads_also_switch_plugins_off(self):
        calls = []

        def runner(argv, timeout):
            calls.append(argv)
            return (2, "", "yt-dlp: error: no such option: --no-plugin-dirs") if "--no-plugin-dirs" in argv else (0, '{"id": "x"}', "")
        self.assertEqual(run_ytdlp_json("jNQXAC9IVRw", cmd_runner=runner), {"id": "x"})
        self.assertEqual(["--no-plugin-dirs" in argv for argv in calls], [True, False])

    def test_fragment_paths_and_old_programs(self):
        info = {"id": "a", "format_id": "d", "url": "https://v.redd.it/x/DASH.mpd", "fragment_base_url": "https://v.redd.it/x/", "fragments": [{"path": "seg1"}]}
        with patch.object(video, "_check_resolved_host"):
            self.assertTrue(video._bind({**info, "formats": [info]}, "reddit"))
            for path in ("//evil.example/seg1", "https://evil.example/seg1"):
                with self.subTest(path=path), self.assertRaises(SaveError) as caught:
                    video._bind({**info, "formats": [{**info, "fragments": [{"path": path}]}]}, "reddit")
                self.assertEqual(caught.exception.code, "host_not_allowed")
        with patch.object(video, "run_tool", return_value=(2, "", "yt-dlp: error: no such option: --no-plugin-dirs")), self.assertRaises(SaveError) as caught:
            video._call(["yt-dlp"], 1)
        self.assertEqual(caught.exception.code, "yt_dlp_outdated")

    @unittest.skipIf(sys.platform == "win32", "process groups")
    def test_a_tool_ends_with_the_run_that_started_it(self):
        child = "import os,sys,time\nopen(sys.argv[1],'w').write(str(os.getpid()))\ntime.sleep(20)\n"
        # A runner started in the background may pass ignored signals on. Start from the defaults.
        parent = ("import signal, sys\nsignal.signal(signal.SIGINT, signal.default_int_handler)\n"
                  "for number in (signal.SIGTERM, signal.SIGHUP): signal.signal(number, signal.SIG_DFL)\n"
                  f"sys.path.insert(0, {str(Path(video.__file__).resolve().parents[2])!r})\nfrom yichen_research.archive import video\n"
                  f"video.run_tool([sys.executable,'-I','-c',{child!r},sys.argv[1]], 60)\n")
        with tempfile.TemporaryDirectory() as folder:
            runs = []
            for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):  # Ctrl-C, a harness time limit, a closed window
                note = Path(folder) / number.name
                runs.append((number, note, subprocess.Popen([sys.executable, "-B", "-c", parent, str(note)], stderr=subprocess.DEVNULL, start_new_session=True)))
            for number, note, process in runs:
                deadline = time.monotonic() + 15
                while not (note.exists() and note.read_text()) and time.monotonic() < deadline:
                    time.sleep(0.05)
                os.killpg(process.pid, number)
            for number, note, process in runs:
                with self.subTest(signal=number.name):
                    self.assertNotEqual(process.wait(10), 0)
                    with self.assertRaises(ProcessLookupError):
                        os.kill(int(note.read_text()), 0)


if __name__ == "__main__":
    unittest.main()
