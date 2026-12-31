#!/usr/bin/env python
"""Install/uninstall the sushi-bar status line into ~/.claude/settings.json
(or $CLAUDE_CONFIG_DIR/settings.json).

A Claude Code plugin cannot contribute a main status line directly (only the
`agent` and `subagentStatusLine` keys are accepted from plugin settings), so this
helper wires the bundled ``statusline.py`` into the user's own settings.json.

Install:   python install.py --plugin-root "<CLAUDE_PLUGIN_ROOT>" [--ascii]
Uninstall: python install.py --uninstall

Install backs up a `statusLine` block that isn't ours to a sidecar file so
uninstall can restore it. Re-running install after a plugin update just refreshes
the path; it leaves that backup, and any other key of the block, alone. Uninstall
touches only a block that is ours.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

# Where Claude Code reads its settings: CLAUDE_CONFIG_DIR moves them.
CONFIG = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
SETTINGS = os.path.join(CONFIG, "settings.json")
BACKUP = os.path.join(CONFIG, ".statusline-sushi-backup.json")


def _fwd(path: str) -> str:
    return path.replace("\\", "/")


def _load(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        print(f"ERROR: {path} is not valid JSON ({e}); refusing to touch it.")
        sys.exit(1)


def _save(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def _script(status_line) -> str:
    """The statusline.py a `statusLine` block runs, quoted as `install` does, or ""."""
    cmd = status_line.get("command") if isinstance(status_line, dict) else None
    found = re.search(r'"([^"]+/statusline\.py)"', cmd) if isinstance(cmd, str) else None
    return found.group(1) if found else ""


def _is_ours(status_line) -> bool:
    """Whether a `statusLine` block is one that `install` wrote.

    The script's name can't tell: `statusline.py` is what people call their own.
    """
    script = _script(status_line)
    if not script:
        return False
    try:
        with open(script, encoding="utf-8", errors="replace") as fh:
            return "sushi-bar status line" in fh.read(400)
    except OSError:  # an old version's folder is gone after a plugin update
        return "/plugins/cache/sushi-bar/" in script


def _version(script: str) -> tuple[int, ...]:
    """The version of the plugin folder `script` is in; () if it can't be told."""
    try:
        with open(os.path.join(os.path.dirname(script), ".claude-plugin", "plugin.json"),
                  encoding="utf-8") as fh:
            return tuple(int(n) for n in json.load(fh)["version"].split("."))
    except Exception:  # the folder is gone, or it isn't a plugin's
        return ()


def install(plugin_root: str, ascii_mode: bool) -> None:
    script = _fwd(os.path.join(plugin_root, "statusline.py"))
    if not os.path.isfile(script):
        print(f"ERROR: bundled statusline.py not found at {script}")
        sys.exit(1)

    py = _fwd(sys.executable or "python")
    prefix = "SUSHI_STATUSLINE_ASCII=1 " if ascii_mode else ""
    command = f'{prefix}"{py}" "{script}"'

    settings = _load(SETTINGS)

    existing = settings.get("statusLine")
    block = {}
    if _is_ours(existing):  # ours is no one's previous status line
        ours, theirs = _version(script), _version(_script(existing))
        if ours and ours < theirs:
            # Every session shares settings.json, but one opened before a plugin
            # update still runs the old install.py, and would undo it for them all.
            print("Kept the installed sushi-bar status line {}: this session still has {} loaded.".format(
                *(".".join(map(str, v)) for v in (theirs, ours))))
            print("Run /reload-plugins, then /statusline:install again if you still need to. "
                  "To go back to the older one, run /statusline:uninstall first.")
            return
        block = existing  # with the user's own `refreshInterval`, `padding` and the like
    elif existing:
        _save(BACKUP, existing)
        print(f"Backed up your previous status line to {_fwd(BACKUP)}")

    settings["statusLine"] = {**block, "type": "command", "command": command}
    _save(SETTINGS, settings)
    print("Installed sushi-bar status line.")
    print(f"  settings.json statusLine.command = {command}")


def uninstall() -> None:
    settings = _load(SETTINGS)
    current = settings.get("statusLine")
    if current and not _is_ours(current):
        print("The current status line isn't sushi-bar's; left it alone.")
        return
    if os.path.exists(BACKUP):
        with open(BACKUP, "r", encoding="utf-8") as fh:
            settings["statusLine"] = json.load(fh)
        _save(SETTINGS, settings)
        os.remove(BACKUP)
        print("Restored your previous status line from backup.")
    else:
        if settings.pop("statusLine", None) is not None:
            _save(SETTINGS, settings)
            print("Removed the sushi-bar status line (no prior status line to restore).")
        else:
            print("No status line was set; nothing to do.")


def main() -> None:
    # The paths printed may hold any character; a piped stdout on Windows defaults
    # to the ANSI code page, and raising there would stop halfway through install.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--plugin-root")
    ap.add_argument("--ascii", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    if args.uninstall:
        uninstall()
        return
    if not args.plugin_root:
        print("ERROR: --plugin-root is required for install.")
        sys.exit(1)
    install(args.plugin_root, args.ascii)


if __name__ == "__main__":
    main()
