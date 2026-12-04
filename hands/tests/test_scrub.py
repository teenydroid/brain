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
        # A compressed prefix that ends at "::" before a quad is taken out
        # too: leaving "2001:db8::" standing exposed the network prefix.
        self.assertEqual(scrub("host 2001:db8::192.0.2.1 here"),
                         "host [host][host] here")
        # The bare leading form has no hex groups at all: "::" is still
        # part of the literal and goes with the quad.
        self.assertEqual(scrub("host ::192.0.2.1 here"),
                         "host [host][host] here")

    def test_a_full_ipv6_with_an_embedded_quad_goes_whole(self):
        # Six hex groups then a dotted quad is the standard IPv4-embedded
        # shape: the whole literal goes as one marker, not just the quad.
        self.assertEqual(scrub("host 2001:db8:0:0:0:0:192.0.2.1 down"),
                         "host [host] down")
        self.assertEqual(scrub("server 2001:db8:85a3:0:0:8a2e:192.0.2.1 ok"),
                         "server [host] ok")
        self.assertEqual(scrub("[2001:DB8:85A3:0:0:8A2E:192.0.2.1]:80"),
                         "[[host]]:80")

    def test_clock_times_and_scope_separators_survive(self):
        self.assertEqual(scrub("meet at 12:34:56 today"),
                         "meet at 12:34:56 today")
        self.assertEqual(scrub("use std::vector v"), "use std::vector v")


if __name__ == "__main__":
    unittest.main()
