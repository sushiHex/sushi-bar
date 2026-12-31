# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

A third-party Claude Code plugin marketplace: four independent plugins under `plugins/`, no build step, no shared code. Users install from GitHub, so what lands on `main` is what they get.

## Commands

```
python scripts/validate_manifests.py                 # the only thing CI runs: manifests + Python syntax
python -m pytest plugins/statusline -q               # a few seconds
python -m pytest plugins/statusline/test_statusline.py::test_plain_xhigh_is_unchanged   # one test
python -m pytest plugins/ultrareview-slice -q        # minutes: real git worktrees and subprocesses
python plugins/statusline/shimmer.py --frames 8      # diffable output without a TTY
```

- CI does **not** run the tests. Run them locally before calling a change done.
- The ultrareview-slice tests are independent, so split them and run the parts side by side (about a minute): `-k "FindingLimit or CloudAuth or LaunchBilling"`, then `test_build_slices.py::Slices` with `-k "clean or cloud"` and with `-k "not clean and not cloud"`.
- `snip` and `prose` have no automated tests. `snip` needs a real Windows desktop and Pillow; `prose` is measured by the method in `plugins/prose/TUNING.md`.

## Releasing a plugin

- The version lives in two files that must match, or CI fails: the plugin's `.claude-plugin/plugin.json` and its entry in `.claude-plugin/marketplace.json`.
- What a plugin does is described in four places: those two manifests, the root `README.md`, and the plugin's own `README.md`. Update all that apply.
- Commit subjects are `<plugin> <version>: <what changed>`, or `<plugin>: <what changed>` without a version bump.
- All text is LF (`.gitattributes`).

## Architecture

Slash commands are markdown files whose `` !`...` `` line runs a bundled script through `${CLAUDE_PLUGIN_ROOT}`; the rest of the file tells Claude what to do with the output. They pin `model: sonnet` and `effort: low` so they stay fast without touching the session's settings.

In command and skill files `$0` is the first argument, `$1` the second. Claude Code substitutes them anywhere in the text, so write prices as `5 USD`, never with a dollar sign and a digit.

### statusline

- A plugin can't contribute a main status line, so `/statusline:install` runs `install.py`, which writes a `statusLine` block into the user's `settings.json` (in `~/.claude`, or `$CLAUDE_CONFIG_DIR`), backing up one that isn't ours. That block holds the **versioned plugin cache path**: repo edits don't reach a running status line until the plugin is updated and `/statusline:install` is run again. Sessions share that file but load plugins separately, so `install.py` refuses to replace a newer version with its own.
- `statusline.py` runs on every render, in every open session at once. Keep it standard-library only, spawn no processes (the branch is read from `.git/HEAD`), and keep time and memory bounded whatever the input size.
- Every input field is optional. A missing one drops its segment; nothing may raise, because an exception leaves no bar at all.
- Ultracode is a toggle of its own, independent of the effort level, and has no field in the status-line input. `ultracode_active` infers it from the last toggle `/effort` printed in the session transcript, then from the `ultracode` setting. `/effort` has several wordings for it (see `_TOGGLE`); check them against real transcripts when Claude Code changes. Only a `user` record whose `message.content` is a **string** counts: tool results carry a list, and without that check the bar reads its own output back.
- Transcripts can reach gigabytes. Never read one whole; track positions as byte offsets, not text offsets (CRLF).

### ultrareview-slice

- `SKILL.md` is the agent-facing procedure and `build_slices.py` the engine (`build_slice.py` is the single-slice variant). Behaviour, flags and refusals are described in both, so change them together.
- A slice is a worktree on `ultra/slice-N` with two scaffolding commits: the base removes the slice's files, the next restores them. The diff against the base is then exactly the slice, and the tree equals the base ref, which is why `collect` can apply `--fix` edits as patches. Scaffolding is never pushed.
- State lives in the target repo's git common dir (`ultra-slices.json`, `ultra-findings/`, `ultra-patches/`, `ultra-cloud/`) and is written before each step, so a crash can be resumed or cleaned.
- **Billing guards are the safety boundary.** Never run `launch`; never run `cloud` without the user's explicit go. Tests put a recording stub named `claude` on `PATH`, so a broken guard can't bill. Keep any new launch test behind that stub.

### prose

- Each output style is one markdown file in `output-styles/` with `keep-coding-instructions: true`: styles change replies to the user, never code, paths, error text or in-repo docs.
- Read `TUNING.md` before editing `vonnegut.md`. It logs edits that looked right and measured worse. Scores compare only within a batch, so judge a change against the current version in the same batch.

### snip

- `snip.py` is Windows-only (tkinter overlay, Win32 through `ctypes`, PowerShell for the clipboard) and doubles as a standalone CLI. The box, screen and window commands pass `--print-path --spec="$0"` (with `=`, so a first word starting with a dash isn't taken for an option), where the spec is `3s` (delay), `3` (count) or the start of the user's question.
- Overlay geometry uses `+{vx}+{vy}` on purpose, so a negative origin renders as `+-1920`. `{vx:+d}` would misplace it on a left or top monitor.
