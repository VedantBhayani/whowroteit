"""Tests for whowroteit.traces, using small synthetic JSONL logs."""
from __future__ import annotations

import itertools
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from whowroteit.models import BlameInfo
from whowroteit.traces import earliest_log_time, find_edits
from whowroteit.verdict import classify

SID = "11111111-aaaa-4bbb-8ccc-000000000001"
SID2 = "22222222-aaaa-4bbb-8ccc-000000000002"
SID3 = "33333333-aaaa-4bbb-8ccc-000000000003"
LINE = "    total = compute_widget_total(items, rate=0.25)"
NEEDLE = LINE.strip()
REL = "pkg/widgets.py"
_COUNTER = itertools.count(1)


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def user(text, t, sid=SID, sidechain=False, **extra):
    rec = {"type": "user", "sessionId": sid, "isSidechain": sidechain,
           "uuid": "u-%d" % next(_COUNTER), "message": {"role": "user", "content": text}}
    if t is not None:
        rec["timestamp"] = t
    rec.update(extra)
    return rec


def tool_result(t, sid=SID):
    return {"type": "user", "sessionId": sid, "isSidechain": False, "timestamp": t,
            "uuid": "r-%d" % next(_COUNTER),
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "x", "content": "ok"}]}}


def call(tid, name, inp, t, sid=SID, sidechain=False):
    rec = {"type": "assistant", "sessionId": sid, "isSidechain": sidechain,
           "uuid": "a-%d" % next(_COUNTER), "message": {"role": "assistant", "content": [
               {"type": "text", "text": "Working on it."},
               {"type": "tool_use", "id": tid, "name": name, "input": inp}]}}
    if t is not None:
        rec["timestamp"] = t
    return rec


