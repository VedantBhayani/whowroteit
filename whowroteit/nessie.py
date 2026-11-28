"""Read-only access to the Nessie CLI.

Every call goes through an injectable `runner` (default `subprocess.run`) so tests
can use a fake. Commands always run with NO_COLOR=1 and strictly one at a time.
Only read commands are used: `status`, `ls`. Failures never raise; they
return None / [] / "".
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from datetime import datetime, timezone
from typing import Dict, List, Optional

from .models import Node

# Nessie's local search does not support concurrent requests: serialise every call.
_LOCK = threading.Lock()

PAGE_SIZE = 500
_TIMEOUT = 180


def parse_time(value) -> Optional[datetime]:
    """Parse Nessie's `YYYY-MM-DD HH:MM:SS.fff` (UTC, no zone) into aware UTC."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip().replace("T", " ")
    if text.endswith("Z"):
        text = text[:-1]
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return dt.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_node(raw: dict) -> Optional[Node]:
    if not isinstance(raw, dict) or not raw.get("id"):
        return None
    return Node(
        id=str(raw["id"]),
        kind=str(raw.get("kind") or ""),
        name=str(raw.get("name") or ""),
        source_id=raw.get("sourceId") or None,
        created_at=parse_time(raw.get("createdAt")),
        updated_at=parse_time(raw.get("updatedAt")),
    )


class NessieClient:
    def __init__(self, runner=subprocess.run, exe: str = "nessie"):
        self.runner = runner
        self.exe = exe
        self._roots: Optional[List[dict]] = None
        self._children: Dict[str, List[dict]] = {}
        self._sessions: Optional[Dict[str, Node]] = None

    # -- low level -------------------------------------------------------
    def _run(self, *args: str) -> Optional[str]:
        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        try:
            with _LOCK:
                proc = self.runner([self.exe, *args], capture_output=True,
                                   env=env, timeout=_TIMEOUT)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        if getattr(proc, "returncode", 1) != 0:
            return None
        out = getattr(proc, "stdout", None)
        if out is None:
            return None
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        return out

    def _json(self, *args: str) -> Optional[dict]:
        out = self._run(*args)
        if out is None:
            return None
        try:
            data = json.loads(out)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _list_roots(self) -> List[dict]:
        if self._roots is None:
            data = self._json("ls", "--json")
            nodes = (data or {}).get("nodes") or []
            self._roots = [n for n in nodes
                           if isinstance(n, dict) and n.get("kind") == "integration_root"]
        return self._roots

    def _list_children(self, parent_id: str) -> List[dict]:
        if parent_id in self._children:
            return self._children[parent_id]
        result: List[dict] = []
        offset = 0
        while True:
            data = self._json("ls", parent_id, "--json", "--limit", str(PAGE_SIZE),
                              "--offset", str(offset))
            if data is None:
                break
            nodes = [n for n in (data.get("nodes") or []) if isinstance(n, dict)]
            result.extend(nodes)
            if not data.get("hasMore") or not nodes:
                break
            offset += len(nodes)
        self._children[parent_id] = result
        return result

    def _roots_named(self, *prefixes: str) -> List[dict]:
        out = []
        for r in self._list_roots():
            name = str(r.get("name") or "")
            if any(name.startswith(p) for p in prefixes):
                out.append(r)
        return out

    # -- public API ------------------------------------------------------
    def available(self) -> bool:
        if self.runner is subprocess.run and shutil.which(self.exe) is None:
            return False
        return self._run("status") is not None

    def session_node(self, session_id: str) -> Optional[Node]:
        if self._sessions is None:
            sessions: Dict[str, Node] = {}
            for root in self._roots_named("Claude Code"):
                for raw in self._list_children(str(root["id"])):
                    node = _to_node(raw)
                    if node and node.source_id and node.source_id not in sessions:
                        sessions[node.source_id] = node
            self._sessions = sessions
        return self._sessions.get(session_id)
