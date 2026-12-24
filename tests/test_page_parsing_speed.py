"""The faster page reader returns exactly what the careful one did."""
import json
import unittest

from yichen_research.core.normalize import clean_text
from yichen_research.providers.social_free.http_utils import extract_assigned_json

MARK = "window.__INITIAL_STATE__="


class PageParsing(unittest.TestCase):
    def test_plain_json_stops_at_the_end_of_the_object(self):
        value = {"a": [1, {"b": '}x"{', "c": "\\"}], "中文": None}
        for tail in ("", ";", "};var y={}", "</script><script>{"):
            self.assertEqual(extract_assigned_json("var x;" + MARK + json.dumps(value) + tail, MARK), value)

    def test_javascript_values_are_still_repaired(self):
        page = MARK + '{"a":undefined,"s":new Set([1,2]),"m":new Map(),"l":[undefined,1]};'
        self.assertEqual(extract_assigned_json(page, MARK), {"a": None, "s": [1, 2], "m": [], "l": [None, 1]})

    def test_missing_broken_and_hostile_pages_return_nothing(self):
        for page in ("no marker {}", MARK, MARK + "{bad", MARK + '{"a":', MARK + '{"a":' * 200_000,
                     MARK + '{"a":' * 60_000 + "1" + "}" * 60_000):
            self.assertIsNone(extract_assigned_json(page, MARK))

    def test_every_control_character_is_removed_except_newline_and_tab(self):
        text = "".join(map(chr, range(0xA0)))
        kept = clean_text("a" + text + "b")
        self.assertFalse([ch for ch in kept if ch not in "\n\t" and (ch < " " or "\x7f" <= ch < "\xa0")])
        self.assertEqual(clean_text("a\x00\x07b\tc\nd\x85e  f"), "ab\tc\nde f")


if __name__ == "__main__":
    unittest.main()
