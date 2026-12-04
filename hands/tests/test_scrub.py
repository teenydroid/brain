"""scrub: one line safe to keep and publish, addresses included."""

from __future__ import annotations

import unittest

from teeny_hands.scrub import scrub


class ScrubTest(unittest.TestCase):
    def test_an_email_address_is_taken_out(self):
        self.assertEqual(scrub("mail me at jane.doe@example.com please"),
                         "mail me at [address] please")

    def test_an_ipv6_address_is_taken_out(self):
        self.assertEqual(scrub("my server is 2001:db8:85a3::8a2e:370:7334 ok"),
                         "my server is [host] ok")
        self.assertEqual(scrub("loopback ::1 here"), "loopback [host] here")

    def test_a_compressed_ipv6_with_an_embedded_quad_keeps_the_quad_whole(self):
        # A hex group followed by "." and a digit is the first octet of an
        # embedded dotted quad, not part of the literal: eating it left
        # ".0.2.1" standing (chan test_reads caught it at plain() level).
        self.assertEqual(scrub("host ::ffff:192.0.2.1 here"),
                         "host [host]:[host] here")
        self.assertEqual(scrub("host 2001:db8::192.0.2.1 here"),
                         "host 2001:db8::[host] here")

    def test_clock_times_and_scope_separators_survive(self):
        self.assertEqual(scrub("meet at 12:34:56 today"),
                         "meet at 12:34:56 today")
        self.assertEqual(scrub("use std::vector v"), "use std::vector v")


if __name__ == "__main__":
    unittest.main()
