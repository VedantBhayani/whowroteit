# whowroteit


https://github.com/user-attachments/assets/77699b12-c2f7-46a3-9a40-e92ff69c3c3c


`git blame` tells you who changed a line. It never tells you why.

For code Claude Code wrote, the why is the message you typed. whowroteit finds it:

```
$ whowroteit src/cart.py:19
line     src/cart.py:19
code     return subtotal.quantize(CENT, rounding=ROUND_HALF_UP)
commit   c762bda · 2026-11-28 10:19 UTC · Add Cart.total() rounded to cents
written by  Claude Code · Edit · 2026-11-28 10:19 UTC · 44s before the commit
session  97955f22-2d21-476c-8d9e-220816e5e7c4 · add a total() method to Cart in src/cart.py. round to cents with Decimal, financ
asked by  "add a total() method to Cart in src/cart.py. round to cents with Decimal, finance says invoices are off by a cent" (2026-11-28 10:19 UTC)
confidence  exact
  - an Edit call wrote this exact line into src/cart.py
  - only one session ever wrote it
read it  nessie cat 49d8317e-24c2-4f90-a27c-4fe17379fb5e
```

That's real output, from a small repo made for the demo. The session title and the last line come from [Nessie](https://nessielabs.com): whowroteit found the session in the Nessie library, and `nessie cat` prints that conversation's messages. Without Nessie you get everything else.

> An unofficial companion for Nessie. Not affiliated with Nessie Labs.

## Install

Needs Python 3.9+ and git. No other dependencies.

```
pip install git+https://github.com/VedantBhayani/whowroteit
```

## Use

```
whowroteit <file>:<line>          # plain text
whowroteit <file>:<line> --json   # everything as JSON
whowroteit <file>:<line> --no-nessie
whowroteit <file>:<line> --logs DIR
```

Run it on the machine where Claude Code ran. Logs are read from `$CLAUDE_CONFIG_DIR/projects` if that is set, otherwise `~/.claude/projects`.

## How it works

```mermaid
flowchart LR
    Q["file:line"] --> B["git blame: line text + commit time"]
    B --> S["Search local Claude Code logs for a Write / Edit / Bash call that wrote that exact line"]
    S --> E["Earliest matching call + last user message before it"]
    E --> N{"nessie CLI installed?"}
    N -- yes --> R["Report + session link"]
    N -- no --> R2["Report"]
```

1. `git blame` gives the line's text and its commit time.
2. It searches your local Claude Code logs for a tool call (Write, Edit, MultiEdit, or a Bash command that writes a file) that wrote that exact line, at or before the commit.
3. It picks the earliest such call (preferring calls that wrote to this file), and the last message you typed in that session before it: the "asked by".
4. If the `nessie` CLI is installed, it runs `nessie status` and `nessie ls --json` to find the session in your library. It never reads chat content from Nessie.

Everything stays on your machine. whowroteit itself makes no network calls.

## Confidence

| Tier | Meaning |
|---|---|
| `exact` | A Write, Edit or MultiEdit call wrote this exact line into this file, and only one session ever wrote it |
| `strong` | An AI edit wrote it, but not cleanly: a Bash command wrote it, it went to a different path, several sessions wrote it, or the AI wrote a longer line that someone has since edited. The output says which |
| `weak` | The line is too short or too common (`}`, `return None`) to trust a text match |
| `none` | No AI edit wrote this exact line, or the logs from that time are gone |

## Limits

- **The line must be unchanged** since the AI wrote it. Even a whitespace change gives `none`.
- **Claude Code deletes old logs** after 30 days by default. Raise [`cleanupPeriodDays`](https://code.claude.com/docs/en/settings-reference) to keep more.
- **Same machine only.** The logs live where Claude Code ran.
- **Claude Code only.** Not Cursor, Codex or others (yet).
- Lines produced by code the AI wrote (build output, generated data) come back `none`.
- Deciding whether a shell command writes a file is a heuristic.
- The link to Nessie uses the node's `sourceId`, which matched the Claude Code session ID on every session I checked. Nessie doesn't document it, so it could change. If it does, whowroteit still works; it just can't link to the chat.
- Tested by hand on Windows. The unit tests run on macOS, Linux and Windows in CI.

## How well does it work?

I hand-checked 10 lines from my own repos: 7 written by Claude Code, 1 typed by a person, 2 older than my logs. All 10 came back right. Six of the seven AI answers were worked out with the same method the tool uses, so this shows it is consistent, not that it is accurate. See [eval/README.md](eval/README.md).

```
python -m unittest discover -s tests
```

## Related tools

If you don't use Nessie, these do the line-to-session part:

- [prompt-blame](https://github.com/AndreaAcanfora/prompt-blame): a VS Code extension that reads the same Claude Code logs.
- [deja-vu](https://github.com/vshulcz/deja-vu): `deja blame <path>[:line]`, works on code you already wrote.
- [ctx](https://github.com/ctxrs/ctx): `ctx blame` maps a commit to its agent session.

If you want attribution recorded as you work, instead of read back from logs later, use [git-ai](https://github.com/git-ai-project/git-ai) or [Agent Blame](https://github.com/mesa-dot-dev/agentblame).

What whowroteit adds is the jump to the full conversation in Nessie.

## License

MIT
