#!/usr/bin/env python3
"""Hindsight — interactive viewer for Claude Code tool-use session logs."""

import argparse
import curses
import json
import os
import sys

# Must be set before curses.initscr() / curses.wrapper() — controls how long
# curses waits after receiving ESC (byte 27) to disambiguate from escape sequences.
os.environ.setdefault("ESCDELAY", "25")
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

LOG_DIR = Path.home() / ".claude" / "session-logs"

TIME_FILTERS = [
    ("ALL", None),
    ("5m", timedelta(minutes=5)),
    ("15m", timedelta(minutes=15)),
    ("1h", timedelta(hours=1)),
    ("4h", timedelta(hours=4)),
]

TOOL_COLORS = {
    "Bash": 1,
    "Read": 2,
    "Glob": 2,
    "Grep": 2,
    "Write": 3,
    "Edit": 3,
    "Agent": 5,
    "Skill": 5,
}


@dataclass
class LogEntry:
    timestamp: str
    session_id: str
    tool_name: str
    tool_use_id: str
    description: Optional[str]
    command: Optional[str]
    file_path: Optional[str]
    pattern: Optional[str]
    old_string: Optional[str]
    new_string: Optional[str]
    exit_code: Optional[int]
    cwd: Optional[str]

    @property
    def dt(self) -> datetime:
        try:
            return datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
        except Exception:
            return datetime.now(timezone.utc)

    @property
    def time_str(self) -> str:
        try:
            local = self.dt.astimezone()
            return local.strftime("%H:%M:%S")
        except Exception:
            return self.timestamp[:8]


