"""Ask git where a single line came from (git blame, porcelain format)."""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone

from .models import BlameInfo

_ZERO_SHA = "0" * 40


def _decode(data) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _relative_to(path: str, root: str):
    """`path` relative to `root` with forward slashes, or None if it is outside
    (including a different drive on Windows)."""
    try:
        rel = os.path.relpath(path, root).replace("\\", "/")
    except ValueError:
        return None
    if rel == ".." or rel.startswith("../"):
        return None
    return rel


def _run(runner, args, cwd):
    proc = runner(args, cwd=cwd, capture_output=True)
    return proc.returncode, _decode(proc.stdout), _decode(proc.stderr)


def _read_line(path: str, line_no: int) -> str:
    with open(path, "rb") as fh:
        lines = fh.read().decode("utf-8", errors="replace").splitlines()
    if line_no > len(lines):
        raise ValueError(f"line {line_no} is out of range: {path} has {len(lines)} lines")
    return lines[line_no - 1]


def blame_line(path: str, line_no: int, runner=subprocess.run) -> BlameInfo:
    """Return git's record of who last changed line `line_no` (1-based) of `path`."""
    if not isinstance(line_no, int) or line_no < 1:
        raise ValueError(f"line number must be 1 or more, got {line_no!r}")
    abspath = os.path.abspath(path)
    if not os.path.isfile(abspath):
        raise ValueError(f"file not found: {path}")
    directory = os.path.dirname(abspath)

    code, out, _err = _run(runner, ["git", "-C", directory, "rev-parse", "--show-toplevel"], directory)
    root = out.strip()
    if code != 0 or not root:
        raise ValueError(f"not inside a git repository: {path}")
    root = os.path.normpath(root)
    rel_path = _relative_to(abspath, root)
    if rel_path is None:
        # The same folder can be spelled two ways: a symlink (macOS /var is
        # /private/var) or a Windows 8.3 short name (RUNNER~1). Compare the
        # fully resolved spellings before giving up.
        rel_path = _relative_to(os.path.realpath(abspath), os.path.realpath(root))
    if rel_path is None:
        raise ValueError(f"file is outside the git work tree {root}: {path}")

    code, out, err = _run(
        runner,
        ["git", "-C", root, "blame", "--porcelain", "-L", f"{line_no},{line_no}", "--", rel_path],
        root,
    )
    now = datetime.now(timezone.utc)
    if code != 0:
        low = err.lower()
        if "has only" in low or "invalid line" in low:
            raise ValueError(f"line {line_no} is out of range for {path}: {err.strip()}")
        if "no such path" in low:
            # Untracked file: every line is uncommitted.
            text = _read_line(abspath, line_no)
            return BlameInfo(root, rel_path, line_no, text, None, now, "")
        raise ValueError(f"git blame failed for {path}: {err.strip() or 'unknown error'}")

    sha = None
    commit_time = None
    summary = ""
    text = None
    for raw in out.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        if line.startswith("\t"):
            text = line[1:]
            break
        if sha is None:
            sha = line.split(" ", 1)[0]
        elif line.startswith("committer-time "):
            commit_time = datetime.fromtimestamp(int(line.split(" ", 1)[1]), timezone.utc)
        elif line.startswith("summary "):
            summary = line[len("summary "):]
    if sha is None or text is None:
        raise ValueError(f"line {line_no} is out of range for {path} (git blame returned nothing)")

    if sha == _ZERO_SHA:
        return BlameInfo(root, rel_path, line_no, text, None, now, "")
    if commit_time is None:
        raise ValueError(f"could not read the commit time from git blame for {path}")
    return BlameInfo(root, rel_path, line_no, text, sha, commit_time, summary)
