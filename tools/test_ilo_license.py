"""Tests for the iLO licence helper.

The focus is the failure modes that actually waste an evaluation key: stray
formatting, mistyped characters, and keys of the wrong length.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ilo_license as L

GOOD = "247RH-ZPJ8S-7B17D-FCE55-DDD17"


class Normalise(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(L.normalise(GOOD), GOOD.replace("-", ""))

    def test_lowercase_and_spaces(self):
        self.assertEqual(L.normalise(" 247rh zpj8s 7b17d fce55 ddd17 "),
                         GOOD.replace("-", ""))

    def test_underscores(self):
        self.assertEqual(L.normalise(GOOD.replace("-", "_")), GOOD.replace("-", ""))

    def test_empty(self):
        with self.assertRaises(L.KeyError_):
            L.normalise("   ")

    def test_ambiguous_letter_rejected(self):
        with self.assertRaises(L.KeyError_):
            L.normalise(GOOD[:-1] + "O")

    def test_all_four_excluded_letters(self):
        for ch in "ILOU":
            with self.assertRaises(L.KeyError_, msg=ch):
                L.normalise("247RH" + ch + "ZPJ8S7B17DFCE55DDD17")

    def test_punctuation_rejected(self):
        with self.assertRaises(L.KeyError_):
            L.normalise(GOOD + "!")


class Formatting(unittest.TestCase):
    def test_groups_of_five(self):
        self.assertEqual(L.format_key("A" * 25), "AAAAA-AAAAA-AAAAA-AAAAA-AAAAA")

    def test_roundtrip(self):
        self.assertEqual(L.format_key(L.normalise(GOOD)), GOOD)


class Suggestions(unittest.TestCase):
    def test_confusable_o_is_suggested_as_zero(self):
        guessed = L.suggest("247RH-ZPJ8S-7B17D-FCE55-DDD1O")
        self.assertEqual(guessed, ["247RH-ZPJ8S-7B17D-FCE55-DDD10"])

    def test_i_and_l_become_one(self):
        grouped = "11111-11111-11111-11111-11111"
        self.assertEqual(L.suggest("I" * 25), [grouped])
        self.assertEqual(L.suggest("L" * 25), [grouped])

    def test_no_guess_when_hopeless(self):
        self.assertEqual(L.suggest("nonsense"), [])


class Validate(unittest.TestCase):
    def test_good_key_has_no_problems(self):
        formatted, problems = L.validate(GOOD)
        self.assertEqual(problems, [])
        self.assertEqual(formatted, GOOD)

    def test_short_key_reports_length(self):
        formatted, problems = L.validate("247RH-ZPJ8S")
        self.assertEqual(formatted, "247RH-ZPJ8S")
        self.assertIn("exactly 25", problems[0])

    def test_wrong_alphabet_reports_and_suggests(self):
        _, problems = L.validate(GOOD[:-1] + "O")
        self.assertTrue(any("O" in p for p in problems))
        self.assertTrue(any("did you mean" in p for p in problems))

    def test_empty_is_rejected(self):
        _, problems = L.validate("")
        self.assertTrue(problems)


class GenerationNote(unittest.TestCase):
    def test_leading_two_is_pre_2005(self):
        self.assertIn("pre-2005", L.generation_note(GOOD))

    def test_other_leading_char_is_newer_format(self):
        self.assertIn("newer format", L.generation_note("3" + GOOD[1:]))


class Payloads(unittest.TestCase):
    def test_clp_uses_documented_syntax(self):
        text = L.clp_payload(GOOD)
        self.assertIn("set /map1 license=" + GOOD, text)
        self.assertIn("show /map1/license", text)
        self.assertIn("reset /map1", text)

    def test_clp_can_skip_reset(self):
        self.assertNotIn("reset /map1", L.clp_payload(GOOD, reset=False))

    def test_clp_uses_crlf(self):
        self.assertIn("\r\n", L.clp_payload(GOOD))

    def test_ribcl_contains_key(self):
        text = L.ribcl_payload(GOOD, "Administrator", "secret")
        self.assertIn('<ACTIVATE="%s"/>' % GOOD, text)
        self.assertIn('USER_LOGIN="Administrator"', text)


class Parsing(unittest.TestCase):
    def test_firmware_version(self):
        self.assertEqual(L.parse_firmware("Firmware Version: 1.96"), "1.96")
        self.assertEqual(L.parse_firmware("  iLO 1.96 "), "1.96")

    def test_firmware_missing(self):
        self.assertIsNone(L.parse_firmware("no numbers here"))

    def test_unlicensed_state(self):
        state = L.parse_license("License Type = Not Licensed")
        self.assertFalse(state["licensed"])

    def test_licensed_state_from_key(self):
        state = L.parse_license("License Key = " + GOOD)
        self.assertTrue(state["licensed"])
        self.assertEqual(state["key"], GOOD)

    def test_unknown_state(self):
        state = L.parse_license("something unparseable")
        self.assertIsNone(state["licensed"])


class SshCommand(unittest.TestCase):
    def test_includes_legacy_algorithms(self):
        cmd = L.ssh_command("10.0.0.1", "Administrator")
        joined = " ".join(cmd)
        self.assertIn("MACs=hmac-sha1", joined)
        self.assertIn("diffie-hellman-group14-sha1", joined)
        self.assertEqual(cmd[-1], "Administrator@10.0.0.1")

    def test_host_key_prompts_disabled(self):
        joined = " ".join(L.ssh_command("h", "u"))
        self.assertIn("BatchMode=yes", joined)
        self.assertIn("UserKnownHostsFile=/dev/null", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class ClockParsing(unittest.TestCase):
    """The iLO clock decides both acceptance and remaining term."""

    def test_ctime_from_clp_date(self):
        self.assertEqual(L.parse_clock("Sat Nov  5 13:59:25 2022"),
                         (2022, 11, 5))

    def test_iso(self):
        self.assertEqual(L.parse_clock("2026-12-11"), (2026, 12, 11))

    def test_us_slashes(self):
        self.assertEqual(L.parse_clock("12/11/2026"), (2026, 12, 11))

    def test_garbage_is_none(self):
        self.assertIsNone(L.parse_clock("no date here"))
        self.assertIsNone(L.parse_clock("Fri Xxx 99 99:99:99 9999"))

    def test_year_in_banner_of_show_output(self):
        text = "status=0\nSat Dec 11 10:22:31 2026\n/map1"
        self.assertEqual(L.parse_clock(text), (2026, 12, 11))


class ClockSanity(unittest.TestCase):
    def test_flat_battery_year_is_flagged(self):
        problems = L.clock_sanity(2003)
        self.assertTrue(problems)
        self.assertIn("expires the moment", problems[0])

    def test_1970_is_flagged(self):
        self.assertTrue(L.clock_sanity(1970))

    def test_current_year_is_clean(self):
        self.assertEqual(L.clock_sanity(2026), [])

    def test_just_before_2010_still_flagged(self):
        self.assertTrue(L.clock_sanity(2009))


class ExpiryMaths(unittest.TestCase):
    def test_ninety_days_from_install(self):
        r = L.evaluate_expiry((2026, 12, 11), (2026, 12, 11))
        self.assertEqual(r["expires"], __import__("datetime").date(2027, 3, 11))
        self.assertEqual(r["days_left"], 90)

    def test_counts_down(self):
        r = L.evaluate_expiry((2026, 12, 11), (2027, 1, 10))
        self.assertEqual(r["days_left"], 60)

    def test_expired_goes_negative(self):
        r = L.evaluate_expiry((2026, 12, 11), (2027, 6, 1))
        self.assertLess(r["days_left"], 0)

    def test_sixty_day_term_still_supported(self):
        r = L.evaluate_expiry((2026, 12, 11), (2026, 12, 11), days=60)
        self.assertEqual(r["days_left"], 60)


class GenerationVsTerm(unittest.TestCase):
    def test_explains_60_vs_90(self):
        note = L.generation_vs_term(GOOD)
        self.assertIn("90 days", note)
        self.assertIn("installation", note)
        self.assertIn("60", note)
