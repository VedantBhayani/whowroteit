# whowroteit eval

A small, hand-checked sanity check. It is not a benchmark.

The cases are 10 lines from the author's own repos. For each one, the right
answer was worked out by hand: `git blame` on the line, then a search of the
local Claude Code session logs for the tool call that wrote it, and for the
human case, the repo's own notes on who typed what. The case file holds local
paths, so it stays private (`cases.local.json`, gitignored). `run_eval.py` is
the runner. Point it at your own case file:

    python eval/run_eval.py path/to/cases.json

## What each kind proves

| kind | count | expected | what a pass shows |
|---|---|---|---|
| `ai` | 7 | `exact` / `strong` / `weak`, plus the session, tool and edit time | whowroteit finds the right session, tool (Write, Edit, Bash) and time, at a sensible confidence. This set includes a line written by a Bash heredoc (`strong`) and a generic `return None` that shows up in many sessions (`weak`, and credited to the session that wrote that file) |
| `human` | 1 | `none` | whowroteit does not blame an AI for a line a person typed. The line is a hand-filled data row; the repo's notes record the person writing and then fixing it, and no session log contains it |
| `logs_missing` | 2 | `none` | whowroteit says `none` when the commit is older than every local log. **These are not human controls.** Nobody knows who wrote these lines; the logs that would say are gone |

The runner prints each case's kind and a pass count per kind, so a
`logs_missing` pass can't be reported as a "human" result by mistake.

## Limits

- 10 lines, one machine, one person's repos, Claude Code logs only. One human
  control is an anecdote, not a false-positive rate.
- Known gaps the cases do not cover: whitespace changed inside a line turns
  into `none`; lines produced by AI-written code (build output, generated
  data) come back `none`; deciding whether a shell command writes a file is a
  heuristic (a `>` inside other code can fool it); when a resumed session
  copies history and rewrites every session ID, which copy is the original is
  a best guess.
- Fixed and covered by unit tests, not by these cases: read-only commands
  (grep, cat) no longer count as edits; a line that is only part of what the
  AI wrote is `strong`, not `exact`; copied history no longer counts as extra
  sessions.