class LogStore:
    def __init__(self, path: Path):
        self.path = path
        self.entries: list[LogEntry] = []
        self.tool_names: list[str] = []
        self.load()

    def load(self):
        self.entries = []
        if not self.path.exists():
            return
        with open(self.path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    self.entries.append(LogEntry(
                        timestamp=d.get("timestamp", ""),
                        session_id=d.get("session_id", ""),
                        tool_name=d.get("tool_name", "?"),
                        tool_use_id=d.get("tool_use_id", ""),
                        description=d.get("description"),
                        command=d.get("command"),
                        file_path=d.get("file_path"),
                        pattern=d.get("pattern"),
                        old_string=d.get("old_string"),
                        new_string=d.get("new_string"),
                        exit_code=d.get("exit_code"),
                        cwd=d.get("cwd"),
                    ))
                except (json.JSONDecodeError, KeyError):
                    continue
        seen = {}
        for e in self.entries:
            if e.tool_name not in seen:
                seen[e.tool_name] = True
        self.tool_names = list(seen.keys())

    def filter(self, enabled_tools: set[str], time_delta: Optional[timedelta]) -> list[LogEntry]:
        now = datetime.now(timezone.utc)
        result = []
        for e in self.entries:
            if e.tool_name not in enabled_tools:
                continue
            if time_delta is not None and (now - e.dt) > time_delta:
                continue
            result.append(e)
        result.reverse()
        return result


def find_session(session_id: Optional[str]) -> Path:
    if session_id:
        return LOG_DIR / f"{session_id}.jsonl"
    current = LOG_DIR / "current"
    if current.exists():
        sid = current.read_text().strip()
        if sid:
            return LOG_DIR / f"{sid}.jsonl"
    # Fall back to most recently modified
    jsonl_files = sorted(LOG_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if jsonl_files:
        return jsonl_files[0]
    return LOG_DIR / "empty.jsonl"


@dataclass
class SessionSummary:
    path: Path
    session_id: str
    entry_count: int
    first_time: str
    last_time: str
    tool_counts: dict
    is_current: bool
    description: str = ""


def _build_session_description(cwd: Optional[str], file_counts: dict[str, int]) -> str:
    """Build a short description from the session's CWD and most-touched files."""
    parts: list[str] = []

    # Project directory from CWD
    if cwd:
        # Show the last 2 path components as the project identifier
        p = Path(cwd)
        if len(p.parts) >= 2:
            parts.append(str(Path(*p.parts[-2:])))
        else:
            parts.append(str(p))

    # Top edited/written files (by basename to save space)
    if file_counts:
        top_files = sorted(file_counts.items(), key=lambda x: -x[1])[:4]
        basenames = []
        for fp, cnt in top_files:
            name = Path(fp).name
            if cnt > 1:
                name += f"({cnt})"
            basenames.append(name)
        parts.append(", ".join(basenames))

    return " — ".join(parts) if parts else ""


def summarize_sessions(log_dir: Path) -> list[SessionSummary]:
    """Scan all session logs and return summaries sorted by recency."""
    current_sid = None
    current_file = log_dir / "current"
    if current_file.exists():
        current_sid = current_file.read_text().strip()

    summaries = []
    for p in log_dir.glob("*.jsonl"):
        sid = p.stem
        tool_counts: dict[str, int] = {}
        file_counts: dict[str, int] = {}
        first_ts = ""
        last_ts = ""
        last_cwd: Optional[str] = None
        count = 0
        try:
            with open(p) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                        ts = d.get("timestamp", "")
                        tn = d.get("tool_name", "?")
                        tool_counts[tn] = tool_counts.get(tn, 0) + 1
                        if not first_ts:
                            first_ts = ts
                        last_ts = ts
                        count += 1
                        cwd = d.get("cwd")
                        if cwd:
                            last_cwd = cwd
                        # Track files touched by write/edit tools
                        if tn in ("Write", "Edit"):
                            fp = d.get("file_path")
                            if fp:
                                file_counts[fp] = file_counts.get(fp, 0) + 1
                    except json.JSONDecodeError:
                        continue
        except OSError:
            continue

        if count == 0:
            continue

        summaries.append(SessionSummary(
            path=p,
            session_id=sid,
            entry_count=count,
            first_time=first_ts,
            last_time=last_ts,
            tool_counts=tool_counts,
            is_current=(sid == current_sid),
            description=_build_session_description(last_cwd, file_counts),
        ))

    # Sort by last_time descending (most recent first)
    summaries.sort(key=lambda s: s.last_time, reverse=True)
    return summaries


def _fmt_time_short(iso_ts: str) -> str:
    """Format ISO timestamp to local 'Mar 31 17:23' style."""
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%b %d %H:%M")
    except Exception:
        return iso_ts[:16]


class SessionPicker:
    """Curses-based session selection dialog."""

    def __init__(self, stdscr, summaries: list[SessionSummary]):
        self.stdscr = stdscr
        self.summaries = summaries
        self.cursor = 0
        self.scroll_offset = 0
        self._init_colors()

    def _init_colors(self):
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_CYAN, -1)
        curses.init_pair(4, curses.COLOR_BLACK, curses.COLOR_WHITE)
        curses.init_pair(6, curses.COLOR_WHITE, curses.COLOR_BLUE)
        curses.init_pair(8, curses.COLOR_GREEN, -1)

    def _visible_slots(self) -> int:
        """Number of session slots visible (each session uses 2 rows)."""
        h, _ = self.stdscr.getmaxyx()
        rows_available = max(2, h - 5)  # header(2) + col_hdr(1) + status(1) + padding(1)
        return max(1, rows_available // 2)

    def _fix_scroll(self):
        vs = self._visible_slots()
        if self.cursor < self.scroll_offset:
            self.scroll_offset = self.cursor
        if self.cursor >= self.scroll_offset + vs:
            self.scroll_offset = self.cursor - vs + 1

    def _safe_addstr(self, y, x, text, attr=0):
        h, w = self.stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        try:
            self.stdscr.addnstr(y, x, text, w - x, attr)
        except curses.error:
            pass

    def run(self) -> Optional[Path]:
        """Returns selected session path, or None if cancelled."""
        self.stdscr.keypad(True)
        curses.curs_set(0)

        while True:
            self.stdscr.erase()
            h, w = self.stdscr.getmaxyx()

            if h < 5 or w < 40:
                self._safe_addstr(0, 0, "Terminal too small.")
                self.stdscr.refresh()
                key = self.stdscr.getch()
                if key in (ord('q'), 27):
                    return None
                continue

            # Header
            attr = curses.color_pair(6) | curses.A_BOLD
            self._safe_addstr(0, 0, " Hindsight — Select Session".ljust(w), attr)
            self._safe_addstr(1, 0, f" {len(self.summaries)} sessions found".ljust(w), attr)

            # Column header
            col_hdr = f" {'Session':<14} {'Time Range':<30} {'Entries':>7}  {'Tools'}"
            self._safe_addstr(2, 0, col_hdr[:w], curses.A_BOLD | curses.A_UNDERLINE)

            # List (2 rows per session: main row + description)
            vs = self._visible_slots()
            for i in range(vs):
                idx = self.scroll_offset + i
                row_y = 3 + i * 2
                if idx >= len(self.summaries):
                    break

                s = self.summaries[idx]
                is_selected = (idx == self.cursor)

                sid_short = s.session_id[:12]
                if s.is_current:
                    sid_short += "*"
                t_start = _fmt_time_short(s.first_time)
                t_end = _fmt_time_short(s.last_time)
                time_range = f"{t_start} - {t_end}"
                tools_str = ", ".join(f"{k}:{v}" for k, v in sorted(s.tool_counts.items()))
                if len(tools_str) > w - 56:
                    tools_str = tools_str[:w - 59] + "..."

                line = f" {sid_short:<14} {time_range:<30} {s.entry_count:>7}  {tools_str}"

                if is_selected:
                    self._safe_addstr(row_y, 0, line.ljust(w), curses.color_pair(4) | curses.A_BOLD)
                else:
                    self._safe_addstr(row_y, 0, line)
                    if s.is_current:
                        self._safe_addstr(row_y, 1, sid_short, curses.color_pair(8) | curses.A_BOLD)

                # Description row
                if s.description:
                    desc = s.description
                    if len(desc) > w - 5:
                        desc = desc[:w - 8] + "..."
                    desc_attr = curses.color_pair(4) | curses.A_DIM if is_selected else curses.A_DIM
                    self._safe_addstr(row_y + 1, 0, f"   {desc}".ljust(w) if is_selected else f"   {desc}", desc_attr)

            # Status bar
            bar = " Enter:select  q/Esc:quit  j/k:navigate  *=current session"
            self._safe_addstr(h - 1, 0, bar[:w].ljust(w), curses.color_pair(6))

            self.stdscr.refresh()
            key = self.stdscr.getch()

            if key in (ord('q'), 27):
                return None
            elif key == ord('\n'):
                return self.summaries[self.cursor].path
            elif key in (ord('j'), curses.KEY_DOWN):
                if self.cursor < len(self.summaries) - 1:
                    self.cursor += 1
                    self._fix_scroll()
            elif key in (ord('k'), curses.KEY_UP):
                if self.cursor > 0:
                    self.cursor -= 1
                    self._fix_scroll()
            elif key in (ord('g'), curses.KEY_HOME):
                self.cursor = 0
                self._fix_scroll()
            elif key in (ord('G'), curses.KEY_END):
                self.cursor = max(0, len(self.summaries) - 1)
                self._fix_scroll()
            elif key == curses.KEY_NPAGE:
                self.cursor = min(len(self.summaries) - 1, self.cursor + vs)
                self._fix_scroll()
            elif key == curses.KEY_PPAGE:
                self.cursor = max(0, self.cursor - vs)
                self._fix_scroll()


def _diff_lines(old: str, new: str, w: int, compact: bool = False) -> list[tuple[str, int]]:
    """Build colored diff lines for an Edit. compact=True limits to a few lines."""
    lines: list[tuple[str, int]] = []
    lines.append(("", 0))
    lines.append(("  Diff:", curses.A_BOLD | curses.A_UNDERLINE))

    old_lines = old.splitlines()
    new_lines = new.splitlines()

    import difflib
    diff = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=1))

    if not diff:
        lines.append(("    (no change)", curses.A_DIM))
        return lines

    # Skip the --- / +++ header lines
    diff_body = [d for d in diff if not d.startswith("---") and not d.startswith("+++")]

    max_lines = 6 if compact else len(diff_body)
    shown = 0
    for d in diff_body:
        if shown >= max_lines:
            lines.append((f"    ... ({len(diff_body) - shown} more lines)", curses.A_DIM))
            break
        prefix = "    "
        text = d
        if len(prefix + text) > w:
            text = text[:w - len(prefix) - 3] + "..."
        if d.startswith("+"):
            lines.append((prefix + text, curses.color_pair(2)))  # green
        elif d.startswith("-"):
            lines.append((prefix + text, curses.color_pair(7)))  # red
        elif d.startswith("@@"):
            lines.append((prefix + text, curses.color_pair(1) | curses.A_DIM))  # cyan
        else:
            lines.append((prefix + text, curses.A_DIM))
        shown += 1

    return lines


