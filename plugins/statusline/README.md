# statusline

A richer Claude Code status line, in one row:

```
⎇ master  Opus 4.8 high  128k ▒▒░░░░░░ 1M  ⧗ 7% 4h · 86% 2d  ~/repos/fonts
```

| Segment | Shows |
|---|---|
| `⎇ master` | git branch (preceded by the session name only when it differs from the dir) |
| `Opus 4.8 high` | current model + reasoning effort (`low`/`medium`/`high`/`xhigh`/`max`), plus a purple `ultracode` while that is on and `⚡fast` while fast mode is on |
| `Opus 4.8 high STELI5` | …and the active output style, when one is set. `default` earns no slot; a plugin style (`prose:STELI5`) shows just the leaf |
| `128k ▒▒░░░░░░ 1M` | context window: tokens used · a dithered gray gauge · capacity (derived from the window size for every model) |
| `⧗ 7% 4h · 86% 2d` | subscription usage limits: 5-hour & 7-day, each % used + time-to-reset (green → yellow → red) |
| `~/repos/fonts` | working directory (at the end) |

It also keeps the terminal/tab **title** set to the session name.

## Install

```
/plugin marketplace add sushiHex/sushi-bar
/plugin install statusline@sushi-bar
/statusline:install
```

`/statusline:install` writes the `statusLine` block into your `~/.claude/settings.json`
(or `$CLAUDE_CONFIG_DIR/settings.json`), pointing at the bundled script, and backs up any status line you already had. Restart the
session — or wait for the next render — to see it.

Pure-ASCII variant (glyph-free) for terminals/fonts without the box/branch glyphs:
```
/statusline:install ascii
```

Remove it (restores your previous status line if there was one):
```
/statusline:uninstall
```

## Notes

- **The 5h/7d usage trackers appear only on Claude.ai Pro/Max, and only after the session's
  first API response** — that data isn't in the status-line input until then. Every segment is
  optional, so it renders cleanly without it.
- **Reasoning effort shows only for models that have it.** Claude Code omits it for Opus 4.0/4.1,
  Sonnet 4.x, Haiku 4.5 and claude-3-*, so the segment drops out rather than showing a made-up
  default. **`⚡fast` appears only while fast mode is on** — nothing is added when it's off.
- **`ultracode` is shown in purple beside the effort level**, as in `high ultracode`. It is a toggle
  of its own that works at any level, and the status-line input carries no field for it. Needs
  Claude Code 2.1.284 or later; before that, ultracode was an effort level and shows as `xhigh`.

  It is read from the **session transcript**. `/effort` prints its result, and that output is
  persisted as a plain user record:

  ```
  {"type":"user","message":{"role":"user",
   "content":"<local-command-stdout>Ultracode on (this session only): ..."}}
  ```

  The last such record is what the session is running, whether it came from
  `/effort ultracode [on|off]` or from the slider. A record counts only when it is a `user` record
  whose `content` is a **string**: a tool result carries a *list* of blocks, and without that check
  the bar reads its own output back the moment anything greps the transcript for this message.

  The transcript can reach gigabytes and this runs on every render, so the byte offset and last
  value are cached per transcript in `~/.claude/sushi-bar-effort/` and only appended bytes are
  scanned. The first look searches backwards from the end in small chunks, so memory stays at
  about a megabyte. It takes about a quarter of a second per render and resumes in the next one;
  until it finds a record or reaches the start, the setting below decides. A file that shrank is
  searched afresh, since it was rewritten.

  Without a toggle in the transcript, the `ultracode` setting decides (local → project → user).
  Two cases can't be seen: a session started with `claude --effort ultracode` shows no label, and a
  resumed session goes by the last toggle in its transcript.
- A plugin can't contribute a main status line directly, so `/statusline:install` is how it gets
  wired in. After you **update** the plugin, run `/reload-plugins`, then `/statusline:install` again
  to refresh the path. Once is enough, since all sessions share it. A session that still has an older
  version loaded won't replace a newer one (from 1.2.2 on).
- Git branch is read straight from `.git/HEAD` — no `git` process spawned per render.

**Requirements:** Python 3.9+ (`python` or `python3` on PATH). Cross-platform.
