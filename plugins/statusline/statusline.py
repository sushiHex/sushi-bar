#!/usr/bin/env python
"""sushi-bar status line for Claude Code.

Renders one line:  session · dir · git branch │ model │ context bar │ 5h/7d usage.

Reads the status-line JSON on stdin (schema per the Claude Code 2.1.x binary) and
prints an ANSI-colored line. Also emits an OSC title escape so the terminal/tab title
stays set. Every field is optional and rendered defensively — a missing field just
drops its segment, so it degrades cleanly on any platform or Claude tier.

Cross-platform. No third-party deps. Set SUSHI_STATUSLINE_ASCII=1 for a glyph-free
(pure-ASCII) rendering on terminals/fonts that lack the box/branch glyphs.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time

# Claude Code runs this with stdout defaulting to the host console codepage
# (e.g. cp1252 on Windows), which can't encode the box/glyph characters below.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ASCII = bool(os.environ.get("SUSHI_STATUSLINE_ASCII"))
if ASCII:
    BAR_F, BAR_E, BR_PRE, CLK, FAST, DOT = "#", "-", "", "", "fast", "/"
else:
    BAR_F, BAR_E, BR_PRE, CLK, FAST, DOT = "▒", "░", "⎇ ", "⧗ ", "⚡fast", "·"

CYAN, GREY, WHITE, GREEN, YELLOW, RED, MAGENTA, BLUE = (
    "96", "90", "97", "92", "93", "91", "95", "94",
)
MODEL_GRAY = "38;5;245"  # medium gray, matching Claude Code's dim hint text (e.g. "(shift+tab to cycle)")
# Ultracode's own colour in Claude Code's dark themes, rgb(175,135,255) — the
# nearest 256-colour cell.
ULTRA = "38;5;141"
LGRAY = "37"  # light gray — the context %, one step below bright white


def c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m"


SEP = "  "  # two spaces between elements — no divider; color already separates them


def sev_color(pct: float) -> str:
    """Green < 50, yellow < 80, red >= 80. Used for the usage-limit trackers."""
    if pct >= 80:
        return RED
    if pct >= 50:
        return YELLOW
    return GREEN


# Context-bar: a flat, quiet gauge. Fill uses the same medium gray as the model
# name (MODEL_GRAY); the empty track is a dimmer gray. No fullness-based shading.
GRAY_TRACK = "38;5;237"


def read_json() -> dict:
    try:
        # Claude Code writes UTF-8, but Windows opens a piped stdin in the ANSI code
        # page: an accented folder name would then match no branch and no transcript.
        return json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except Exception:
        return {}


def git_branch(cwd: str) -> str:
    """Read the branch from .git/HEAD without spawning git. Handles worktrees (.git file)."""
    try:
        # As git does, look upwards: the session may sit in a subfolder of the repo.
        while not os.path.exists(os.path.join(cwd, ".git")):
            parent = os.path.dirname(cwd)
            if parent == cwd:
                return ""
            cwd = parent
        gitpath = os.path.join(cwd, ".git")
        if os.path.isfile(gitpath):  # worktree: '.git' is a file 'gitdir: <path>'
            with open(gitpath, "r", encoding="utf-8", errors="replace") as fh:
                line = fh.readline().strip()
            if not line.startswith("gitdir:"):
                return ""
            gitdir = line.split(":", 1)[1].strip()
            if not os.path.isabs(gitdir):
                gitdir = os.path.normpath(os.path.join(cwd, gitdir))
            head = os.path.join(gitdir, "HEAD")
        else:
            head = os.path.join(gitpath, "HEAD")
        with open(head, "r", encoding="utf-8", errors="replace") as fh:
            ref = fh.readline().strip()
        if ref.startswith("ref:"):  # whole: feature/login and fix/login are two branches
            return ref[len("ref:"):].strip().removeprefix("refs/heads/")
        return ref[:7] if ref else ""  # detached HEAD -> short sha
    except Exception:
        return ""


def short_dir(path: str) -> str:
    home = os.path.expanduser("~")
    try:
        if path and os.path.normcase(path).startswith(os.path.normcase(home)):
            path = "~" + path[len(home):]
    except Exception:
        pass
    return (path or "").replace("\\", "/")


def bar(pct: float, width: int = 8) -> str:
    pct = max(0.0, min(100.0, pct))
    filled = int(round(pct / 100 * width))
    return c(MODEL_GRAY, BAR_F * filled) + c(GRAY_TRACK, BAR_E * (width - filled))


def fmt_reset(resets_at) -> str:
    try:
        delta = float(resets_at) - time.time()
    except Exception:
        return ""
    if delta <= 0:
        return "now"
    mins = delta / 60
    if mins < 60:
        return f"{int(mins)}m"
    hours = mins / 60
    if hours < 24:
        return f"{int(round(hours))}h"
    return f"{int(round(hours / 24))}d"


def fmt_tokens(n: float) -> str:
    """Compact token count: 128000 -> '128k', 1200000 -> '1.2M'."""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1000:
        return f"{round(n / 1000)}k"
    return str(int(round(n)))


def quota_seg(window: dict) -> str:
    if not isinstance(window, dict):
        return ""
    pct = window.get("used_percentage")
    if pct is None:
        return ""
    reset = fmt_reset(window.get("resets_at"))
    tail = f" {reset}" if reset else ""
    # No 5h/7d label — the reset window (minutes/hours vs days) implies which is which.
    # No parens — the reset is dim gray, already visually distinct from the colored %.
    return c(sev_color(pct), f"{int(round(pct))}%") + c(GREY, tail)


def config_dir() -> str:
    """Claude Code's own folder: ~/.claude, unless CLAUDE_CONFIG_DIR moves it."""
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


