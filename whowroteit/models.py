"""Shared data types: the contract every module builds against.

Rules for all modules:
- Python 3.9+, standard library only.
- All datetimes are timezone-aware UTC (datetime with tzinfo=timezone.utc).
- Functions return results; they don't print. Only cli.py prints.
- External processes (git, nessie) are called through an injectable
  `runner` so tests can replace them with fakes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass(frozen=True)
class BlameInfo:
    """Where a line came from in git. Produced by gitline.blame_line."""
    repo_root: str            # absolute path of the git work tree
    rel_path: str             # path of the file relative to repo_root, forward slashes
    line_no: int              # 1-based line number asked about
    text: str                 # the line's content, without the trailing newline
    commit: Optional[str]     # full sha, or None if the line is not committed yet
    commit_time: datetime     # committer time (UTC); "now" if not committed
    summary: str = ""         # commit subject line ("" if not committed)


@dataclass(frozen=True)
class UserTurn:
    """The human message that preceded an edit in the same session."""
    time: datetime
    text: str


@dataclass(frozen=True)
class EditRecord:
    """One AI tool call whose input contained the line's text. Produced by traces."""
    time: datetime            # when the tool call was made (UTC)
    tool: str                 # "Edit", "Write", "MultiEdit", "Bash", ...
    session_id: str           # Claude Code session UUID (also Nessie's sourceId)
    tool_use_id: str          # unique id of the tool call (used to de-duplicate copies)
    target_path: Optional[str]  # file_path from the tool input, normalised (see traces); None for Bash
    path_matches: bool        # target_path refers to the blamed file (worktree prefixes stripped)
    sidechain: bool           # True if made inside a subagent
    log_file: str             # the .jsonl file the record was read from
    asked_by: Optional[UserTurn] = None  # latest real human message in that session before `time`
    whole_line: bool = True   # some written line, stripped, equals the needle (not just contains it)


@dataclass(frozen=True)
class Verdict:
    """How sure we are, and why. Produced by verdict.classify."""
    tier: str                 # "exact" | "strong" | "weak" | "none"
    origin: Optional[EditRecord]  # the record we credit (earliest qualifying), None if tier == "none"
    reasons: List[str] = field(default_factory=list)  # short plain-English reasons, shown to the user


@dataclass(frozen=True)
class Node:
    """A Nessie node, as returned by `nessie ls --json`."""
    id: str
    kind: str
    name: str
    source_id: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
