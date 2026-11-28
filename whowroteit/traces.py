"""Find AI tool calls in Claude Code logs that wrote a given line.

Claude Code keeps one JSON-lines log per session under
``~/.claude/projects/<project>/<session>.jsonl`` and one per subagent under
``<project>/<session>/subagents/agent-*.jsonl``. Each line is one record.
Tool calls are ``tool_use`` blocks inside ``message.content`` of assistant
records.

The logs are large (hundreds of MB), so the scan is two-staged: every file is
read as bytes and skipped unless it contains the needle in its JSON-escaped
form; only lines of surviving files that also mention ``"tool_use"`` are parsed.
"""
from __future__ import annotations

import json
import os
import re
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from .models import EditRecord, UserTurn

__all__ = ["find_edits", "earliest_log_time"]

_SKIP_PREFIXES = (
    "<command-",
    "<local-command",
    "<system-reminder>",
    "Caveat:",
    "[Request interrupted",
    "<task-notification",
)
_WORKTREE_RE = re.compile(r"/\.claude/worktrees/[^/]+/", re.IGNORECASE)
_TIMESTAMP_RE = re.compile(rb'"timestamp"\s*:\s*"([^"\\]{10,40})"')
_FRACTION_RE = re.compile(r"\.(\d+)")


def _default_root(logs_root: Optional[Path]) -> Path:
    """The logs folder: ``logs_root`` if given, else ``$CLAUDE_CONFIG_DIR/projects``
    when that variable is set (Claude Code's own setting), else ``~/.claude/projects``."""
    if logs_root is not None:
        return Path(logs_root)
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if config_dir:
        return Path(os.path.expanduser(config_dir)) / "projects"
    return Path.home() / ".claude" / "projects"


def _iter_logs(root: Path) -> Iterator[Path]:
    if not root.is_dir():
        return iter(())
    return root.rglob("*.jsonl")


def _parse_time(value: object) -> Optional[datetime]:
    """Parse an ISO timestamp such as ``2026-01-02T03:04:05.678Z`` to aware UTC."""
    if not isinstance(value, str) or not value:
        return None
    s = value.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    # Python 3.9's fromisoformat only accepts 3 or 6 fractional digits.
    s = _FRACTION_RE.sub(lambda m: "." + (m.group(1) + "000000")[:6], s, count=1)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalise_path(path: str) -> str:
    p = path.replace("\\", "/")
    return _WORKTREE_RE.sub("/", p)


def _path_matches(target: str, rel_path: str) -> bool:
    rel = rel_path.replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    rel = rel.lstrip("/").lower()
    if not rel:
        return False
    t = target.lower()
    return t == rel or t.endswith("/" + rel)


# Redirects that write nothing to a file (stderr merges, discarding output).
_HARMLESS_REDIRECT_RE = re.compile(
    r"\d*>>?\s*&\s*\d"                                 # 2>&1, >&2, 1>&2
    r"|&?\d*>>?\s*(?:/dev/null|\$null|nul)(?![\w./\\-])",  # >/dev/null, 2>$null, > NUL
    re.IGNORECASE)
# '>' that is code, not a redirect: ->, =>, >=, <>.
_NOT_REDIRECT_RE = re.compile(r"->|=>|>=|<>")
_WRITE_MARKER_RE = re.compile(
    r"<<"                                              # heredoc
    r"|\btee\b"
    r"|\bsed\b[^|;&\n]*?\s-(?:[a-zA-Z]*i|-in-place)"   # sed -i
    r"|\b(?:Set-Content|Add-Content|Out-File|New-Item|Copy-Item|Move-Item)\b"
    r"|(?<![\w-])(?:cp|mv)\s"
    r"|\.write_(?:text|bytes)\(",
    re.IGNORECASE)
_PY_OPEN_RE = re.compile(r"open\(")
_PY_WRITE_MODE_RE = re.compile(r"""(['"])[wa][bt+]?\1""")


def _command_writes(command: str, needle: str) -> bool:
    """True if a shell command writes a file, ignoring the needle's own text."""
    rest = command.replace(needle, "")
    if _WRITE_MARKER_RE.search(rest):
        return True
    if _PY_OPEN_RE.search(rest) and _PY_WRITE_MODE_RE.search(rest):
        return True
    rest = _HARMLESS_REDIRECT_RE.sub(" ", rest)
    rest = _NOT_REDIRECT_RE.sub(" ", rest)
    return ">" in rest


def _written_texts(inp: object, needle: str) -> List[str]:
    """Texts in a tool input that wrote the needle (empty if none did)."""
    if not isinstance(inp, dict):
        return []
    out = []
    for key in ("new_string", "content"):
        val = inp.get(key)
        if isinstance(val, str) and needle in val:
            out.append(val)
    edits = inp.get("edits")
    if isinstance(edits, list):
        for e in edits:
            if isinstance(e, dict):
                val = e.get("new_string")
                if isinstance(val, str) and needle in val:
                    out.append(val)
    cmd = inp.get("command")
    if isinstance(cmd, str) and needle in cmd and _command_writes(cmd, needle):
        out.append(cmd)
    return out


def _has_whole_line(texts: Iterable[str], needle: str) -> bool:
    return any(line.strip() == needle for t in texts for line in t.splitlines())


def _needle_variants(needle: str) -> List[bytes]:
    out = []
    for ascii_only in (True, False):
        b = json.dumps(needle, ensure_ascii=ascii_only)[1:-1].encode("utf-8")
        if b not in out:
            out.append(b)
    return out


