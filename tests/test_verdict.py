import unittest
from datetime import datetime, timedelta, timezone

from whowroteit.models import BlameInfo, EditRecord
from whowroteit.verdict import classify

T0 = datetime(2025, 1, 10, 12, 0, tzinfo=timezone.utc)
SPECIFIC = "    total = sum(item.price for item in basket)"


def blame(text=SPECIFIC, commit_time=T0 + timedelta(days=1)):
    return BlameInfo("/repo", "pkg/shop.py", 7, text, "b" * 40, commit_time, "subject")


def rec(minutes=0, tool="Edit", session="s1", path_matches=True, uid=None, whole_line=True):
    return EditRecord(
        time=T0 + timedelta(minutes=minutes), tool=tool, session_id=session,
        tool_use_id=uid or f"toolu_{tool}_{session}_{minutes}",
        target_path="/repo/pkg/shop.py" if path_matches else ("/elsewhere/x.py" if tool != "Bash" else None),
        path_matches=path_matches, sidechain=False, log_file="/logs/s.jsonl",
        whole_line=whole_line)


class NoneTier(unittest.TestCase):
    def test_no_records(self):
        v = classify([], blame(), T0 - timedelta(days=30))
        self.assertEqual(v.tier, "none")
        self.assertIsNone(v.origin)
        self.assertIn("no AI edit wrote this exact line", v.reasons[0])

    def test_no_records_no_logs(self):
        v = classify([], blame(), None)
        self.assertEqual(v.tier, "none")
        self.assertIn("no AI edit", v.reasons[0])

    def test_logs_start_after_commit(self):
        v = classify([], blame(commit_time=T0), T0 + timedelta(days=5))
        self.assertEqual(v.tier, "none")
        self.assertIn("logs start on 2025-01-15, after this commit", v.reasons[0])


class WeakTier(unittest.TestCase):
    def test_short_line(self):
        r = [rec(5), rec(1, session="s2")]
        v = classify(r, blame(text="x = 1"), None)
        self.assertEqual(v.tier, "weak")
        self.assertEqual(v.origin, r[1])  # earliest
        self.assertTrue(any("short or common" in s for s in v.reasons))
        self.assertTrue(any("earliest of the 2" in s for s in v.reasons), v.reasons)

    def test_common_lines(self):
        for text in ["}", "    pass", "return None", "else:", "import os"]:
            self.assertEqual(classify([rec()], blame(text=text), None).tier, "weak", text)

    def test_common_line_even_if_long(self):
        v = classify([rec()], blame(text="from __future__ import annotations"), None)
        self.assertEqual(v.tier, "weak")

    def test_weak_prefers_path_match(self):
        r = [rec(0, path_matches=False), rec(3)]
        self.assertEqual(classify(r, blame(text="pass"), None).origin, r[1])


class ExactTier(unittest.TestCase):
    def test_single_edit(self):
        r = [rec()]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "exact")
        self.assertEqual(v.origin, r[0])
        self.assertTrue(v.reasons[0].startswith("an Edit call wrote"), v.reasons)

    def test_write_and_multiedit_same_session(self):
        r = [rec(4, tool="MultiEdit"), rec(0, tool="Write")]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "exact")
        self.assertEqual(v.origin.tool, "Write")

    def test_copies_of_one_call_count_as_one_session(self):
        r = [rec(0, session="s1", uid="toolu_x"), rec(0, session="s2", uid="toolu_x"),
             rec(0, session="s3", uid="toolu_x")]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "exact")
        self.assertEqual(v.origin, r[0])
        self.assertFalse(any("sessions wrote" in s for s in v.reasons))


class StrongTier(unittest.TestCase):
    def test_longer_line_written_is_not_exact(self):
        r = [rec(whole_line=False)]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "strong")
        self.assertEqual(v.origin, r[0])
        self.assertIn("the AI wrote a longer line; someone may have edited it since", v.reasons)

    def test_whole_line_from_a_later_edit_does_not_make_exact(self):
        # origin wrote a longer line; a later edit in the session wrote it whole
        r = [rec(0, whole_line=False), rec(5)]
        self.assertEqual(classify(r, blame(), None).tier, "strong")

    def test_bash(self):
        r = [rec(tool="Bash", path_matches=False)]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "strong")
        self.assertEqual(v.origin, r[0])
        self.assertTrue(any("Bash command" in s for s in v.reasons))
        self.assertTrue(any("different path" in s for s in v.reasons))

    def test_path_mismatch(self):
        v = classify([rec(path_matches=False)], blame(), None)
        self.assertEqual(v.tier, "strong")
        self.assertTrue(any("different path, not pkg/shop.py" in s for s in v.reasons))

    def test_multiple_sessions(self):
        r = [rec(0, session="s1"), rec(9, session="s2")]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "strong")
        self.assertEqual(v.origin, r[0])
        self.assertTrue(any("2 sessions" in s for s in v.reasons))

    def test_earliest_wrong_path_origin_prefers_match(self):
        r = [rec(0, path_matches=False), rec(2)]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "strong")
        self.assertEqual(v.origin, r[1])
        self.assertTrue(any("earliest edit targeted a different path" in s for s in v.reasons))

    def test_bash_then_edit(self):
        r = [rec(0, tool="Bash", path_matches=False), rec(5)]
        v = classify(r, blame(), None)
        self.assertEqual(v.tier, "strong")
        self.assertEqual(v.origin, r[1])


if __name__ == "__main__":
    unittest.main()
