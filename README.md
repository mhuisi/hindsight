# Hindsight

Review everything Claude Code did while you were away.

Hindsight logs every tool invocation (file edits, shell commands, searches, etc.) during a Claude Code session and provides a viewer to inspect them. It answers the question: "What did Claude do to my system while I was gone?"

## Features

- **Automatic logging** — a PostToolUse hook records every tool call as structured JSONL
- **Interactive TUI** — curses-based viewer with scrolling, filtering by tool type, time range filtering, text search, and expandable detail views
- **Session picker** — when multiple sessions exist, shows a selection dialog with project context and most-edited files
- **Diff view** — Edit tool calls show colored unified diffs of what changed
- **Non-interactive mode** — table output that works inside Claude Code via `! hindsight`

## Requirements

- Python 3.10+
- `jq`

## Installation

### Using the install script

```bash
git clone https://github.com/mhuisi/hindsight.git Hindsight
cd Hindsight
bash install.sh
```

The script:
1. Copies `hindsight-log.sh` and `hindsight.py` to `~/.claude/hooks/`
2. Creates a `hindsight` CLI wrapper in `~/.local/bin/`
3. Configures the PostToolUse hook in `~/.claude/settings.json` (or prints instructions if the file already exists)

To update after pulling new changes, run `bash install.sh` again.

### Manual installation

1. Copy the hook script:
   ```bash
   cp hindsight-log.sh ~/.claude/hooks/
   chmod +x ~/.claude/hooks/hindsight-log.sh
   ```

2. Copy the viewer:
   ```bash
   cp hindsight.py ~/.claude/hooks/
   chmod +x ~/.claude/hooks/hindsight.py
   ```

3. Create a CLI wrapper (optional, put it anywhere on your `$PATH`):
   ```bash
   cat > ~/.local/bin/hindsight << 'EOF'
   #!/usr/bin/env bash
   exec python3 ~/.claude/hooks/hindsight.py "$@"
   EOF
   chmod +x ~/.local/bin/hindsight
   ```

4. Add the hook to `~/.claude/settings.json`:
   ```json
   {
     "hooks": {
       "PostToolUse": [
         {
           "hooks": [
             {
               "type": "command",
               "command": "bash ~/.claude/hooks/hindsight-log.sh",
               "timeout": 10,
               "async": true
             }
           ]
         }
       ]
     }
   }
   ```

## Usage

### Interactive TUI

```bash
hindsight
```

If multiple sessions exist, a session picker is shown first. The main TUI shows a scrollable table of tool invocations with a detail pane below.

**Keybindings:**

| Key | Action |
|---|---|
| `j` / `k` | Move cursor up/down |
| `g` / `G` | Jump to top/bottom |
| `Enter` / `Space` | Expand entry to full-screen scrollable detail |
| `t` | Cycle time filter (ALL, 5m, 15m, 1h, 4h) |
| `f` | Open tool filter popup (toggle tools by number) |
| `/` | Search descriptions and commands |
| `n` | Jump to next search match |
| `r` | Reload log file |
| `q` / `Esc` | Quit |

### Non-interactive mode

From within Claude Code:
```
! hindsight
```

Or with filters:
```bash
hindsight --since 15m               # last 15 minutes
hindsight --tool Bash,Edit           # only Bash and Edit entries
hindsight --search "settings"        # search descriptions/commands
hindsight --diff                     # show unified diffs for Edit entries
```

Flags can be combined:
```bash
hindsight --since 1h --tool Edit --diff
```

### Viewing a specific session

```bash
hindsight --session <session-id>
```

Session logs are stored in `~/.claude/session-logs/`. Each file is named `<session-id>.jsonl`.
