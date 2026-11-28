# Build contract (for parallel builders)

Package: `whowroteit/` (Python 3.9+, **standard library only**). Shared types: `whowroteit/models.py`. **Do not edit `models.py` (exception: `EditRecord.whole_line`, appended with a default), `__init__.py`, `pyproject.toml`, or any file you don't own.** If you need a contract change, say so in your final report instead.

Tests: `unittest`, run with `python -m unittest discover -s tests -v` from the repo root. **Test data must be synthetic** (this becomes a public repo): never copy real logs, chats, names, emails or paths into tests.

## File ownership
| Owner | Files |
|---|---|
| A | `whowroteit/traces.py`, `tests/test_traces.py` |
| B | `whowroteit/gitline.py`, `whowroteit/verdict.py`, `tests/test_gitline.py`, `tests/test_verdict.py` |
| C | `whowroteit/nessie.py`, `tests/test_nessie.py` |
| lead | `whowroteit/cli.py`, `eval/`, `README.md`, everything else |

## Interfaces

### A · `traces.py`
```python
def find_edits(text: str, rel_path: str, before: datetime,
               logs_root: Path | None = None) -> list[EditRecord]
def earliest_log_time(logs_root: Path | None = None) -> datetime | None
```
- `logs_root` default: `$CLAUDE_CONFIG_DIR/projects` when that variable is set, else `~/.claude/projects`. Walk all `*.jsonl` recursively (includes `<session>/subagents/agent-*.jsonl`).
- Needle = `text.strip()`. A record matches when a `tool_use` block's input contains the needle in any of: `new_string`, `content`, `edits[].new_string`, or `command` **only if the command writes a file**. To decide, remove every occurrence of the needle from the command, then look for a write marker in the rest: a shell redirect `>`/`>>` (not `2>&1`, `>&2`, `>/dev/null`, `2>/dev/null`, `>$null`; `->`, `=>`, `>=` are not redirects), `tee`, a heredoc `<<`, `sed -i`, `Set-Content`/`Add-Content`/`Out-File`/`New-Item`/`Copy-Item`/`Move-Item`, `cp `/`mv `, `.write_text(`/`.write_bytes(`, or Python `open(` plus a `'w'`/`'a'` mode. Read-only commands (grep, cat, rg, Select-String, findstr) never count.
- `whole_line` = some line of the matching written text (`new_string`, `content`, `edits[].new_string`, or the writing command) has `.strip() == needle`; False when the AI only wrote a longer line containing it.
- Fast prefilter: read each file as bytes and skip it unless it contains the needle encoded as JSON-escaped text (try both `json.dumps(needle)[1:-1]` and `json.dumps(needle, ensure_ascii=False)[1:-1]`, UTF-8).
- Keep only records with a `timestamp` and `time <= before`. **De-duplicate by `tool_use_id`**: resumed and "btw" sessions (and copied `subagents/` folders) copy earlier calls into new log files, sometimes rewriting the `sessionId`. Keep the original copy: prefer the one whose `sessionId` equals its log file's stem (for `<session>/subagents/agent-*.jsonl`, the `<session>` folder name); then earliest time; then oldest file modification time; then path. Return sorted by time ascending.
- `target_path`: input `file_path` with backslashes → `/`, and any `.claude/worktrees/<name>/` segment removed, so a subagent's worktree copy maps to the real repo path. `path_matches` = normalised target ends with `/` + `rel_path` (case-insensitive) or equals it. Bash → `target_path=None`, `path_matches=False`.
- `sidechain` = the record's `isSidechain`.
- `asked_by`: the latest **human-typed** message in the same session with time ≤ the edit. Look in the main session log (`<session_id>.jsonl`, `isSidechain` false), `type == "user"`, content is a string or has a `text` block. Skip tool results and meta messages (content starting with `<command-`, `<local-command`, `<system-reminder>`, `Caveat:`, or `[Request interrupted`). For a subagent edit, use the parent session's log.
- `earliest_log_time`: the earliest `timestamp` in any log (used to say "logs for that date are gone").

### B · `gitline.py` and `verdict.py`
```python
def blame_line(path: str, line_no: int, runner=subprocess.run) -> BlameInfo
def classify(records: list[EditRecord], blame: BlameInfo,
             earliest_log: datetime | None) -> Verdict
```
- `blame_line`: resolve the repo with `git -C <dir> rev-parse --show-toplevel`; run `git blame --porcelain -L n,n -- <file>`; parse sha, `committer-time` (UTC), `summary`, and the line text. Uncommitted lines (sha all zeros) → `commit=None`, `commit_time=now`. Raise `ValueError` with a plain message for: not a git repo, file not found, line out of range.
- `classify` tiers (first rule that fits wins):
  - **none**: no records. Reason `"logs_missing"`-style text if `earliest_log` is after `blame.commit_time` ("Claude Code logs start on <date>, after this commit"), otherwise "no AI edit wrote this exact line (a person or another tool may have)".
  - Records are first de-duplicated by `tool_use_id` (copies of one call never count as extra sessions).
  - **weak**: the line is too generic to trust a text match: stripped length < 20, or it's a common line (e.g. `}`, `pass`, `return None`, `else:`, `import os`). Credit the origin anyway.
  - **exact**: earliest record's tool is Edit/Write/MultiEdit, `path_matches` is True, every record belongs to one session, and `origin.whole_line` is True.
  - **strong**: anything else with records (Bash-written, path doesn't match, more than one session wrote it, or the AI wrote a longer line: "the AI wrote a longer line; someone may have edited it since"). Reasons say which.
  - `origin` = earliest record that wrote to the blamed path (`path_matches`), or the earliest record if none did. Reasons say which ("crediting the earliest of the N matching AI edits that wrote to <path>" / "(none wrote to <path>)").

### C · `nessie.py`
```python
class NessieClient:
    def __init__(self, runner=subprocess.run, exe: str = "nessie"): ...
    def available(self) -> bool                       # nessie on PATH and `status` works
    def session_node(self, session_id: str) -> Node | None
```
- Always set env `NO_COLOR=1`. **Never run two nessie commands at once** (the docs say local search doesn't support concurrent requests). Never run `nessie feedback`.
- Roots: `nessie ls --json` → `nodes` with `kind == "integration_root"`. The Claude Code root's name starts with `"Claude Code"`. Children: `nessie ls <id> --json --limit 500 --offset N` (page while `hasMore`). Node fields: `id`, `kind`, `name`, `sourceId`, `createdAt`, `updatedAt` (UTC, format `YYYY-MM-DD HH:MM:SS.fff`, **no zone marker**).
- `session_node`: find the child of the Claude Code root whose `sourceId == session_id`. Cache the listing for the client's lifetime.
- Errors: if nessie isn't installed or fails, return `None` / `[]`; never crash the CLI.
