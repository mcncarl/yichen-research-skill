"""The short form `search PLATFORM QUERY` works and never drops a word."""
import contextlib
import io
import unittest

from yichen_research.cli import _normalize_search_legacy, build_parser


def parse(*argv):
    parser = build_parser()
    args = parser.parse_args(list(argv))
    _normalize_search_legacy(args, parser)
    return args.platform, args.query


class ShortSearchForm(unittest.TestCase):
    def test_platform_then_query(self):
        self.assertEqual(parse("--tier", "free", "search", "youtube", "AI video"), ("youtube", ["AI video"]))
        self.assertEqual(parse("search", "youtube", "AI", "video"), ("youtube", ["AI video"]))

    def test_query_alone(self):
        self.assertEqual(parse("search", "hello world"), (None, ["hello world"]))
        self.assertEqual(parse("search", "youtube:AI", "video"), (None, ["youtube:AI video"]))

    def test_first_word_is_kept_unless_it_names_a_platform(self):
        self.assertEqual(parse("search", "AI", "video"), (None, ["AI video"]))
        self.assertEqual(parse("search", "--platform", "youtube", "AI", "video"), ("youtube", ["AI video"]))
        self.assertEqual(parse("search", "小红书", "露营", "装备"), ("小红书", ["露营 装备"]))

    def test_options_are_unchanged(self):
        self.assertEqual(parse("search", "--query", "x", "--platform", "youtube"), ("youtube", ["x"]))
        self.assertEqual(parse("search", "--query", "x:a", "--query", "x:b"), (None, ["x:a", "x:b"]))

    def test_unquoted_query_is_refused_instead_of_searching_for_its_first_word(self):
        for argv in (("--platform", "youtube", "--query", "AI", "video"), ("youtube", "--query", "AI"), ()):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit) as stop:
                    parse("search", *argv)
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("--query" if argv else "PLATFORM QUERY", err.getvalue())


if __name__ == "__main__":
    unittest.main()