def write_log(path: Path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


class TracesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj = self.root / "C--work-demo"

    def tearDown(self):
        self._tmp.cleanup()

    def find(self, before="2030-01-01T00:00:00Z", text=LINE, rel=REL):
        return find_edits(text, rel, ts(before), logs_root=self.root)

    # --- matching -------------------------------------------------------

    def test_edit_write_multiedit_bash_all_match(self):
        write_log(self.proj / (SID + ".jsonl"), [
            user("please add the total", "2026-01-01T10:00:00.000Z"),
            call("t1", "Edit", {"file_path": "C:\\work\\demo\\pkg\\widgets.py",
                                "old_string": "x", "new_string": "a\n" + LINE + "\nb"},
                 "2026-01-01T10:01:00.000Z"),
            call("t2", "Write", {"file_path": "/home/dev/demo/pkg/widgets.py",
                                 "content": LINE}, "2026-01-01T10:02:00.000Z"),
            call("t3", "MultiEdit", {"file_path": "/home/dev/demo/other.py",
                                     "edits": [{"old_string": "q", "new_string": "zz"},
                                               {"old_string": "r", "new_string": LINE}]},
                 "2026-01-01T10:03:00.000Z"),
            call("t4", "Bash", {"command": "echo '%s' >> pkg/widgets.py" % NEEDLE},
                 "2026-01-01T10:04:00.000Z"),
            call("t5", "Read", {"file_path": "/home/dev/demo/pkg/widgets.py"},
                 "2026-01-01T10:05:00.000Z"),
            call("t6", "Edit", {"file_path": "/home/dev/demo/pkg/widgets.py",
                                "old_string": LINE, "new_string": "gone"},
                 "2026-01-01T10:06:00.000Z"),
        ])
        recs = self.find()
        self.assertEqual([r.tool_use_id for r in recs], ["t1", "t2", "t3", "t4"])
        self.assertEqual([r.tool for r in recs], ["Edit", "Write", "MultiEdit", "Bash"])
        e, w, m, b = recs
        self.assertEqual(e.target_path, "C:/work/demo/pkg/widgets.py")
        self.assertTrue(e.path_matches)
        self.assertTrue(w.path_matches)
        self.assertFalse(m.path_matches)
        self.assertIsNone(b.target_path)
        self.assertFalse(b.path_matches)
        self.assertEqual(e.session_id, SID)
        self.assertFalse(e.sidechain)
        self.assertEqual(e.time, ts("2026-01-01T10:01:00Z"))
        self.assertEqual(e.time.tzinfo, timezone.utc)
        self.assertTrue(e.log_file.endswith(SID + ".jsonl"))

    def test_before_cutoff_and_missing_timestamp(self):
        write_log(self.proj / (SID + ".jsonl"), [
            call("old", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                 "2026-01-01T10:00:00Z"),
            call("late", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                 "2026-01-03T10:00:00Z"),
            call("nots", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE}, None),
        ])
        recs = self.find(before="2026-01-02T00:00:00Z")
        self.assertEqual([r.tool_use_id for r in recs], ["old"])
        # the cutoff is inclusive
        recs = self.find(before="2026-01-03T10:00:00Z")
        self.assertEqual([r.tool_use_id for r in recs], ["old", "late"])

    def test_naive_before_treated_as_utc(self):
        write_log(self.proj / (SID + ".jsonl"), [
            call("t1", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                 "2026-01-01T10:00:00Z")])
        recs = find_edits(LINE, REL, datetime(2026, 1, 1, 11, 0), logs_root=self.root)
        self.assertEqual(len(recs), 1)

    def test_needle_with_quotes_backslashes_and_unicode(self):
        tricky = 'msg = "caf\u00e9 \\n \u2192 done"  # \u00fcber'
        write_log(self.proj / (SID + ".jsonl"), [
            call("t1", "Write", {"file_path": "/d/pkg/widgets.py", "content": tricky + "\n"},
                 "2026-01-01T10:00:00Z")])
        # a second log written with ensure_ascii=True escapes
        p2 = self.proj / (SID2 + ".jsonl")
        p2.write_text(json.dumps(call("t2", "Edit", {"file_path": "/d/pkg/widgets.py",
                                                     "new_string": tricky},
                                      "2026-01-02T10:00:00Z", sid=SID2)) + "\n",
                      encoding="utf-8")
        recs = self.find(text="  " + tricky + "  ")
        self.assertEqual([r.tool_use_id for r in recs], ["t1", "t2"])

    def test_blank_needle_returns_nothing(self):
        write_log(self.proj / (SID + ".jsonl"), [
            call("t1", "Write", {"file_path": "/d/a.py", "content": "x"}, "2026-01-01T10:00:00Z")])
        self.assertEqual(self.find(text="   "), [])

    def test_missing_root(self):
        self.assertEqual(find_edits(LINE, REL, ts("2030-01-01T00:00:00Z"),
                                    logs_root=self.root / "nope"), [])
        self.assertIsNone(earliest_log_time(self.root / "nope"))

    # --- Bash: only commands that write a file count ----------------------

    def _bash_ids(self, commands):
        recs = [call("b%d" % i, "Bash", {"command": c}, "2026-01-01T10:%02d:00Z" % i)
                for i, c in enumerate(commands)]
        write_log(self.proj / (SID + ".jsonl"), recs)
        return [r.tool_use_id for r in self.find()]

    def test_read_only_bash_is_not_an_edit(self):
        cmds = [
            'grep -n "%s" pkg/widgets.py' % NEEDLE,
            "grep -rn '%s' . 2>&1 | head -5" % NEEDLE,
            'grep "%s" pkg/widgets.py 2>/dev/null' % NEEDLE,
            'cat pkg/widgets.py | grep -F "%s" >/dev/null' % NEEDLE,
            'rg -F "%s" pkg >&2' % NEEDLE,
            'Select-String -Path pkg\\widgets.py -Pattern "%s" | Out-Null' % NEEDLE,
            'findstr /C:"%s" pkg\\widgets.py' % NEEDLE,
        ]
        self.assertEqual(self._bash_ids(cmds), [])

    def test_writing_bash_is_an_edit(self):
        cmds = [
            'echo "%s" > pkg/widgets.py' % NEEDLE,
            "cat >> pkg/widgets.py <<'EOF'\n%s\nEOF" % LINE,
            'echo "%s" | tee -a pkg/widgets.py' % NEEDLE,
            'Set-Content -Path pkg/widgets.py -Value "%s"' % NEEDLE,
            "sed -i 's/old/%s/' pkg/widgets.py" % NEEDLE,
            "python -c \"open('pkg/widgets.py', 'a').write('%s')\"" % NEEDLE,
        ]
        self.assertEqual(self._bash_ids(cmds), ["b0", "b1", "b2", "b3", "b4", "b5"])

    def test_needle_with_redirect_char_inside_grep_is_not_an_edit(self):
        arrow = "if total > limit and count >> 2: raise_widget_error()"
        write_log(self.proj / (SID + ".jsonl"), [
            call("g", "Bash", {"command": 'grep -n "%s" pkg/widgets.py' % arrow},
                 "2026-01-01T10:00:00Z"),
            call("w", "Bash", {"command": 'echo "%s" >> pkg/widgets.py' % arrow},
                 "2026-01-01T10:01:00Z"),
        ])
        self.assertEqual([r.tool_use_id for r in self.find(text=arrow)], ["w"])

    # --- whole_line: the needle is a full written line, not part of one ---

    def test_whole_line_flag(self):
        write_log(self.proj / (SID + ".jsonl"), [
            call("whole", "Write", {"file_path": "/d/pkg/widgets.py",
                                    "content": "a\n" + LINE + "\nb"}, "2026-01-01T10:00:00Z"),
            call("longer", "Edit", {"file_path": "/d/pkg/widgets.py", "old_string": "x",
                                    "new_string": LINE + "  # and a note"},
                 "2026-01-01T10:01:00Z"),
            call("multi", "MultiEdit", {"file_path": "/d/pkg/widgets.py", "edits": [
                {"old_string": "q", "new_string": "prefix " + NEEDLE},
                {"old_string": "r", "new_string": "\t" + NEEDLE + "\r\n"}]},
                 "2026-01-01T10:02:00Z"),
            call("heredoc", "Bash", {"command": "cat > pkg/widgets.py <<'EOF'\n%s\nEOF" % LINE},
                 "2026-01-01T10:03:00Z"),
            call("echo", "Bash", {"command": "echo '%s' >> pkg/widgets.py" % NEEDLE},
                 "2026-01-01T10:04:00Z"),
        ])
        got = {r.tool_use_id: r.whole_line for r in self.find()}
        self.assertEqual(got, {"whole": True, "longer": False, "multi": True,
                               "heredoc": True, "echo": False})

    # --- de-duplication and subagents -----------------------------------

    def test_dedupe_by_tool_use_id_keeps_earliest(self):
        rec = call("dup", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                   "2026-01-01T10:00:00Z")
        copy = call("dup", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                    "2026-01-05T10:00:00Z")
        write_log(self.proj / (SID2 + ".jsonl"), [copy])  # resumed copy, later time
        write_log(self.proj / (SID + ".jsonl"), [rec])
        recs = self.find()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].time, ts("2026-01-01T10:00:00Z"))
        self.assertTrue(recs[0].log_file.endswith(SID + ".jsonl"))

    def test_copied_call_credits_original_session(self):
        # same call (same id, same time) copied into two other logs, each copy
        # stamped with a sessionId that is not its own file's session
        orig, copy_a, copy_b = (SID3, SID, SID2)  # original sorts last by path
        inp = {"file_path": "/d/pkg/widgets.py", "content": LINE}
        t = "2026-01-01T10:00:00Z"
        p_orig = self.proj / (orig + ".jsonl")
        p_a = self.proj / (copy_a + ".jsonl")
        p_b = self.proj / copy_b / "subagents" / "agent-q1.jsonl"
        write_log(p_orig, [call("dup", "Write", inp, t, sid=orig)])
        write_log(p_a, [call("dup", "Write", inp, t, sid=copy_b)])
        write_log(p_b, [call("dup", "Write", inp, t, sid=copy_a, sidechain=True)])
        # copies look older on disk, so only the sessionId check can pick right
        os.utime(p_orig, (2_000_000_000, 2_000_000_000))
        os.utime(p_a, (1_000_000_000, 1_000_000_000))
        os.utime(p_b, (1_000_000_000, 1_000_000_000))
        recs = self.find()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].session_id, orig)
        self.assertEqual(Path(recs[0].log_file), p_orig)
        v = classify(recs, BlameInfo("/r", REL, 1, LINE, "c" * 40,
                                     ts("2026-01-02T00:00:00Z")), None)
        self.assertEqual(v.tier, "exact")

    def test_subagent_original_kept_over_copy_in_other_session_folder(self):
        inp = {"file_path": "/d/pkg/widgets.py", "content": LINE}
        t = "2026-01-01T10:00:00Z"
        p_copy = self.proj / SID / "subagents" / "agent-q2.jsonl"
        p_orig = self.proj / SID2 / "subagents" / "agent-q2.jsonl"
        write_log(p_copy, [call("dup", "Write", inp, t, sid=SID2, sidechain=True)])
        write_log(p_orig, [call("dup", "Write", inp, t, sid=SID2, sidechain=True)])
        os.utime(p_orig, (2_000_000_000, 2_000_000_000))
        os.utime(p_copy, (1_000_000_000, 1_000_000_000))
        recs = self.find()
        self.assertEqual(len(recs), 1)
        self.assertEqual(Path(recs[0].log_file), p_orig)

    def test_rewritten_copies_tie_break_on_file_age(self):
        # resumed chain: every copy rewritten to its own file's sessionId
        inp = {"file_path": "/d/pkg/widgets.py", "content": LINE}
        t = "2026-01-01T10:00:00Z"
        paths = {}
        for sid, mtime in ((SID, 1_500_000_000), (SID2, 1_000_000_000), (SID3, 1_800_000_000)):
            paths[sid] = self.proj / (sid + ".jsonl")
            write_log(paths[sid], [call("dup", "Write", inp, t, sid=sid)])
            os.utime(paths[sid], (mtime, mtime))
        recs = self.find()
        self.assertEqual([r.session_id for r in recs], [SID2])

    def test_subagent_worktree_path_and_parent_asked_by(self):
        write_log(self.proj / (SID + ".jsonl"), [
            user("build the widget module", "2026-01-01T09:00:00Z"),
            user("ignored, after the edit", "2026-01-01T12:00:00Z"),
        ])
        write_log(self.proj / SID / "subagents" / "agent-abc123.jsonl", [
            user("subagent prompt, not human", "2026-01-01T09:30:00Z", sidechain=True),
            call("sub1", "Write",
                 {"file_path": "C:\\work\\demo\\.claude\\worktrees\\agent-abc123\\pkg\\widgets.py",
                  "content": LINE}, "2026-01-01T10:00:00Z", sidechain=True),
        ])
        recs = self.find()
        self.assertEqual(len(recs), 1)
        r = recs[0]
        self.assertTrue(r.sidechain)
        self.assertEqual(r.target_path, "C:/work/demo/pkg/widgets.py")
        self.assertTrue(r.path_matches)
        self.assertIsNotNone(r.asked_by)
        self.assertEqual(r.asked_by.text, "build the widget module")
        self.assertEqual(r.asked_by.time, ts("2026-01-01T09:00:00Z"))

    def test_subagent_parent_log_in_other_directory(self):
        # subagent filed under one session dir, but its sessionId names another log
        write_log(self.proj / (SID2 + ".jsonl"),
                  [user("from the real parent", "2026-01-01T09:00:00Z", sid=SID2)])
        write_log(self.proj / SID / "subagents" / "agent-x.jsonl", [
            call("s", "Edit", {"file_path": "/d/pkg/widgets.py", "new_string": LINE},
                 "2026-01-01T10:00:00Z", sid=SID2, sidechain=True)])
        r = self.find()[0]
        self.assertEqual(r.session_id, SID2)
        self.assertEqual(r.asked_by.text, "from the real parent")

    # --- asked_by filtering ---------------------------------------------

    def test_asked_by_skips_non_human_messages(self):
        write_log(self.proj / (SID + ".jsonl"), [
            user("the real request", "2026-01-01T09:00:00Z"),
            user([{"type": "text", "text": "second real request"},
                  {"type": "image", "source": {}}], "2026-01-01T09:10:00Z"),
            tool_result("2026-01-01T09:20:00Z"),
            user("<command-name>/clear</command-name>", "2026-01-01T09:21:00Z"),
            user("<local-command-stdout>x</local-command-stdout>", "2026-01-01T09:22:00Z"),
            user("<system-reminder>be nice</system-reminder>", "2026-01-01T09:23:00Z"),
            user("Caveat: the messages below", "2026-01-01T09:24:00Z"),
            user("[Request interrupted by user]", "2026-01-01T09:25:00Z"),
            user("meta stuff", "2026-01-01T09:26:00Z", isMeta=True),
            user("copied, no time", None),
            call("t1", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                 "2026-01-01T10:00:00Z"),
        ])
        r = self.find()[0]
        self.assertEqual(r.asked_by.text, "second real request")
        self.assertEqual(r.asked_by.time, ts("2026-01-01T09:10:00Z"))

    def test_asked_by_none_when_no_human_message(self):
        write_log(self.proj / (SID + ".jsonl"), [
            call("t1", "Write", {"file_path": "/d/pkg/widgets.py", "content": LINE},
                 "2026-01-01T10:00:00Z"),
            user("too late", "2026-01-01T11:00:00Z"),
        ])
        self.assertIsNone(self.find()[0].asked_by)

    # --- path matching --------------------------------------------------

    def test_path_match_rules(self):
        write_log(self.proj / (SID + ".jsonl"), [
            call("exact", "Write", {"file_path": "pkg/widgets.py", "content": LINE},
                 "2026-01-01T10:00:00Z"),
            call("case", "Write", {"file_path": "C:/Work/PKG/Widgets.py", "content": LINE},
                 "2026-01-01T10:01:00Z"),
            call("partial", "Write", {"file_path": "/d/mypkg/widgets.py", "content": LINE},
                 "2026-01-01T10:02:00Z"),
        ])
        got = {r.tool_use_id: r.path_matches for r in self.find()}
        self.assertEqual(got, {"exact": True, "case": True, "partial": False})

    # --- earliest_log_time ---------------------------

    def test_earliest_log_time(self):
        write_log(self.proj / (SID + ".jsonl"), [
            user("hello", "2026-03-01T10:00:00.123Z"),
            {"type": "summary", "summary": "no time here"},
            user('text mentioning "timestamp":"2001-01-01T00:00:00Z" inline',
                 "2026-03-02T10:00:00Z"),
        ])
        write_log(self.proj / SID / "subagents" / "agent-q.jsonl", [
            user("sub", "2026-02-15T08:00:00Z", sidechain=True)])
        self.assertEqual(earliest_log_time(self.root), ts("2026-02-15T08:00:00Z"))


class DefaultRootTest(unittest.TestCase):
    """Where the logs are looked for when no folder is given."""

    def test_claude_config_dir_is_used_when_set(self):
        from unittest import mock
        from whowroteit.traces import _default_root
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp}):
                self.assertEqual(_default_root(None), Path(tmp) / "projects")
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(_default_root(None), Path.home() / ".claude" / "projects")
            # An explicit folder always wins.
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp}):
                self.assertEqual(_default_root(Path(tmp) / "x"), Path(tmp) / "x")


if __name__ == "__main__":
    unittest.main()
