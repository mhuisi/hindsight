#!/usr/bin/env bash
# PostToolUse hook: append structured JSON line to session log.
# Receives hook JSON on stdin.

set -euo pipefail

LOG_DIR="$HOME/.claude/session-logs"
mkdir -p "$LOG_DIR"

# Single jq pass: read stdin, reshape, append.
jq -c '{
  timestamp: (now | todate),
  session_id: .session_id,
  tool_name: .tool_name,
  tool_use_id: .tool_use_id,
  description: (
    if .tool_name == "Bash" then (.tool_input.description // .tool_input.command // null)
    elif .tool_name == "Read" then ("Read " + (.tool_input.file_path // "unknown"))
    elif .tool_name == "Write" then ("Write " + (.tool_input.file_path // "unknown"))
    elif .tool_name == "Edit" then ("Edit " + (.tool_input.file_path // "unknown"))
    elif .tool_name == "Glob" then ("Glob " + (.tool_input.pattern // "unknown"))
    elif .tool_name == "Grep" then ("Grep " + (.tool_input.pattern // "unknown"))
    elif .tool_name == "Skill" then ("Skill " + (.tool_input.skill // "unknown"))
    elif .tool_name == "Agent" then ("Agent: " + (.tool_input.description // "unknown"))
    else .tool_name
    end
  ),
  command: (if .tool_name == "Bash" then .tool_input.command else null end),
  file_path: (.tool_input.file_path // .tool_input.path // null),
  pattern: (
    if (.tool_name == "Grep" or .tool_name == "Glob") then .tool_input.pattern else null end
  ),
  old_string: (if .tool_name == "Edit" then .tool_input.old_string else null end),
  new_string: (if .tool_name == "Edit" then .tool_input.new_string else null end),
  exit_code: (
    if .tool_name == "Bash" then (.tool_response.exitCode // .tool_response.exit_code // null)
    else null end
  ),
  cwd: .cwd
}' | while IFS= read -r line; do
  SID=$(printf '%s' "$line" | jq -r '.session_id')
  printf '%s\n' "$line" >> "$LOG_DIR/$SID.jsonl"
  printf '%s' "$SID" > "$LOG_DIR/current"
done
