"""Turn the evidence (AI edit records + git blame) into a confidence tier."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from .models import BlameInfo, EditRecord, Verdict

FILE_TOOLS = {"Edit", "Write", "MultiEdit"}
MIN_SPECIFIC_LEN = 20

# Lines so common that a text match says nothing about who wrote them.
COMMON_LINES = {
    "}", "{", "};", "});", ")", "]", "(", "[", "end", "fi", "done", "esac",
    "pass", "break", "continue", "return", "return;", "return none", "return true",
    "return false", "return null;", "return 0;", "return self", "return result",
    "else:", "else {", "} else {", "try:", "finally:", "except:", "except exception:",
    "import os", "import sys", "import re", "import json", "import time",
    "from __future__ import annotations", "if __name__ == \"__main__\":",
    "if __name__ == '__main__':", "main()", "...", "\"\"\"", "'''", "#", "//",
    "self", "none", "true", "false", "null", "default:", "</div>", "<div>",
}


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def _is_generic(text: str) -> bool:
    stripped = text.strip()
    return len(stripped) < MIN_SPECIFIC_LEN or stripped.lower() in COMMON_LINES


def _pick_origin(records: List[EditRecord]) -> EditRecord:
    matching = [r for r in records if r.path_matches]
    return (matching or records)[0]


def _dedupe(records: List[EditRecord]) -> List[EditRecord]:
    """Sort by time and drop copies of the same tool call (same tool_use_id)."""
    seen = set()
    out = []
    for r in sorted(records, key=lambda r: r.time):
        if r.tool_use_id:
            if r.tool_use_id in seen:
                continue
            seen.add(r.tool_use_id)
        out.append(r)
    return out


def _credit(ordered: List[EditRecord], rel_path: str) -> str:
    """Say which record is credited, matching what _pick_origin does."""
    n = len(ordered)
    edits = "edit" if n == 1 else "edits"
    if any(r.path_matches for r in ordered):
        return f"crediting the earliest of the {n} matching AI {edits} that wrote to {rel_path}"
    return f"crediting the earliest of the {n} matching AI {edits} (none wrote to {rel_path})"


def classify(records: List[EditRecord], blame: BlameInfo,
             earliest_log: Optional[datetime]) -> Verdict:
    """Decide how sure we are that an AI session wrote `blame.text`."""
    if not records:
        if earliest_log is not None and earliest_log > blame.commit_time:
            return Verdict("none", None, [
                f"Claude Code logs start on {earliest_log.date().isoformat()}, after this commit"
                f" ({blame.commit_time.date().isoformat()}), so the session may be gone"
            ])
        return Verdict("none", None, [
            "no AI edit wrote this exact line (a person or another tool may have)"
        ])

    ordered = _dedupe(records)
    origin = _pick_origin(ordered)
    first = ordered[0]
    sessions = {r.session_id for r in ordered}

    if _is_generic(blame.text):
        return Verdict("weak", origin, [
            "the line is too short or common to trust a text match",
            _credit(ordered, blame.rel_path),
        ])

    if (first.tool in FILE_TOOLS and first.path_matches and len(sessions) == 1
            and origin.whole_line):
        return Verdict("exact", origin, [
            f"{_article(first.tool)} {first.tool} call wrote this exact line into {blame.rel_path}",
            "only one session ever wrote it",
        ])

    reasons = []
    if first.tool not in FILE_TOOLS:
        reasons.append(f"first written by {_article(first.tool)} {first.tool} command, not a file edit")
    if not any(r.path_matches for r in ordered):
        reasons.append(f"the AI wrote it to a different path, not {blame.rel_path}")
    elif not first.path_matches:
        reasons.append(f"the earliest edit targeted a different path than {blame.rel_path}")
    if not origin.whole_line:
        reasons.append("the AI wrote a longer line; someone may have edited it since")
    if len(sessions) > 1:
        reasons.append(f"{len(sessions)} sessions wrote this line; {_credit(ordered, blame.rel_path)}")
    if not reasons:
        reasons.append("the text matches an AI edit, but not cleanly enough to be exact")
    return Verdict("strong", origin, reasons)
