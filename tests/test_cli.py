"""Tests for whowroteit.cli, with every other module replaced by fakes."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

from whowroteit import cli
from whowroteit.models import BlameInfo, EditRecord, Node, UserTurn, Verdict

T0 = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
SID = "11111111-2222-3333-4444-555555555555"

BLAME = BlameInfo(repo_root="/tmp/demo", rel_path="pkg/mod.py", line_no=7,
                  text="    value = compute_something(alpha, beta)",
                  commit="abcdef1234567890", commit_time=T0, summary="Add compute")
REC = EditRecord(time=T0 - timedelta(minutes=5), tool="Edit", session_id=SID,
                 tool_use_id="toolu_1", target_path="/tmp/demo/pkg/mod.py",
                 path_matches=True, sidechain=False, log_file="x.jsonl",
                 asked_by=UserTurn(time=T0 - timedelta(minutes=6), text="please add compute " * 20))
EXACT = Verdict(tier="exact", origin=REC, reasons=["one session wrote it with Edit"])
NONE = Verdict(tier="none", origin=None, reasons=["no AI edit wrote this exact line"])


class FakeClient:
    def __init__(self, ok=True):
        self.ok = ok
        self.asked = []

    def available(self):
        return self.ok

    def session_node(self, session_id):
        self.asked.append(session_id)
        return Node(id="node-42", kind="claude_code_session", name="Demo session", source_id=session_id)


class Patched(unittest.TestCase):
    def setUp(self):
        self.verdict = EXACT
        self.records = [REC]
        patches = [
            mock.patch.object(cli.gitline, "blame_line", lambda p, n: BLAME, create=True),
            mock.patch.object(cli.traces, "find_edits", lambda *a, **k: self.records, create=True),
            mock.patch.object(cli.traces, "earliest_log_time", lambda *a, **k: T0 - timedelta(days=99), create=True),
            mock.patch.object(cli.verdict, "classify", lambda r, b, e: self.verdict, create=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class ParseTargetTests(unittest.TestCase):
    def test_posix(self):
        self.assertEqual(cli.parse_target("src/a.py:12"), ("src/a.py", 12))

    def test_windows_drive(self):
        self.assertEqual(cli.parse_target("C:/x/y z/a.py:3"), ("C:/x/y z/a.py", 3))

    def test_bad(self):
        for bad in ("a.py", "a.py:", "a.py:x", "a.py:0", ":5"):
            with self.assertRaises(ValueError):
                cli.parse_target(bad)


class InvestigateTests(Patched):
    def test_with_nessie(self):
        client = FakeClient()
        res = cli.investigate("f", 7, nessie_client=client)
        self.assertEqual(res["verdict"].tier, "exact")
        self.assertEqual(res["session_node"].id, "node-42")
        self.assertEqual(client.asked, [SID])
        self.assertIsNone(res["earliest_log"])  # only looked up when no records

    def test_no_nessie_flag(self):
        client = FakeClient()
        res = cli.investigate("f", 7, use_nessie=False, nessie_client=client)
        self.assertIsNone(res["session_node"])
        self.assertEqual(client.asked, [])

    def test_nessie_unavailable(self):
        res = cli.investigate("f", 7, nessie_client=FakeClient(ok=False))
        self.assertIsNone(res["session_node"])
        self.assertEqual(res["nessie"], "unavailable")

    def test_nessie_raises(self):
        class Boom(FakeClient):
            def session_node(self, sid):
                raise RuntimeError("down")
        res = cli.investigate("f", 7, nessie_client=Boom())
        self.assertIsNone(res["session_node"])

    def test_none_tier_uses_earliest_log(self):
        self.records = []
        self.verdict = NONE
        client = FakeClient()
        res = cli.investigate("f", 7, nessie_client=client)
        self.assertIsNotNone(res["earliest_log"])
        self.assertEqual(client.asked, [])


class MainTests(Patched):
    def run_main(self, argv, client=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_nessie_client", lambda: client):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_text_output(self):
        code, out, _ = self.run_main(["pkg/mod.py:7"], client=FakeClient())
        self.assertEqual(code, 0)
        self.assertIn("abcdef1 ·", out)
        self.assertIn("Claude Code · Edit", out)
        self.assertIn("5m before the commit", out)
        self.assertIn("Demo session", out)
        self.assertIn("nessie cat node-42", out)
        self.assertIn("confidence  exact", out)
        asked = [l for l in out.splitlines() if l.startswith("asked by")][0]
        self.assertLess(len(asked), 160 + 40)

    def test_text_without_nessie(self):
        code, out, _ = self.run_main(["pkg/mod.py:7", "--no-nessie"])
        self.assertEqual(code, 0)
        self.assertNotIn("nessie cat", out)

    def test_missing_nessie_does_not_crash(self):
        code, out, _ = self.run_main(["pkg/mod.py:7"], client=None)
        self.assertEqual(code, 0)
        self.assertIn("not available", out)

    def test_json(self):
        code, out, _ = self.run_main(["pkg/mod.py:7", "--json", "--no-nessie"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"]["tier"], "exact")
        self.assertEqual(data["blame"]["commit_time"], "2030-01-02T03:04:05Z")
        self.assertEqual(data["verdict"]["origin"]["asked_by"]["time"], "2030-01-02T02:58:05Z")

    def test_none_tier_text(self):
        self.records = []
        self.verdict = NONE
        code, out, _ = self.run_main(["pkg/mod.py:7"], client=FakeClient())
        self.assertEqual(code, 0)
        self.assertIn("confidence  none", out)

    def test_value_error_exit_2(self):
        def boom(p, n):
            raise ValueError("not a git repo")
        with mock.patch.object(cli.gitline, "blame_line", boom, create=True):
            code, out, err = self.run_main(["pkg/mod.py:7"])
        self.assertEqual(code, 2)
        self.assertIn("not a git repo", err)

    def test_bad_target_exit_2(self):
        code, _, err = self.run_main(["nonsense"])
        self.assertEqual(code, 2)
        self.assertIn("<file>:<line>", err)


if __name__ == "__main__":
    unittest.main()