class TUI:
    def __init__(self, stdscr, store: LogStore):
        self.stdscr = stdscr
        self.store = store
        self.cursor = 0
        self.scroll_offset = 0
        self.time_filter_idx = 0
        self.enabled_tools: set[str] = set(store.tool_names) if store.tool_names else set()
        self.all_tools_mode = True  # when True, newly seen tools are auto-included
        self.search_query = ""
        self.filtered: list[LogEntry] = []
        self.filter_popup_open = False
        self.apply_filters()
        self._init_colors()

    def _init_colors(self):
        curses.start_color()
        curses.use_default_colors()
        # 1=cyan (Bash), 2=green (read tools), 3=yellow (write tools),
        # 4=selected, 5=magenta (Agent/Skill), 6=header, 7=red (error)
        curses.init_pair(1, curses.COLOR_CYAN, -1)
        curses.init_pair(2, curses.COLOR_GREEN, -1)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
        curses.init_pair(4, curses.COLOR_BLACK, curses.COLOR_WHITE)
        curses.init_pair(5, curses.COLOR_MAGENTA, -1)
        curses.init_pair(6, curses.COLOR_WHITE, curses.COLOR_BLUE)
        curses.init_pair(7, curses.COLOR_RED, -1)

    def apply_filters(self):
        _, td = TIME_FILTERS[self.time_filter_idx]
        self.filtered = self.store.filter(self.enabled_tools, td)
        if self.search_query:
            q = self.search_query.lower()
            self.filtered = [e for e in self.filtered if q in (e.description or "").lower()
                             or q in (e.command or "").lower()
                             or q in (e.tool_name or "").lower()]
        if self.cursor >= len(self.filtered):
            self.cursor = max(0, len(self.filtered) - 1)
        self._fix_scroll()

    def _fix_scroll(self):
        table_h = self._table_height()
        if table_h <= 0:
            return
        if self.cursor < self.scroll_offset:
            self.scroll_offset = self.cursor
        if self.cursor >= self.scroll_offset + table_h:
            self.scroll_offset = self.cursor - table_h + 1

    def _detail_lines(self, w: int) -> list[tuple[str, int]]:
        """Build detail lines with word-wrapping. Returns list of (text, attr)."""
        if not self.filtered:
            return [("  No entries to display.", curses.A_DIM)]

        entry = self.filtered[self.cursor]
        lines: list[tuple[str, int]] = []
        is_err = entry.exit_code is not None and entry.exit_code != 0

        lines.append((f"  Tool: {entry.tool_name}    Time: {entry.timestamp}    ID: {entry.tool_use_id[:20]}", 0))

        if entry.command:
            # Word-wrap command across multiple lines
            prefix = "  Cmd:  "
            cont_prefix = "        "  # same indent for continuation
            cmd_w = max(20, w - len(prefix))
            cmd = entry.command
            first = True
            while cmd:
                p = prefix if first else cont_prefix
                chunk = cmd[:max(20, w - len(p))]
                cmd = cmd[len(chunk):]
                lines.append((p + chunk, curses.color_pair(7) | curses.A_BOLD if is_err else 0))
                first = False
        if entry.file_path:
            lines.append((f"  File: {entry.file_path}", 0))
        if entry.pattern:
            lines.append((f"  Pat:  {entry.pattern}", 0))
        if entry.old_string is not None or entry.new_string is not None:
            lines.extend(_diff_lines(entry.old_string or "", entry.new_string or "", w, compact=True))
        if entry.exit_code is not None:
            attr = curses.color_pair(7) | curses.A_BOLD if is_err else 0
            lines.append((f"  Exit: {entry.exit_code}", attr))
        if entry.cwd:
            lines.append((f"  CWD:  {entry.cwd}", 0))

        return lines

    def _detail_height(self, w: int) -> int:
        """Compute detail pane height (lines + separator), capped at half the screen."""
        h, _ = self.stdscr.getmaxyx()
        max_detail = max(3, h // 2)
        # +1 for the separator line
        return min(len(self._detail_lines(w)) + 1, max_detail)

    def _table_height(self) -> int:
        h, w = self.stdscr.getmaxyx()
        # header(2) + column header(1) + detail + status(1)
        reserved = 2 + 1 + self._detail_height(w) + 1
        return max(1, h - reserved)

    def run(self):
        self.stdscr.keypad(True)
        curses.curs_set(0)
        self.stdscr.timeout(100)  # 100ms for responsive refresh

        while True:
            self.stdscr.erase()
            h, w = self.stdscr.getmaxyx()
            if h < 10 or w < 40:
                self.stdscr.addstr(0, 0, "Terminal too small. Resize to continue.")
                self.stdscr.refresh()
                key = self.stdscr.getch()
                if key in (ord('q'), 27):
                    break
                continue

            self._draw_header(w)
            self._draw_table(w)
            self._draw_detail(w)
            self._draw_status_bar(w)

            self.stdscr.refresh()

            if self.filter_popup_open:
                self._draw_filter_popup(h, w)

            key = self.stdscr.getch()
            if key == -1:
                continue
            if self.filter_popup_open:
                if self._handle_filter_popup_key(key):
                    continue
            if self._handle_key(key):
                break

    def _safe_addstr(self, y, x, text, attr=0):
        h, w = self.stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        max_len = w - x
        if max_len <= 0:
            return
        try:
            self.stdscr.addnstr(y, x, text, max_len, attr)
        except curses.error:
            pass

    def _draw_header(self, w):
        sid = self.store.entries[0].session_id[:12] if self.store.entries else "none"
        time_label = TIME_FILTERS[self.time_filter_idx][0]

        if self.all_tools_mode:
            tool_label = "ALL"
        else:
            tool_label = ",".join(sorted(self.enabled_tools)) or "NONE"
            if len(tool_label) > 30:
                tool_label = f"{len(self.enabled_tools)} tools"

        header1 = f" Hindsight — session {sid}"
        header2 = f" Time: [{time_label}]  Tools: [{tool_label}]  Entries: {len(self.filtered)}"
        if self.search_query:
            header2 += f'  Search: "{self.search_query}"'

        attr = curses.color_pair(6) | curses.A_BOLD
        self._safe_addstr(0, 0, header1.ljust(w), attr)
        self._safe_addstr(1, 0, header2.ljust(w), attr)

    def _draw_table(self, w):
        table_h = self._table_height()
        col_num = 4
        col_time = 10
        col_tool = 8
        col_desc = max(10, w - col_num - col_time - col_tool - 4)

        # Column headers
        hdr = f"{'#':>{col_num}} {'Time':<{col_time}} {'Tool':<{col_tool}} {'Description':<{col_desc}}"
        self._safe_addstr(2, 0, hdr[:w], curses.A_BOLD | curses.A_UNDERLINE)

        for i in range(table_h):
            idx = self.scroll_offset + i
            row_y = 3 + i
            if idx >= len(self.filtered):
                break

            entry = self.filtered[idx]
            is_selected = (idx == self.cursor)

            num_str = f"{idx + 1:>{col_num}}"
            time_str = f" {entry.time_str:<{col_time - 1}}"
            tool_str = f" {entry.tool_name:<{col_tool - 1}}"
            desc = (entry.description or "")[:col_desc]
            desc_str = f" {desc:<{col_desc - 1}}"

            if is_selected:
                attr = curses.color_pair(4) | curses.A_BOLD
                self._safe_addstr(row_y, 0, (num_str + time_str + tool_str + desc_str).ljust(w), attr)
            else:
                tool_color = curses.color_pair(TOOL_COLORS.get(entry.tool_name, 0))
                error_attr = curses.color_pair(7) if (entry.exit_code is not None and entry.exit_code != 0) else 0
                self._safe_addstr(row_y, 0, num_str, error_attr)
                self._safe_addstr(row_y, col_num, time_str, 0)
                self._safe_addstr(row_y, col_num + col_time, tool_str, tool_color | curses.A_BOLD)
                self._safe_addstr(row_y, col_num + col_time + col_tool, desc_str, error_attr if error_attr else 0)

    def _draw_detail(self, w):
        h, _ = self.stdscr.getmaxyx()
        detail_h = self._detail_height(w)
        detail_y = h - 1 - detail_h  # above status bar

        self._safe_addstr(detail_y, 0, "─" * w, curses.A_DIM)

        lines = self._detail_lines(w)
        max_lines = detail_h - 1  # minus separator
        for i, (text, attr) in enumerate(lines[:max_lines]):
            self._safe_addstr(detail_y + 1 + i, 0, text, attr)

    def _draw_status_bar(self, w):
        h, _ = self.stdscr.getmaxyx()
        bar = " q:quit  j/k:↑↓  g/G:top/bot  Enter:expand  t:time  f:filter  /:search  n:next  r:reload"
        self._safe_addstr(h - 1, 0, bar[:w].ljust(w), curses.color_pair(6))

    def _draw_filter_popup(self, h, w):
        popup_w = min(40, w - 4)
        popup_h = min(len(self.store.tool_names) + 4, h - 4)
        start_y = max(0, (h - popup_h) // 2)
        start_x = max(0, (w - popup_w) // 2)

        try:
            win = curses.newwin(popup_h, popup_w, start_y, start_x)
            win.box()
            win.addnstr(0, 2, " Filter Tools (toggle with number, Enter to close) ", popup_w - 4, curses.A_BOLD)

            for i, tool in enumerate(self.store.tool_names):
                if i + 1 >= popup_h - 2:
                    break
                checked = "x" if tool in self.enabled_tools else " "
                color = curses.color_pair(TOOL_COLORS.get(tool, 0))
                label = f" {i + 1}. [{checked}] {tool}"
                win.addnstr(i + 1, 1, label, popup_w - 3, color)

            close_y = min(len(self.store.tool_names) + 1, popup_h - 2)
            win.addnstr(close_y, 1, " a: toggle all   Enter: close", popup_w - 3, curses.A_DIM)
            win.refresh()
        except curses.error:
            pass

    def _handle_filter_popup_key(self, key) -> bool:
        if key in (ord('\n'), 27, ord('f')):
            self.filter_popup_open = False
            self.apply_filters()
            return True
        if key == ord('a'):
            if self.enabled_tools == set(self.store.tool_names):
                self.enabled_tools = set()
                self.all_tools_mode = False
            else:
                self.enabled_tools = set(self.store.tool_names)
                self.all_tools_mode = True
            return True
        # Number keys 1-9 toggle tools
        if ord('1') <= key <= ord('9'):
            idx = key - ord('1')
            if idx < len(self.store.tool_names):
                tool = self.store.tool_names[idx]
                if tool in self.enabled_tools:
                    self.enabled_tools.discard(tool)
                else:
                    self.enabled_tools.add(tool)
                self.all_tools_mode = (self.enabled_tools == set(self.store.tool_names))
            return True
        return True

    def _handle_key(self, key) -> bool:
        """Returns True to quit."""
        if key == ord('q') or key == 27:
            return True

        elif key in (ord('j'), curses.KEY_DOWN):
            if self.cursor < len(self.filtered) - 1:
                self.cursor += 1
                self._fix_scroll()

        elif key in (ord('k'), curses.KEY_UP):
            if self.cursor > 0:
                self.cursor -= 1
                self._fix_scroll()

        elif key in (ord('g'), curses.KEY_HOME):
            self.cursor = 0
            self._fix_scroll()

        elif key in (ord('G'), curses.KEY_END):
            self.cursor = max(0, len(self.filtered) - 1)
            self._fix_scroll()

        elif key == curses.KEY_NPAGE:
            self.cursor = min(len(self.filtered) - 1, self.cursor + self._table_height())
            self._fix_scroll()

        elif key == curses.KEY_PPAGE:
            self.cursor = max(0, self.cursor - self._table_height())
            self._fix_scroll()

        elif key == ord('t'):
            self.time_filter_idx = (self.time_filter_idx + 1) % len(TIME_FILTERS)
            self.apply_filters()

        elif key == ord('f'):
            self.filter_popup_open = True

        elif key == ord('r'):
            self.store.load()
            # Add any new tools
            if self.all_tools_mode:
                self.enabled_tools = set(self.store.tool_names)
            self.apply_filters()

        elif key == ord('/'):
            self._prompt_search()

        elif key in (ord('\n'), ord(' ')):
            self._show_expanded_detail()

        elif key == ord('n'):
            self._next_search_match()

        elif key == curses.KEY_RESIZE:
            self._fix_scroll()

        return False

    def _show_expanded_detail(self):
        """Full-screen scrollable detail view for the selected entry."""
        if not self.filtered:
            return

        entry = self.filtered[self.cursor]
        h, w = self.stdscr.getmaxyx()

        # Build all lines with word wrapping
        lines: list[tuple[str, int]] = []
        is_err = entry.exit_code is not None and entry.exit_code != 0

        lines.append((f"  Tool: {entry.tool_name}", curses.A_BOLD))
        lines.append((f"  Time: {entry.timestamp}", 0))
        lines.append((f"  ID:   {entry.tool_use_id}", 0))
        if entry.cwd:
            lines.append((f"  CWD:  {entry.cwd}", 0))
        if entry.exit_code is not None:
            attr = curses.color_pair(7) | curses.A_BOLD if is_err else 0
            lines.append((f"  Exit: {entry.exit_code}", attr))
        if entry.file_path:
            lines.append((f"  File: {entry.file_path}", 0))
        if entry.pattern:
            lines.append((f"  Pat:  {entry.pattern}", 0))

        if entry.command:
            lines.append(("", 0))
            lines.append(("  Command:", curses.A_BOLD | curses.A_UNDERLINE))
            cmd_attr = curses.color_pair(7) | curses.A_BOLD if is_err else curses.color_pair(1)
            indent = "    "
            content_w = max(20, w - len(indent))
            cmd = entry.command
            while cmd:
                chunk = cmd[:content_w]
                cmd = cmd[len(chunk):]
                lines.append((indent + chunk, cmd_attr))

        if entry.old_string is not None or entry.new_string is not None:
            lines.extend(_diff_lines(entry.old_string or "", entry.new_string or "", w, compact=False))

        if entry.description and entry.description != entry.command:
            lines.append(("", 0))
            lines.append((f"  Desc: {entry.description}", curses.A_DIM))

        scroll = 0
        max_scroll = max(0, len(lines) - (h - 3))

        while True:
            self.stdscr.erase()

            # Header
            hdr = f" Entry #{self.cursor + 1} Detail"
            self._safe_addstr(0, 0, hdr.ljust(w), curses.color_pair(6) | curses.A_BOLD)

            # Content area
            visible = h - 3  # header + separator + status bar
            for i in range(visible):
                li = scroll + i
                if li >= len(lines):
                    break
                text, attr = lines[li]
                self._safe_addstr(2 + i, 0, text, attr)

            # Scroll indicator
            if len(lines) > visible:
                pct = int((scroll / max_scroll) * 100) if max_scroll > 0 else 100
                indicator = f" [{scroll + 1}-{min(scroll + visible, len(lines))}/{len(lines)}] {pct}%"
                self._safe_addstr(0, max(0, w - len(indicator) - 1), indicator, curses.color_pair(6) | curses.A_BOLD)

            # Status bar
            bar = " q/Esc/Enter:back  j/k:scroll  g/G:top/bot  PgUp/PgDn:page"
            self._safe_addstr(h - 1, 0, bar[:w].ljust(w), curses.color_pair(6))

            self.stdscr.refresh()

            key = self.stdscr.getch()
            if key == -1:
                continue
            elif key in (ord('q'), 27, ord('\n')):
                break
            elif key in (ord('j'), curses.KEY_DOWN):
                scroll = min(scroll + 1, max_scroll)
            elif key in (ord('k'), curses.KEY_UP):
                scroll = max(scroll - 1, 0)
            elif key in (ord('g'), curses.KEY_HOME):
                scroll = 0
            elif key in (ord('G'), curses.KEY_END):
                scroll = max_scroll
            elif key == curses.KEY_NPAGE:
                scroll = min(scroll + visible, max_scroll)
            elif key == curses.KEY_PPAGE:
                scroll = max(scroll - visible, 0)
            elif key == curses.KEY_RESIZE:
                h, w = self.stdscr.getmaxyx()
                max_scroll = max(0, len(lines) - (h - 3))
                scroll = min(scroll, max_scroll)

    def _prompt_search(self):
        h, w = self.stdscr.getmaxyx()
        self._safe_addstr(h - 1, 0, "/".ljust(w), curses.color_pair(6))
        self.stdscr.move(h - 1, 1)
        curses.curs_set(1)

        query = ""
        while True:
            ch = self.stdscr.getch()
            if ch == -1:
                continue
            elif ch == ord('\n'):
                break
            elif ch == 27:  # Esc
                query = ""
                break
            elif ch in (curses.KEY_BACKSPACE, 127, 8):
                query = query[:-1]
                self._safe_addstr(h - 1, 0, ("/" + query).ljust(w), curses.color_pair(6))
                self.stdscr.move(h - 1, 1 + len(query))
            elif 32 <= ch < 127:
                query += chr(ch)
                self._safe_addstr(h - 1, 0, ("/" + query).ljust(w), curses.color_pair(6))
                self.stdscr.move(h - 1, 1 + len(query))
        curses.curs_set(0)
        self.search_query = query
        self.apply_filters()

    def _next_search_match(self):
        if not self.search_query or not self.filtered:
            return
        q = self.search_query.lower()
        start = self.cursor + 1
        for i in range(len(self.filtered)):
            idx = (start + i) % len(self.filtered)
            e = self.filtered[idx]
            if q in (e.description or "").lower() or q in (e.command or "").lower():
                self.cursor = idx
                self._fix_scroll()
                return


ANSI_COLORS = {
    "Bash": "\033[36m",    # cyan
    "Read": "\033[32m",    # green
    "Glob": "\033[32m",
    "Grep": "\033[32m",
    "Write": "\033[33m",   # yellow
    "Edit": "\033[33m",
    "Agent": "\033[35m",   # magenta
    "Skill": "\033[35m",
}
ANSI_RESET = "\033[0m"
ANSI_BOLD = "\033[1m"
ANSI_DIM = "\033[2m"
ANSI_RED = "\033[31m"


def print_table(store: LogStore, tool_filter: Optional[str], since: Optional[str], search: Optional[str], show_diff: bool = False):
    """Non-interactive table output for environments without a TTY."""
    # Resolve time filter
    time_delta = None
    if since:
        since_map = {name.lower(): td for name, td in TIME_FILTERS if td is not None}
        if since.lower() in since_map:
            time_delta = since_map[since.lower()]
        else:
            # Try parsing as minutes
            try:
                time_delta = timedelta(minutes=float(since))
            except ValueError:
                print(f"Unknown time filter: {since}. Use 5m, 15m, 1h, 4h, or a number of minutes.", file=sys.stderr)
                sys.exit(1)

    # Resolve tool filter
    if tool_filter:
        enabled = set(t.strip() for t in tool_filter.split(","))
    else:
        enabled = set(store.tool_names)

    entries = store.filter(enabled, time_delta)

    if search:
        q = search.lower()
        entries = [e for e in entries if q in (e.description or "").lower()
                   or q in (e.command or "").lower()
                   or q in (e.tool_name or "").lower()]

    if not entries:
        print("No matching entries.")
        return

    # Oldest first (newest at bottom) for terminal output
    entries.reverse()

    # Determine if stdout supports color
    use_color = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()

    # Print header
    hdr = f"{'#':>4}  {'Time':<10} {'Tool':<8} {'Description'}"
    if use_color:
        print(f"{ANSI_BOLD}{hdr}{ANSI_RESET}")
        print(f"{ANSI_DIM}{'─' * 70}{ANSI_RESET}")
    else:
        print(hdr)
        print("─" * 70)

    for i, entry in enumerate(entries):
        num = f"{i + 1:>4}"
        time_s = f"{entry.time_str:<10}"
        tool_s = f"{entry.tool_name:<8}"
        desc = entry.description or ""

        if use_color:
            tc = ANSI_COLORS.get(entry.tool_name, "")
            err = ANSI_RED if (entry.exit_code is not None and entry.exit_code != 0) else ""
            print(f"{err}{num}{ANSI_RESET}  {time_s} {tc}{ANSI_BOLD}{tool_s}{ANSI_RESET} {err}{desc}{ANSI_RESET}")
        else:
            print(f"{num}  {time_s} {tool_s} {desc}")

        # Show command detail on the next line (skip if it just repeats the description)
        detail = entry.command or entry.pattern
        if detail and detail != desc and not (desc or "").endswith(detail):
            if use_color:
                print(f"      {ANSI_DIM}  └ {detail}{ANSI_RESET}")
            else:
                print(f"        └ {detail}")

        # Show diff for Edit entries when --diff is set
        if show_diff and (entry.old_string is not None or entry.new_string is not None):
            import difflib
            old_lines = (entry.old_string or "").splitlines()
            new_lines = (entry.new_string or "").splitlines()
            diff = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=1))
            diff_body = [d for d in diff if not d.startswith("---") and not d.startswith("+++")]
            for d in diff_body:
                if use_color:
                    if d.startswith("+"):
                        print(f"        \033[32m{d}{ANSI_RESET}")
                    elif d.startswith("-"):
                        print(f"        {ANSI_RED}{d}{ANSI_RESET}")
                    elif d.startswith("@@"):
                        print(f"        {ANSI_DIM}{d}{ANSI_RESET}")
                    else:
                        print(f"        {ANSI_DIM}{d}{ANSI_RESET}")
                else:
                    print(f"        {d}")

        # Blank line between entries
        if i < len(entries) - 1:
            print()

    # Print summary
    tool_counts = {}
    for e in entries:
        tool_counts[e.tool_name] = tool_counts.get(e.tool_name, 0) + 1
    summary_parts = [f"{name}: {count}" for name, count in sorted(tool_counts.items())]
    print()
    if use_color:
        print(f"{ANSI_DIM}Total: {len(entries)} entries  ({', '.join(summary_parts)}){ANSI_RESET}")
    else:
        print(f"Total: {len(entries)} entries  ({', '.join(summary_parts)})")


def main():
    parser = argparse.ArgumentParser(description="Hindsight — Claude Code tool-use log viewer")
    parser.add_argument("--session", "-s", help="Session ID (default: current)")
    parser.add_argument("--log-dir", default=str(LOG_DIR), help="Log directory")
    parser.add_argument("--tool", "-t", help="Filter by tool name(s), comma-separated (e.g. Bash,Edit)")
    parser.add_argument("--since", help="Time filter: 5m, 15m, 1h, 4h, or minutes as a number")
    parser.add_argument("--search", help="Search filter on descriptions/commands")
    parser.add_argument("--diff", "-d", action="store_true", help="Show diffs for Edit entries")
    parser.add_argument("--tui", action="store_true", help="Force interactive TUI mode")
    args = parser.parse_args()

    log_dir = Path(args.log_dir)
    if not log_dir.exists():
        print(f"Log directory {log_dir} does not exist yet. Run some tools first.", file=sys.stderr)
        sys.exit(1)

    path = find_session(args.session)
    if not path.exists():
        print(f"No log file found at {path}. Run some tools first.", file=sys.stderr)
        sys.exit(1)

    store = LogStore(path)

    # Use TUI if forced, or if we have a real terminal and no CLI filters
    use_tui = args.tui
    has_cli_filters = args.tool or args.since or args.search or args.diff
    if not use_tui and not has_cli_filters:
        try:
            if os.isatty(sys.stdin.fileno()) and os.isatty(sys.stdout.fileno()):
                use_tui = True
        except Exception:
            pass

    if use_tui:
        def run_app(stdscr):
            # Show session picker if no explicit session was given
            if not args.session:
                summaries = summarize_sessions(log_dir)
                if len(summaries) > 1:
                    picker = SessionPicker(stdscr, summaries)
                    selected = picker.run()
                    if selected is None:
                        return  # user cancelled
                    nonlocal store
                    store = LogStore(selected)
            TUI(stdscr, store).run()
        try:
            curses.wrapper(run_app)
        except curses.error:
            # Fallback if curses can't initialize (no TTY)
            print_table(store, args.tool, args.since, args.search, args.diff)
    else:
        print_table(store, args.tool, args.since, args.search, args.diff)


if __name__ == "__main__":
    main()