# One small state file per transcript, so sessions open side by side don't evict
# each other's position and send every render back to the start of the file.
_EFFORT_DIR = os.path.join(config_dir(), "sushi-bar-effort")

# With the quote that opens the JSON string: `content` must start with the tag.
_EFFORT_NEEDLE = b'"<local-command-stdout>'

# What `/effort` prints from Claude Code 2.1.284 on: "Ultracode on (this session
# only): ...", "Ultracode off. ...", or from its slider "Set effort level to high
# (...): ... · Ultracode on". A level without that ending leaves ultracode as it was.
# Older versions printed "Set effort level to ultracode", which isn't read: it was
# for that session only, and a newer version has started the session anew since.
_TOGGLE = re.compile(r"<local-command-stdout>(?:Ultracode (on|off)\b"
                     r"|Set effort level to .*\WUltracode (on|off)</local-command-stdout>)", re.S)

_CHUNK = 1 << 18       # bytes held in memory at a time
_MAX_RECORD = 1 << 16  # how far to look for either end of a line; /effort's are under 1 KB
_STEP = 1 << 24        # older bytes searched between saves
_BUDGET = 0.25         # seconds a render may spend on older bytes


def _read(fh, start: int, end: int) -> bytes:
    fh.seek(start)
    return fh.read(end - start)


def _complete_end(fh, lo: int, hi: int) -> int:
    """Where the last complete line in [lo, hi) ends; `lo` if there is none.

    What follows is a record still being written, left for the next pass. One
    already longer than _MAX_RECORD is no /effort record, so nothing waits for
    it: otherwise every render would read it again.
    """
    start = max(lo, hi - _MAX_RECORD)
    cut = _read(fh, start, hi).rfind(b"\n")
    if cut >= 0:
        return start + cut + 1
    return lo if start == lo else hi


def _line_around(fh, buf: bytes, base: int, hit: int, widen: bool = True) -> tuple[int, bytes]:
    """(start, line) for the line holding `buf[hit]`; `buf` was read at `base`.

    A line that runs past `buf` is looked for up to _MAX_RECORD each way. One
    longer than that comes back empty, with the start of what was looked at.
    """
    head, tail = buf.rfind(b"\n", 0, hit) + 1, buf.find(b"\n", hit)
    if tail >= 0 and (head or not base):
        return base + head, buf[head:tail]
    if not widen:
        return base + head, b""
    at = base + hit
    base = max(0, at - _MAX_RECORD)
    return _line_around(fh, _read(fh, base, at + _MAX_RECORD), base, at - base, False)


def _toggle_in(line: bytes) -> str:
    """"on" or "off" if `line` is an /effort record that says so, else "".

    A record counts only when it is a `user` record whose `message.content` is
    a STRING. `/effort` writes its output that way; a tool result carries a
    LIST of blocks and an assistant turn is not a user record. Without both
    checks the bar reads its own output back - grepping a transcript for this
    message puts the message in that transcript.
    """
    if b"Ultracode o" not in line:  # most command output; not worth parsing
        return ""
    try:
        rec = json.loads(line.decode("utf-8", "replace"))
        content = rec["message"]["content"] if rec["type"] == "user" else None
    except Exception:
        return ""
    found = _TOGGLE.match(content) if isinstance(content, str) else None
    return found.group(1) or found.group(2) if found else ""


def _newest_toggle(fh, lo: int, hi: int) -> str:
    """What the last ultracode toggle whose tag starts in [lo, hi) says, or "".

    Searches backwards, so the newest record ends the search, and in chunks, so
    memory stays flat however large the file or any one line in it. Each chunk
    is read far enough past its end to hold a tag that straddles it.
    """
    over = len(_EFFORT_NEEDLE) - 1
    while hi > lo:
        start = max(lo, hi - _CHUNK)
        buf = _read(fh, start, hi + over)
        hi = start
        hit = buf.rfind(_EFFORT_NEEDLE)
        while hit >= 0:
            head, line = _line_around(fh, buf, start, hit)
            toggle = _toggle_in(line)
            if toggle:
                return toggle
            # Go on before this line: a tool result can quote the tag hundreds
            # of times, and each line is worth reading and parsing only once.
            hi = min(start, head)
            hit = buf.rfind(_EFFORT_NEEDLE, 0, max(0, head - start))
    return ""