def _file_owner(path: Path) -> str:
    """The session a log file belongs to: its stem, or for
    ``<session>/subagents/agent-*.jsonl`` the session folder's name."""
    if path.parent.name == "subagents":
        return path.parent.parent.name
    return path.stem


def _human_text(record: dict) -> Optional[str]:
    """Return the text a human typed in this record, or None if it isn't one."""
    if record.get("type") != "user" or record.get("isSidechain"):
        return None
    if record.get("isMeta") or record.get("isCompactSummary"):
        return None
    msg = record.get("message")
    if not isinstance(msg, dict):
        return None
    content = msg.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                return None
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
        if not parts:
            return None
        text = "\n".join(parts)
    else:
        return None
    stripped = text.lstrip()
    if not stripped or stripped.startswith(_SKIP_PREFIXES):
        return None
    return text


def _session_logs(root: Path, session_id: str, near: Optional[Path] = None) -> List[Path]:
    """Main (non-subagent) log files named ``<session_id>.jsonl``."""
    name = session_id + ".jsonl"
    if near is not None:
        # A subagent log lives at <project>/<session>/subagents/agent-*.jsonl.
        for d in (near.parent, near.parent.parent.parent):
            cand = d / name
            if cand.is_file():
                return [cand]
    found = [p for p in root.glob("*/" + name) if p.is_file()]
    if not found:
        found = [p for p in root.rglob(name) if p.is_file() and "subagents" not in p.parts]
    return sorted(found)


def _human_turns(paths: Iterable[Path]) -> List[Tuple[datetime, str]]:
    turns: Dict[Tuple[datetime, str], None] = {}
    for path in paths:
        try:
            fh = open(path, "rb")
        except OSError:
            continue
        with fh:
            for raw in fh:
                if b'"user"' not in raw:
                    continue
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                text = _human_text(rec)
                if text is None:
                    continue
                t = _parse_time(rec.get("timestamp"))
                if t is None:
                    continue
                turns[(t, text)] = None
    return sorted(turns, key=lambda x: x[0])


def find_edits(text: str, rel_path: str, before: datetime,
               logs_root: Optional[Path] = None) -> List[EditRecord]:
    """Tool calls whose input contained ``text`` (stripped), made at or before ``before``."""
    needle = text.strip()
    if not needle:
        return []
    root = _default_root(logs_root)
    before = _as_utc(before)
    variants = _needle_variants(needle)

    best: Dict[str, dict] = {}
    for path in _iter_logs(root):
        try:
            data = path.read_bytes()
            mtime = path.stat().st_mtime
        except OSError:
            continue
        owner = _file_owner(path)
        if not any(v in data for v in variants):
            continue
        for raw in data.split(b"\n"):
            if b'"tool_use"' not in raw or not any(v in raw for v in variants):
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            t = _parse_time(rec.get("timestamp"))
            if t is None or t > before:
                continue
            msg = rec.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                inp = block.get("input")
                texts = _written_texts(inp, needle)
                if not texts:
                    continue
                tid = str(block.get("id") or "")
                key = tid or "%s:%s:%s" % (path, rec.get("uuid"), len(best))
                sid = str(rec.get("sessionId") or "")
                # Copies of a call share its id. Keep the original: the copy
                # whose sessionId names its own file, then earliest time, then
                # the oldest file on disk, then path (for a stable answer).
                rank = (sid != owner, t, mtime, str(path))
                prev = best.get(key)
                if prev is not None and prev["rank"] <= rank:
                    continue
                best[key] = {
                    "rank": rank,
                    "time": t,
                    "tool": str(block.get("name") or ""),
                    "session_id": sid,
                    "tool_use_id": tid,
                    "input": inp,
                    "whole_line": _has_whole_line(texts, needle),
                    "sidechain": bool(rec.get("isSidechain")),
                    "log_file": path,
                }

    turn_cache: Dict[str, List[Tuple[datetime, str]]] = {}
    records: List[EditRecord] = []
    for item in sorted(best.values(), key=lambda d: d["time"]):
        tool = item["tool"]
        inp = item["input"]
        target: Optional[str] = None
        matches = False
        fp = inp.get("file_path") if isinstance(inp, dict) else None
        if tool != "Bash" and isinstance(fp, str) and fp:
            target = _normalise_path(fp)
            matches = _path_matches(target, rel_path)

        sid = item["session_id"]
        asked: Optional[UserTurn] = None
        if sid:
            if sid not in turn_cache:
                turn_cache[sid] = _human_turns(_session_logs(root, sid, near=item["log_file"]))
            turns = turn_cache[sid]
            i = bisect_right([tt for tt, _ in turns], item["time"])
            if i:
                asked = UserTurn(time=turns[i - 1][0], text=turns[i - 1][1])

        records.append(EditRecord(
            time=item["time"],
            tool=tool,
            session_id=sid,
            tool_use_id=item["tool_use_id"],
            target_path=target,
            path_matches=matches,
            sidechain=item["sidechain"],
            log_file=str(item["log_file"]),
            asked_by=asked,
            whole_line=item["whole_line"],
        ))
    return records


def earliest_log_time(logs_root: Optional[Path] = None) -> Optional[datetime]:
    """The earliest record ``timestamp`` found in any log, or None if there are none."""
    root = _default_root(logs_root)
    earliest: Optional[datetime] = None
    for path in _iter_logs(root):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        # ISO strings with the same zone marker sort lexically; parse candidates only.
        stamps = set(_TIMESTAMP_RE.findall(data))
        for s in sorted(stamps)[:3] + [s for s in stamps if not s.endswith(b"Z")]:
            t = _parse_time(s.decode("ascii", "replace"))
            if t is not None and (earliest is None or t < earliest):
                earliest = t
    return earliest

