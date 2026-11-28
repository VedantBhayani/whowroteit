import json
import subprocess
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from whowroteit.nessie import NessieClient, parse_time


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def node(id, kind, name="n", source=None, updated="2030-01-10 12:00:00.000",
         container=False):
    return {"id": id, "kind": kind, "name": name, "sourceId": source,
            "createdAt": updated, "updatedAt": updated, "isContainer": container}


ROOTS = {"nodes": [
    node("folder-1", "nessie_folder", "Nessie Contexts", updated=""),
    node("root-cc", "integration_root", "Claude Code - Claude Code on box", container=True),
    node("root-gpt", "integration_root", "ChatGPT - someone at example", container=True),
    node("root-cai", "integration_root", "Claude - someone at example", container=True),
    node("root-oc", "integration_root", "OpenCode - OpenCode on box", container=True),
], "total": 5, "hasMore": False}


class FakeRunner:
    """Answers nessie commands from a dict of argv-tuple -> (returncode, stdout)."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((tuple(argv), kw))
        key = tuple(argv[1:])
        if key not in self.responses:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"unknown")
        code, out = self.responses[key]
        if isinstance(out, (dict, list)):
            out = json.dumps(out)
        return SimpleNamespace(returncode=code, stdout=out.encode("utf-8"), stderr=b"")


def page(nodes, more=False):
    return {"nodes": nodes, "total": len(nodes), "hasMore": more}


def ls(parent, offset=0):
    return ("ls", parent, "--json", "--limit", "500", "--offset", str(offset))


class ParseTimeTest(unittest.TestCase):
    def test_nessie_format_is_utc(self):
        self.assertEqual(parse_time("2030-01-02 03:04:05.678"),
                         utc(2030, 1, 2, 3, 4, 5, 678000))

    def test_empty_and_bad(self):
        self.assertIsNone(parse_time(""))
        self.assertIsNone(parse_time(None))
        self.assertIsNone(parse_time("not a date"))


class ClientTest(unittest.TestCase):
    def make(self, extra=None):
        responses = {("ls", "--json"): (0, ROOTS)}
        responses.update(extra or {})
        runner = FakeRunner(responses)
        return NessieClient(runner=runner), runner

    def test_every_call_sets_no_color(self):
        client, runner = self.make({("status",): (0, "ok")})
        self.assertTrue(client.available())
        for _, kw in runner.calls:
            self.assertEqual(kw["env"]["NO_COLOR"], "1")

    def test_available_false_on_failure(self):
        client, _ = self.make({("status",): (2, "")})
        self.assertFalse(client.available())

    def test_missing_executable_returns_safe_values(self):
        def runner(argv, **kw):
            raise FileNotFoundError(argv[0])
        client = NessieClient(runner=runner)
        self.assertFalse(client.available())
        self.assertIsNone(client.session_node("s-1"))

    def test_timeout_is_handled(self):
        def runner(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 1)
        client = NessieClient(runner=runner)
        self.assertFalse(client.available())
        self.assertIsNone(client.session_node("s-1"))

    def test_session_node_pages_and_caches(self):
        client, runner = self.make({
            ls("root-cc", 0): (0, page([node("n-1", "claude_code_session", "first", "s-1")], more=True)),
            ls("root-cc", 1): (0, page([node("n-2", "claude_code_session", "second", "s-2")])),
        })
        found = client.session_node("s-2")
        self.assertEqual(found.id, "n-2")
        self.assertEqual(found.name, "second")
        self.assertEqual(found.updated_at, utc(2030, 1, 10, 12))
        before = len(runner.calls)
        self.assertEqual(client.session_node("s-1").id, "n-1")
        self.assertIsNone(client.session_node("s-missing"))
        self.assertEqual(len(runner.calls), before)  # listing cached

    def test_session_node_bad_json(self):
        client, _ = self.make({ls("root-cc"): (0, "not json")})
        self.assertIsNone(client.session_node("s-1"))

    def test_session_node_only_lists_claude_code_root(self):
        client, runner = self.make()
        client.session_node("s-1")
        touched = {c[0][2] for c in runner.calls if c[0][1] == "ls" and len(c[0]) > 3}
        self.assertEqual(touched, {"root-cc"})

    def test_never_runs_feedback_or_writes(self):
        client, runner = self.make({("status",): (0, "ok")})
        client.available()
        client.session_node("s")
        for argv, _ in runner.calls:
            self.assertIn(argv[1], ("status", "ls"))


if __name__ == "__main__":
    unittest.main()
