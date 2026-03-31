# Hindsight

Tool-use logging and viewer for Claude Code. Logs every tool invocation as JSONL via a PostToolUse hook, then provides both an interactive curses TUI and a non-interactive table output for reviewing what happened in a session.

## Architecture

Three files, no dependencies beyond Python 3 stdlib and `jq`:

- **`hindsight-log.sh`** — Bash hook invoked by Claude Code on every tool use. Receives hook JSON on stdin, reshapes it with `jq`, appends one JSONL line per invocation to `~/.claude/session-logs/<session_id>.jsonl`. Also writes the current session ID to `~/.claude/session-logs/current`. Must stay fast (runs async with 10s timeout).

- **`hindsight.py`** — Single-file Python viewer. Contains all UI code:
  - `LogEntry` / `LogStore` — data model, parses JSONL logs
  - `SessionSummary` / `summarize_sessions()` / `SessionPicker` — session selection dialog shown when launching TUI without `--session` and multiple sessions exist. Shows session description derived from CWD and most-edited files.
  - `TUI` — main curses interface with scrollable table, detail pane, filter popup, search, expanded detail view, diff rendering for Edit entries
  - `print_table()` — non-interactive fallback used when there's no TTY (e.g. `! hindsight` inside Claude Code) or when CLI filter flags are passed
  - `_diff_lines()` — unified diff rendering shared between TUI detail/expanded views

- **`install.sh`** — Copies the above into `~/.claude/hooks/`, creates `~/.local/bin/hindsight` CLI wrapper, configures the PostToolUse hook in `~/.claude/settings.json`. Safe to re-run (idempotent).

## Installed locations

After `install.sh` runs:
- `~/.claude/hooks/hindsight-log.sh` — copy of `hindsight-log.sh`
- `~/.claude/hooks/hindsight.py` — copy of `hindsight.py`
- `~/.local/bin/hindsight` — CLI wrapper (`exec python3 ~/.claude/hooks/hindsight.py "$@"`)
- `~/.claude/session-logs/` — JSONL log files (one per session) + `current` pointer

## JSONL schema

Each line in a session log:
```json
{
  "timestamp": "2026-03-31T12:00:00Z",
  "session_id": "abc123",
  "tool_name": "Edit",
  "tool_use_id": "toolu_xxx",
  "description": "Edit ~/.claude/hooks/hindsight.py",
  "command": null,
  "file_path": "/home/user/.claude/hooks/hindsight.py",
  "pattern": null,
  "old_string": "...",
  "new_string": "...",
  "exit_code": null,
  "cwd": "/home/user/project"
}
```

Fields are null when not applicable to the tool type. `old_string`/`new_string` are only set for Edit. `command`/`exit_code` are only set for Bash. `pattern` is only set for Grep/Glob.

## Development notes

- The viewer is a single file with no imports beyond stdlib. Keep it that way — it needs to work on any machine with Python 3.10+.
- curses color pairs: 1=cyan(Bash), 2=green(read tools), 3=yellow(write tools), 4=selected row, 5=magenta(Agent/Skill), 6=header/status bar, 7=red(errors), 8=green(current session in picker).
- `ESCDELAY` must be set via `os.environ` before any curses import/init, otherwise Esc is sluggish on Linux.
- The non-interactive mode (`print_table`) is what users see from `! hindsight` inside Claude Code, since `!` doesn't provide a real TTY. It auto-detects via `os.isatty()`.
- The TUI uses `stdscr.timeout(100)` for responsive refresh; the main loop skips `getch() == -1` returns. Search input also skips -1 to avoid the dialog closing immediately.
- The filter popup is drawn *after* `stdscr.refresh()` so its own `win.refresh()` paints on top.
- After editing `hindsight.py`, run `install.sh` to deploy changes, or just copy the file directly to `~/.claude/hooks/hindsight.py`.

## Testing

No test suite. To verify changes:
1. Syntax check: `python3 -B -c "import ast; ast.parse(open('hindsight.py').read())"`
2. Non-interactive smoke test: `python3 hindsight.py --since 1h` (needs existing session logs)
3. TUI: run `hindsight` in a terminal with session logs present
