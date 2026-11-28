"""Run whowroteit against known cases and report PASS/FAIL.

Usage: python eval/run_eval.py [cases.json]   (default: eval/cases.local.json)
Each case: {"id", "kind", "target": "<file>:<line>", "tier", optional "note",
and for tiers other than "none": "session" (id prefix), "tool", "time" (ISO,
UTC, compared to the second)}.

"kind" says what a case can prove (see eval/README.md):
  ai            an AI tool wrote the line; checks tier, session, tool and time
  human         a person wrote the line; checks the tool does not blame an AI
  logs_missing  the line predates the local logs; "none" means "no log", not "human"
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from whowroteit.cli import investigate, parse_target  # noqa: E402


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


KINDS = ("ai", "human", "logs_missing")


def kind_of(case: dict) -> str:
    """The case's kind; unlabeled "none" cases are not assumed to be human."""
    kind = case.get("kind")
    if kind in KINDS:
        return kind
    if kind is None and case.get("tier") != "none":
        return "ai"
    return "unlabeled"


def check(case: dict, result: dict) -> list:
    """Return a list of mismatch descriptions (empty means pass)."""
    v = result["verdict"]
    problems = []
    if v.tier != case["tier"]:
        problems.append(f"tier {v.tier} != {case['tier']}")
    o = v.origin
    if case["tier"] == "none":
        return problems
    if o is None:
        problems.append("no origin")
        return problems
    if "session" in case and not o.session_id.startswith(case["session"]):
        problems.append(f"session {o.session_id[:8]} != {case['session']}")
    if "tool" in case and o.tool != case["tool"]:
        problems.append(f"tool {o.tool} != {case['tool']}")
    if "time" in case:
        want = _parse_time(case["time"]).replace(microsecond=0)
        got = o.time.astimezone(timezone.utc).replace(microsecond=0)
        if want != got:
            problems.append(f"time {got.strftime('%Y-%m-%dT%H:%M:%SZ')} != {case['time']}")
    return problems


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    path = Path(argv[0]) if argv else ROOT / "eval" / "cases.local.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    passed = 0
    total_by_kind: Counter = Counter()
    passed_by_kind: Counter = Counter()
    for case in cases:
        kind = kind_of(case)
        start = time.perf_counter()
        try:
            file, line = parse_target(case["target"])
            result = investigate(file, line, use_nessie=False)
            problems = check(case, result)
        except Exception as e:  # report and keep going
            problems = [f"error: {type(e).__name__}: {e}"]
        secs = time.perf_counter() - start
        status = "PASS" if not problems else "FAIL"
        passed += not problems
        total_by_kind[kind] += 1
        passed_by_kind[kind] += not problems
        detail = "" if not problems else "  " + "; ".join(problems)
        print(f"{status}  #{case.get('id', '?'):<3} {kind:<12} {secs:6.2f}s  {case['tier']:<6}{detail}".rstrip())
    print(f"{passed}/{len(cases)} passed")
    for kind in (*KINDS, "unlabeled"):
        if total_by_kind[kind]:
            print(f"  {kind:<12} {passed_by_kind[kind]}/{total_by_kind[kind]}")
    if total_by_kind["logs_missing"]:
        print("  (logs_missing cases only show the tool says 'none' when no log exists;"
              " they are not evidence a person wrote the line)")
    return 0 if passed == len(cases) else 1

if __name__ == "__main__":
    sys.exit(main())
