"""A timeout keeps its own code, and a corrupt response is a transport failure."""
import unittest

from yichen_research.providers.social_free.discovery import classify
from yichen_research.providers.social_free.http_utils import PublicTransportError, _decompress_body


class TransportErrors(unittest.TestCase):
    def test_timeout_is_told_apart_from_other_failures(self):
        self.assertEqual(classify(PublicTransportError("x", is_timeout=True)).code, "public_timeout")
        self.assertNotEqual(classify(PublicTransportError("x")).code, "public_timeout")

    def test_corrupt_gzip_is_a_transport_error(self):
        with self.assertRaises(PublicTransportError):
            _decompress_body(b"not-gzip", {"content-encoding": "gzip"}, 1024)


if __name__ == "__main__":
    unittest.main()
