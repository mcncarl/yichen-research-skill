"""Paid posts must not lose their images when they carry no text."""
import unittest
from yichen_research.providers.social_sba.adapter import SocialBatchProvider, _post_media_urls




class SbaMediaPreservationTests(unittest.TestCase):
    def test_image_list_dicts_become_image_urls(self):
        item = SocialBatchProvider._normalize_post_dict("xiaohongshu", {
            "id": "65f0", "url": "https://www.xiaohongshu.com/explore/65f0",
            "imageList": [{"urlDefault": "https://img.example/1.jpg"},
                          {"url": "https://img.example/2.jpg"},
                          {"urlDefault": "https://img.example/1.jpg"},
                          {"src": "ftp://img.example/3.jpg"}],
            "stats": {"likes": 3},
        })
        self.assertEqual(item.extra["image_urls"],
                         ["https://img.example/1.jpg", "https://img.example/2.jpg"])
        self.assertFalse(item.title or item.text)

    def test_text_posts_also_keep_media(self):
        item = SocialBatchProvider._normalize_post_dict("xiaohongshu", {
            "id": "65f0", "title": "有標題的圖文",
            "images": ["https://img.example/1.jpg"],
        })
        self.assertEqual(item.extra["image_urls"], ["https://img.example/1.jpg"])

    def test_media_url_collection_accepts_provider_spellings_and_caps(self):
        rows = _post_media_urls({"media": [{"href": "https://img.example/a.jpg"}],
                                  "image_urls": ["https://img.example/b.jpg"] * 30})
        self.assertIn("https://img.example/a.jpg", rows)
        self.assertIn("https://img.example/b.jpg", rows)
        self.assertLessEqual(len(rows), 20)



if __name__ == "__main__":
    unittest.main()
