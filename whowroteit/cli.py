"""Command line: whowroteit <file>:<line>."""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import gitline, traces, verdict

try:
    from . import __version__ as _VERSION
except Exception:  # pragma: no cover
    _VERSION = "0.1.0"

ASK_LIMIT = 160


def parse_target(target: str):
    """Split '<file>:<line>' (Windows drive letters allowed) into (path, line_no)."""
    path, sep, line = target.rpartition(":")
    if not sep or not path or not line:
        raise ValueError(f"expected <file>:<line>, got {target!r}")
    try:
        line_no = int(line)
    except ValueError:
        raise ValueError(f"line number must be an integer, got {line!r}") from None
    if line_no < 1:
        raise ValueError(f"line number must be 1 or more, got {line_no}")
    return path, line_no


def _nessie_client():
    try:
        from . import nessie
        return nessie.NessieClient()
    except Exception:
        return None


def investigate(path, line_no, use_nessie=True, logs_root=None,
                nessie_client=None) -> dict:
    logs = Path(logs_root) if logs_root else None
    blame = gitline.blame_line(path, line_no)
    records = traces.find_edits(blame.text, blame.rel_path, blame.commit_time, logs_root=logs)
    earliest = None if records else traces.earliest_log_time(logs_root=logs)
    v = verdict.classify(records, blame, earliest)
    result = {"blame": blame, "records": records, "earliest_log": earliest,
              "verdict": v, "session_node": None,
              "nessie": "off" if not use_nessie else "unavailable"}
    origin = v.origin
    if not use_nessie or origin is None:
        return result
    client = nessie_client if nessie_client is not None else _nessie_client()
    try:
        ok = client is not None and client.available()
    except Exception:
        ok = False
    if not ok:
        return result
    result["nessie"] = "on"
    try:
        result["session_node"] = client.session_node(origin.session_id)
    except Exception:
        result["session_node"] = None
    return result


# ---------- output ----------

def _iso(dt: datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.replace(tzinfo=None).isoformat() + "Z"


def _jsonable(obj):
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, datetime):
        return _iso(obj)
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


def to_json(result: dict) -> str:
    return json.dumps(_jsonable(result), indent=2, ensure_ascii=False)


def _t(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _gap(seconds: float) -> str:
    s = int(abs(seconds))
    if s < 60:
        txt = f"{s}s"
    elif s < 3600:
        txt = f"{s // 60}m"
    elif s < 86400:
        txt = f"{s // 3600}h {s % 3600 // 60}m"
    else:
        txt = f"{s // 86400}d {s % 86400 // 3600}h"
    return txt


def _trim(text: str, limit: int = ASK_LIMIT) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def format_text(result: dict) -> str:
    b = result["blame"]
    v = result["verdict"]
    o = v.origin
    out = [f"line     {b.rel_path}:{b.line_no}",
           f"code     {b.text.strip()}"]
    if b.commit:
        out.append(f"commit   {b.commit[:7]} · {_t(b.commit_time)} · {b.summary}")
    else:
        out.append("commit   (not committed yet)")
    if o is None:
        out.append("written by  no AI session found")
    else:
        who = "Claude Code subagent" if o.sidechain else "Claude Code"
        line = f"written by  {who} · {o.tool} · {_t(o.time)}"
        if b.commit:
            line += f" · {_gap((b.commit_time - o.time).total_seconds())} before the commit"
        out.append(line)
        node = result.get("session_node")
        sess = f"session  {o.session_id}"
        if node is not None and getattr(node, "name", None):
            sess += f" · {node.name}"
        out.append(sess)
        if o.asked_by is not None:
            out.append(f"asked by  \"{_trim(o.asked_by.text)}\" ({_t(o.asked_by.time)})")
    out.append(f"confidence  {v.tier}")
    for r in v.reasons:
        out.append(f"  - {r}")
    node = result.get("session_node")
    if node is not None:
        out.append(f"read it  nessie cat {node.id}")
    elif o is not None and result.get("nessie") == "unavailable":
        out.append("nessie   not available (install it to see the conversation)")
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="whowroteit",
                                description="Which AI coding session wrote this line?")
    p.add_argument("target", help="<file>:<line>")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--no-nessie", action="store_true", help="don't call Nessie")
    p.add_argument("--logs", metavar="DIR", help="Claude Code logs dir (default $CLAUDE_CONFIG_DIR/projects, "
                        "else ~/.claude/projects)")
    p.add_argument("--version", action="version", version=f"whowroteit {_VERSION}")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        path, line_no = parse_target(args.target)
        result = investigate(path, line_no, use_nessie=not args.no_nessie,
                             logs_root=args.logs)
    except ValueError as e:
        print(f"whowroteit: {e}", file=sys.stderr)
        return 2
    text = to_json(result) if args.json else format_text(result)
    # Windows pipes default to the ANSI code page; always emit UTF-8.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
