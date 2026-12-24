"""Hours-long waits are respected. Only a broken header is cut to one day."""
import unittest
from email.utils import formatdate

from yichen_research.providers.social_free.free_state import retry_after


class RetryAfterCap(unittest.TestCase):
    def test_real_waits_are_unchanged(self):
        for seconds in (0, 120, 38923, 86400):
            self.assertEqual(retry_after({"Retry-After": str(seconds)}), seconds)
        now = 1_800_000_000
        self.assertEqual(retry_after({"retry-after": formatdate(now + 38923, usegmt=True)}, now=now), 38923)

    def test_absurd_waits_are_capped_at_one_day(self):
        now = 1_800_000_000
        self.assertEqual(retry_after({"Retry-After": "9999999999"}), 86400)
        self.assertEqual(retry_after({"Retry-After": formatdate(now + 10**8, usegmt=True)}, now=now), 86400)
        self.assertEqual(retry_after({"Retry-After": formatdate(now - 60, usegmt=True)}, now=now), 0)


if __name__ == "__main__":
    unittest.main()
