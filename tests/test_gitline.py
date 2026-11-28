import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from whowroteit.gitline import blame_line

GIT_ID = ["-c", "user.name=Test User", "-c", "user.email=test@example.invalid",
          "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]


def git(cwd, *args, env=None):
    subprocess.run(["git", *GIT_ID, *args], cwd=cwd, check=True,
                   capture_output=True, env=env)


class RealRepoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="wwi blame ")  # space in path on purpose
        cls.repo = os.path.join(cls.tmp, "my repo")
        os.makedirs(os.path.join(cls.repo, "sub dir"))
        git(cls.repo, "init", "-q")
        cls.file = os.path.join(cls.repo, "sub dir", "code file.py")
        with open(cls.file, "wb") as fh:
            fh.write(b"first line\r\n    value = compute_something(x)\r\nthird\r\n")
        git(cls.repo, "add", "-A")
        env = dict(os.environ,
                   GIT_AUTHOR_DATE="2024-03-05T10:00:00+05:30",
                   GIT_COMMITTER_DATE="2024-03-05T10:00:00+05:30")
        git(cls.repo, "commit", "-q", "-m", "Add sample file", env=env)
        # an uncommitted change on top
        with open(cls.file, "ab") as fh:
            fh.write(b"fourth not committed\r\n")
        cls.untracked = os.path.join(cls.repo, "new.py")
        with open(cls.untracked, "w") as fh:
            fh.write("a\nb\n")

    @classmethod
    def tearDownClass(cls):
        def onerr(func, path, _exc):
            os.chmod(path, 0o700)
            func(path)
        shutil.rmtree(cls.tmp, onerror=onerr)

    def test_committed_line(self):
        b = blame_line(self.file, 2)
        self.assertEqual(b.text, "    value = compute_something(x)")
        self.assertEqual(len(b.commit), 40)
        self.assertEqual(b.commit_time, datetime(2024, 3, 5, 4, 30, tzinfo=timezone.utc))
        self.assertEqual(b.summary, "Add sample file")
        self.assertEqual(b.rel_path, "sub dir/code file.py")
        self.assertEqual(os.path.normcase(os.path.normpath(b.repo_root)),
                         os.path.normcase(os.path.realpath(self.repo)))
        self.assertEqual(b.line_no, 2)

    def test_uncommitted_line(self):
        before = datetime.now(timezone.utc)
        b = blame_line(self.file, 4)
        self.assertIsNone(b.commit)
        self.assertEqual(b.text, "fourth not committed")
        self.assertGreaterEqual(b.commit_time, before)
        self.assertEqual(b.summary, "")

    def test_untracked_file(self):
        b = blame_line(self.untracked, 2)
        self.assertIsNone(b.commit)
        self.assertEqual(b.text, "b")

    def test_line_out_of_range(self):
        with self.assertRaisesRegex(ValueError, "out of range"):
            blame_line(self.file, 99)
        with self.assertRaises(ValueError):
            blame_line(self.file, 0)

    def test_file_not_found(self):
        with self.assertRaisesRegex(ValueError, "file not found"):
            blame_line(os.path.join(self.repo, "missing.py"), 1)

    def test_not_a_repo(self):
        outside = tempfile.mkdtemp(prefix="wwi norepo ")
        try:
            path = os.path.join(outside, "x.py")
            with open(path, "w") as fh:
                fh.write("x\n")
            fake_fail = lambda args, **kw: SimpleNamespace(
                returncode=128, stdout=b"", stderr=b"fatal: not a git repository")
            with self.assertRaisesRegex(ValueError, "not inside a git repository"):
                blame_line(path, 1, runner=fake_fail)
        finally:
            shutil.rmtree(outside)


class FakeRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "f.py")
        with open(self.path, "w") as fh:
            fh.write("x\n")
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def runner(self, blame_out=b"", blame_code=0, blame_err=b""):
        def run(args, **kw):
            self.calls.append(args)
            if "rev-parse" in args:
                return SimpleNamespace(returncode=0, stdout=(self.tmp + "\n").encode(), stderr=b"")
            return SimpleNamespace(returncode=blame_code, stdout=blame_out, stderr=blame_err)
        return run

    def test_parses_porcelain_with_crlf(self):
        sha = "a" * 40
        out = (f"{sha} 3 3 1\r\nauthor Someone\r\ncommitter-time 1700000000\r\n"
               f"committer-tz -0800\r\nsummary Fix the thing\r\nfilename f.py\r\n"
               f"\t  return value  \r\n").encode()
        b = blame_line(self.path, 3, runner=self.runner(out))
        self.assertEqual(b.commit, sha)
        self.assertEqual(b.commit_time, datetime.fromtimestamp(1700000000, timezone.utc))
        self.assertEqual(b.summary, "Fix the thing")
        self.assertEqual(b.text, "  return value  ")
        self.assertEqual(b.rel_path, "f.py")
        self.assertIn("-L", self.calls[1])
        self.assertIn("3,3", self.calls[1])

    def test_out_of_range_from_git(self):
        r = self.runner(blame_code=128, blame_err=b"fatal: file f.py has only 1 lines\n")
        with self.assertRaisesRegex(ValueError, "out of range"):
            blame_line(self.path, 5, runner=r)

    def test_other_git_error(self):
        r = self.runner(blame_code=1, blame_err=b"fatal: something odd\n")
        with self.assertRaisesRegex(ValueError, "git blame failed"):
            blame_line(self.path, 1, runner=r)

    def test_empty_output(self):
        with self.assertRaises(ValueError):
            blame_line(self.path, 1, runner=self.runner(b""))

    def test_zero_sha_is_uncommitted(self):
        out = ("0" * 40 + " 1 1 1\nsummary Version of f.py\n\tx\n").encode()
        b = blame_line(self.path, 1, runner=self.runner(out))
        self.assertIsNone(b.commit)
        self.assertEqual(b.summary, "")


if __name__ == "__main__":
    unittest.main()