def _load_effort(cache: str, path: str, size: int) -> dict | None:
    """The saved state for `path`, or None to start again."""
    try:
        with open(cache, encoding="utf-8") as fh:
            state = json.load(fh)
        offset, back = state["offset"], state["back"]
        if (state["path"] == path and state["ultracode"] in ("on", "off", "")
                and isinstance(offset, int) and isinstance(back, int)
                # A file that shrank is a rewritten one; its offset means nothing.
                and 0 <= back <= offset <= size):
            return state
    except Exception:
        pass
    return None


def _save_effort(cache: str, state: dict) -> None:
    tmp = f"{cache}.{os.getpid()}.tmp"
    try:
        os.makedirs(_EFFORT_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, cache)
    except OSError:
        # Windows refuses the replace while another render has the file open.
        # The read still stands; only the next one repeats some of it.
        try:
            os.remove(tmp)
        except OSError:
            pass


def _prune_effort() -> None:
    """Drop the state of transcripts that are gone, and temp files left behind."""
    try:
        entries = list(os.scandir(_EFFORT_DIR))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.name.endswith(".tmp"):
                stale = time.time() - entry.stat().st_mtime > 3600
            else:
                with open(entry.path, encoding="utf-8") as fh:
                    stale = not os.path.exists(json.load(fh)["path"])
            if stale:
                os.remove(entry.path)
        except Exception:
            continue


def transcript_ultracode(path: str) -> str:
    """Whether `/effort` last turned ultracode "on" or "off" here, or "".

    This is the only observable that tracks an interactive toggle. Claude Code
    sends no ultracode field to a status line and never writes the toggle to
    disk, but the command's own output is persisted to the transcript, and the
    last one is what the session is running.

    The state kept between renders is `offset`, the end of the bytes already
    searched; `ultracode`, the newest found; and `back`, the start of them. A first
    look at a huge transcript works backwards from the end for up to _BUDGET
    seconds, and `back` is where the next render resumes. It is saved at every
    step because Claude Code kills a render that a newer one overtakes. Until a
    record is found or `back` reaches 0, the answer is unknown.

    Positions are bytes: text mode on Windows collapses CRLF to LF, so a text
    length falls short of the real offset.
    """
    if not path:
        return ""
    try:
        size = os.path.getsize(path)
    except (OSError, ValueError):  # ValueError: a NUL in the path
        return ""

    key = hashlib.sha256(path.encode("utf-8", "replace")).hexdigest()[:16]
    cache = os.path.join(_EFFORT_DIR, f"{key}.json")
    state = _load_effort(cache, path, size)
    if state and state["offset"] == size and not state["back"]:
        return state["ultracode"]

    try:
        with open(path, "rb") as fh:
            if state is None:
                _prune_effort()
                end = _complete_end(fh, 0, size)
                state = {"path": path, "offset": end, "ultracode": "", "back": end}
            else:
                end = _complete_end(fh, state["offset"], size)
                toggle = _newest_toggle(fh, state["offset"], end)
                state["offset"] = end
                if toggle:
                    state["ultracode"], state["back"] = toggle, 0
            _save_effort(cache, state)

            deadline = time.monotonic() + _BUDGET
            while state["back"]:
                lo = max(0, state["back"] - _STEP)
                state["ultracode"] = _newest_toggle(fh, lo, state["back"])
                state["back"] = 0 if state["ultracode"] else lo
                _save_effort(cache, state)
                if time.monotonic() >= deadline:
                    break
    except OSError:
        pass  # what was read before the failure still stands
    return state["ultracode"] if state else ""


def settings_ultracode(project: str) -> bool:
    """Whether a settings file in force for `project` enables ultracode.

    Claude Code's own precedence: project-local overrides project, which
    overrides user. The first file that *mentions* the key decides — absent is
    not the same as false, or an unrelated project settings.json would veto the
    user's setting.
    """
    candidates = (
        os.path.join(project, ".claude", "settings.local.json"),
        os.path.join(project, ".claude", "settings.json"),
        os.path.join(config_dir(), "settings.json"),
    )
    for path in candidates:
        try:
            with open(path, encoding="utf-8") as fh:
                value = json.load(fh).get("ultracode")
        except Exception:
            # Unreadable or malformed settings must not take the whole line
            # down; a status line that raises leaves no bar at all.
            continue
        if isinstance(value, bool):
            return value
    return False


