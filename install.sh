#!/usr/bin/env bash
# Hindsight installer — copies files from this repo into place and configures
# the Claude Code PostToolUse hook.
#
# Usage:
#   git clone <repo-url>
#   cd Hindsight
#   bash install.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "Installing Hindsight from $REPO_DIR ..."

# --- Directories ---
mkdir -p ~/.claude/hooks ~/.claude/session-logs ~/.local/bin

# --- Copy source files ---
cp "$REPO_DIR/hindsight-log.sh" ~/.claude/hooks/hindsight-log.sh
chmod +x ~/.claude/hooks/hindsight-log.sh

cp "$REPO_DIR/hindsight.py" ~/.claude/hooks/hindsight.py
chmod +x ~/.claude/hooks/hindsight.py

# --- CLI wrapper ---
cat > ~/.local/bin/hindsight << 'EOF'
#!/usr/bin/env bash
exec python3 ~/.claude/hooks/hindsight.py "$@"
EOF
chmod +x ~/.local/bin/hindsight

# --- Configure hook in settings.json ---
SETTINGS=~/.claude/settings.json
if [ -f "$SETTINGS" ]; then
    if grep -q 'hindsight-log.sh' "$SETTINGS"; then
        echo "Hook already configured in $SETTINGS."
    else
        echo "NOTE: $SETTINGS exists but does not contain the Hindsight hook."
        echo "Add the following to your hooks.PostToolUse array:"
        echo ""
        echo '  {'
        echo '    "hooks": [{'
        echo '      "type": "command",'
        echo '      "command": "bash ~/.claude/hooks/hindsight-log.sh",'
        echo '      "timeout": 10,'
        echo '      "async": true'
        echo '    }]'
        echo '  }'
        echo ""
    fi
else
    cat > "$SETTINGS" << 'SETTINGS_EOF'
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
SETTINGS_EOF
    echo "Created $SETTINGS with PostToolUse hook."
fi

# --- Verify dependencies ---
OK=true
if ! command -v jq &>/dev/null; then
    echo "WARNING: 'jq' is required but not found. Install it: sudo apt install jq / brew install jq"
    OK=false
fi
if ! command -v python3 &>/dev/null; then
    echo "WARNING: 'python3' is required but not found."
    OK=false
fi

echo ""
echo "Hindsight installed successfully!"
echo "  Hook:   ~/.claude/hooks/hindsight-log.sh"
echo "  Viewer: ~/.claude/hooks/hindsight.py"
echo "  CLI:    ~/.local/bin/hindsight"
echo ""
echo "Usage:"
echo "  hindsight          — launch interactive TUI (with session picker)"
echo "  hindsight --diff   — non-interactive output with edit diffs"
echo "  ! hindsight        — view logs from within Claude Code"
echo ""
if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
    echo "NOTE: ~/.local/bin is not in your PATH. Add it to use the 'hindsight' command."
fi