def ultracode_active(effort: str, project: str, transcript: str = "") -> bool:
    """Whether ultracode is on in this session, whatever its effort level.

    Claude Code sends no ultracode field to a status line, so this is inference
    from what is reachable: the last toggle `/effort` printed, or without one
    the `ultracode` setting. The transcript comes first because a toggle
    overrides the setting and is written nowhere else.

    A model that reports no effort level can't run ultracode at all.

    Two gaps remain. `claude --effort ultracode` leaves no trace to read. And a
    resumed session goes by the last toggle in its transcript, though a toggle
    is only for the session it was made in.
    """
    if not effort:
        return False
    toggle = transcript_ultracode(transcript)
    return toggle == "on" if toggle else settings_ultracode(project)


def main() -> None:
    render(read_json())


def render(d: dict) -> None:
    ws = d.get("workspace") or {}
    cwd = ws.get("current_dir") or d.get("cwd") or os.getcwd()

    base = os.path.basename(cwd.rstrip("/\\"))
    name = d.get("session_name") or base or "claude"
    # Strip any "(...)" suffix — the capacity is shown separately as the total-size
    # element next to the bar. "Opus 4.8 (1M context)" -> "Opus 4.8"; "Sonnet 5" -> "Sonnet 5".
    model = ((d.get("model") or {}).get("display_name") or "").split(" (")[0].strip()
    # Reasoning effort: low | medium | high | xhigh | max. Only present for models that
    # support it (absent on Opus 4.0/4.1, Sonnet 4.x, Haiku 4.5, claude-3-*), so it
    # simply drops out rather than rendering a misleading default.
    effort = str((d.get("effort") or {}).get("level") or "").strip()
    # Ultracode is a toggle of its own beside the level, with no field here. See
    # ultracode_active for what it is inferred from and where that stops.
    # Its settings are those of the folder Claude Code was started in, even after a cd.
    ultra = ultracode_active(effort, ws.get("project_dir") or cwd, str(d.get("transcript_path") or ""))
    # Fast mode is a toggle (/fast) — shown only while it's on, never as "off".
    fast = bool(d.get("fast_mode"))
    # Output style reshapes every reply, so it belongs next to effort. "default"
    # is the stock behaviour and earns no slot. A plugin style arrives namespaced
    # ("prose:STELI5"); the prefix is install detail rather than session state, so
    # only the leaf is shown.
    style = str((d.get("output_style") or {}).get("name") or "").strip()
    style = "" if style.lower() == "default" else style.rsplit(":", 1)[-1].strip()
    cw = d.get("context_window") or {}
    ctx = cw.get("used_percentage")
    cw_size = cw.get("context_window_size")
    rl = d.get("rate_limits") or {}
    branch = git_branch(cwd)

    # OSC title (kept for tab identification) — written first, not part of the visible line.
    sys.stdout.write(f"\033]0;Claude: {name}\007")

    segs: list[str] = []

    # Identity first: session name (only when it differs from the dir's basename) + git branch.
    ident = []
    if name != base:
        ident.append(c(CYAN, name))
    if branch:
        ident.append(c(CYAN, f"{BR_PRE}{branch}"))
    if ident:
        segs.append(" ".join(ident))

    if model or style:
        # Effort, fast mode and output style ride with the model as one unit
        # (single space, not SEP) and sit a shade dimmer, so the model name stays
        # the primary read. Each drops out independently when unset, so a default
        # session still renders just the model.
        seg = c(MODEL_GRAY, model) if model else ""
        # Ultracode takes the colour Claude Code itself gives it: it changes what
        # the session does, not only how hard it thinks.
        for colour, extra in ((GREY, effort), (ULTRA, "ultracode" if ultra else ""),
                              (GREY, FAST if fast else ""), (GREY, style)):
            if extra:
                seg = f"{seg} {c(colour, extra)}" if seg else c(colour, extra)
        segs.append(seg)

    if ctx is not None:
        try:
            pct = float(ctx)
            if cw_size:
                # current size · bar · total size — usage on the left (where the bar fills), capacity on the right.
                total = c(LGRAY, fmt_tokens(float(cw_size)))
                current = c(LGRAY, fmt_tokens(pct / 100 * float(cw_size)))
                segs.append(f"{current} {bar(pct)} {total}")
            else:
                segs.append(f"{bar(pct)} {c(LGRAY, f'{int(round(pct))}%')}")
        except (TypeError, ValueError):
            pass

    quotas = [q for q in (quota_seg(rl.get("five_hour")),
                          quota_seg(rl.get("seven_day"))) if q]
    if quotas:
        segs.append((c(GREY, CLK) if CLK else "") + c(GREY, f" {DOT} ").join(quotas))

    # Working directory, at the end.
    segs.append(c(GREY, short_dir(cwd)))

    sys.stdout.write(SEP.join(segs))


if __name__ == "__main__":
    main()
