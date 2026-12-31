"""Tests for the sushi-bar status line.

Run with:  python -m pytest plugins/statusline/test_statusline.py
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import install as installer  # noqa: E402
import statusline as sl  # noqa: E402


@pytest.fixture(autouse=True)
def _no_env_override(monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_EFFORT_LEVEL", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project dir with a .claude/, and HOME pointed somewhere empty."""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(sl.os.path, "expanduser", lambda p: str(home) if p == "~" else p)
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)

    def write(where: str, **keys):
        target = {
            "user": home / ".claude" / "settings.json",
            "project": proj / ".claude" / "settings.json",
            "local": proj / ".claude" / "settings.local.json",
        }[where]
        target.write_text(json.dumps(keys), encoding="utf-8")

    return proj, write


# ── ultracode and the effort level ────────────────────────────────────────


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
def test_ultracode_stays_on_at_any_level(project, monkeypatch, effort):
    """Its own toggle since Claude Code 2.1.284. CLAUDE_CODE_EFFORT_LEVEL sets
    only the level, and never accepts "ultracode"."""
    proj, write = project
    write("user", ultracode=True)
    monkeypatch.setenv("CLAUDE_CODE_EFFORT_LEVEL", effort)

    assert sl.ultracode_active(effort, str(proj)) is True


def test_a_missing_effort_rules_ultracode_out(project):
    """Models without reasoning effort send no level at all."""
    proj, write = project
    write("user", ultracode=True)

    assert sl.ultracode_active("", str(proj)) is False


# ── settings precedence ──────────────────────────────────────────────────


def test_user_settings_enable_it(project):
    proj, write = project
    write("user", ultracode=True)

    assert sl.ultracode_active("xhigh", str(proj)) is True


def test_project_settings_beat_user_settings(project):
    proj, write = project
    write("user", ultracode=True)
    write("project", ultracode=False)

    assert sl.ultracode_active("xhigh", str(proj)) is False


def test_local_settings_beat_project_settings(project):
    proj, write = project
    write("project", ultracode=False)
    write("local", ultracode=True)

    assert sl.ultracode_active("xhigh", str(proj)) is True


def test_a_file_without_the_key_defers_to_the_next(project):
    """Absent is not false. A project settings.json that says nothing about
    ultracode must not veto the user's setting."""
    proj, write = project
    write("user", ultracode=True)
    write("project", model="opus")

    assert sl.ultracode_active("xhigh", str(proj)) is True


def test_no_settings_anywhere_means_no(project):
    proj, _write = project

    assert sl.ultracode_active("xhigh", str(proj)) is False


def test_settings_come_from_where_claude_was_started(project):
    """Not from the subfolder the session has moved to since."""
    proj, write = project
    write("project", ultracode=True)
    out = _render({
        "model": {"display_name": "Opus 5"},
        "workspace": {"current_dir": str(proj / "src"), "project_dir": str(proj)},
        "effort": {"level": "high"},
    })

    assert f"\033[{sl.ULTRA}multracode" in out


def test_unreadable_settings_do_not_raise(project):
    """A statusline that throws leaves the user with no bar at all."""
    proj, _write = project
    (proj / ".claude" / "settings.json").write_text("{not json", encoding="utf-8")

    assert sl.ultracode_active("xhigh", str(proj)) is False


def test_a_non_boolean_value_is_ignored(project):
    proj, write = project
    write("user", ultracode="yes")

    assert sl.ultracode_active("xhigh", str(proj)) is False


# ── rendering ────────────────────────────────────────────────────────────


def _render(payload) -> str:
    import io

    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        sl.render(payload)
    finally:
        sys.stdout = old
    return buf.getvalue()


def test_ultracode_shows_in_purple_beside_the_level(project):
    """Matching Claude Code's own effortUltra colour, rgb(175,135,255)."""
    proj, write = project
    write("user", ultracode=True)
    out = _render({
        "model": {"display_name": "Opus 5"},
        "workspace": {"current_dir": str(proj)},
        "effort": {"level": "high"},
        "fast_mode": True,
    })

    assert (f"\033[{sl.GREY}mhigh\033[0m \033[{sl.ULTRA}multracode\033[0m "
            f"\033[{sl.GREY}m{sl.FAST}\033[0m") in out


def test_plain_xhigh_is_unchanged(project):
    proj, _w = project
    out = _render({
        "model": {"display_name": "Opus 5"},
        "workspace": {"current_dir": str(proj)},
        "effort": {"level": "xhigh"},
    })

    assert "xhigh" in out
    assert "ultracode" not in out
    assert f"\033[{sl.ULTRA}m" not in out


def test_the_ascii_variant_is_pure_ascii(tmp_path):
    _git_head(tmp_path, "main")
    payload = {"model": {"display_name": "Opus 5"}, "effort": {"level": "high"}, "fast_mode": True,
               "workspace": {"current_dir": str(tmp_path)},
               "context_window": {"used_percentage": 40, "context_window_size": 200000},
               "rate_limits": {"five_hour": {"used_percentage": 1}, "seven_day": {"used_percentage": 2}}}
    out = subprocess.run([sys.executable, sl.__file__], input=json.dumps(payload).encode(),
                         capture_output=True, check=True,
                         env={**os.environ, "SUSHI_STATUSLINE_ASCII": "1"}).stdout

    assert b"1%" in out and b"2%" in out
    assert out.isascii()


def _git_head(folder: pathlib.Path, ref: str) -> None:
    (folder / ".git").mkdir(parents=True)
    (folder / ".git" / "HEAD").write_text(f"ref: refs/heads/{ref}\n", encoding="utf-8")


def test_the_branch_shows_in_a_subfolder_of_the_repo(tmp_path):
    _git_head(tmp_path / "repo", "trunk")
    deep = tmp_path / "repo" / "src" / "pkg"
    deep.mkdir(parents=True)

    assert sl.git_branch(str(deep)) == "trunk"
    assert sl.git_branch(str(tmp_path / "repo")) == "trunk"


def test_a_branch_name_with_a_slash_is_shown_whole(tmp_path):
    _git_head(tmp_path / "repo", "feature/login")

    assert sl.git_branch(str(tmp_path / "repo")) == "feature/login"


def test_user_settings_follow_claude_config_dir(project, tmp_path, monkeypatch):
    proj, write = project
    write("user", ultracode=False)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "settings.json").write_text('{"ultracode": true}', encoding="utf-8")
    assert sl.settings_ultracode(str(proj)) is False

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "work"))

    assert sl.settings_ultracode(str(proj)) is True


def test_input_is_read_as_utf8_whatever_the_code_page(tmp_path):
    """Windows opens a piped stdin in the ANSI code page; Claude Code writes UTF-8."""
    folder = tmp_path / "Jos\u00e9 \u6771"
    _git_head(folder, "trunk")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
    env["PYTHONIOENCODING"] = "cp1252"
    payload = json.dumps({"workspace": {"current_dir": str(folder)}}, ensure_ascii=False)
    out = subprocess.run([sys.executable, sl.__file__], input=payload.encode("utf-8"),
                         capture_output=True, env=env, check=True).stdout.decode("utf-8")

    assert folder.name in out
    assert "trunk" in out


# ── install and uninstall ────────────────────────────────────────────────

THEIRS = {"type": "command", "command": "python ~/.claude/statusline.py"}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A throwaway settings.json; returns (write, read) for its statusLine."""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(installer, "SETTINGS", str(path))
    monkeypatch.setattr(installer, "BACKUP", str(tmp_path / "backup.json"))

    def write(block):
        path.write_text(json.dumps({"statusLine": block}), encoding="utf-8")

    return write, lambda: json.loads(path.read_text(encoding="utf-8")).get("statusLine")


PLUGIN = str(pathlib.Path(sl.__file__).parent)


def test_a_users_own_statusline_py_is_backed_up_and_restored(settings):
    write, read = settings
    write(THEIRS)

    installer.install(PLUGIN, False)
    assert read() != THEIRS
    installer.install(PLUGIN, True)  # again, as after a plugin update
    installer.uninstall()

    assert read() == THEIRS


def test_reinstalling_keeps_the_users_own_keys(settings):
    write, read = settings
    installer.install(PLUGIN, False)
    write({**read(), "refreshInterval": 5, "padding": 1})

    installer.install(PLUGIN, True)

    assert read()["refreshInterval"] == 5 and read()["padding"] == 1
    assert read()["command"].startswith("SUSHI_STATUSLINE_ASCII=1 ")


@pytest.fixture
def versions(tmp_path):
    """Plugin folders as the cache holds them, one per version."""
    def folder(version: str) -> str:
        root = tmp_path / "statusline" / version
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": version}), encoding="utf-8")
        (root / "statusline.py").write_bytes(pathlib.Path(sl.__file__).read_bytes())
        return str(root)

    return folder


def test_a_session_with_an_older_version_loaded_does_not_undo_an_update(settings, versions, capsys):
    """Seen live: one install moved every session to the new version, and 18
    seconds later the same command in another session moved them all back."""
    _write, read = settings
    old, new = versions("1.9.0"), versions("1.10.0")  # numbers, not text: "1.9" > "1.10"
    installer.install(new, False)
    before = read()
    capsys.readouterr()

    installer.install(old, True)

    assert read() == before
    out = capsys.readouterr().out
    assert "Kept" in out and "1.10.0" in out and "1.9.0" in out and "/reload-plugins" in out


def test_updating_reinstalling_and_going_back_on_purpose_all_work(settings, versions):
    _write, read = settings
    old, new = versions("1.9.0"), versions("1.10.0")
    for root in (old, new, new):
        installer.install(root, False)
        assert installer._fwd(root) in read()["command"]

    installer.uninstall()
    installer.install(old, False)

    assert installer._fwd(old) in read()["command"]


def test_a_newer_version_whose_folder_is_gone_is_replaced(settings, versions):
    """Keeping it would leave no status line at all."""
    write, read = settings
    write({"type": "command", "command": '"C:/py.exe" "C:/u/.claude/plugins/cache/sushi-bar/statusline/99.0.0/statusline.py"'})
    old = versions("1.9.0")

    installer.install(old, False)

    assert installer._fwd(old) in read()["command"]


def test_install_writes_where_claude_code_reads(tmp_path):
    """In a child process: the paths are worked out on import."""
    home, work = tmp_path / "home", tmp_path / "\u6771"  # not in the ANSI code page either
    home.mkdir()
    work.mkdir()
    (work / "settings.json").write_text(json.dumps({"statusLine": THEIRS}), encoding="utf-8")
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_CONFIG_DIR": str(work),
           "PYTHONIOENCODING": "cp1252"}
    subprocess.run([sys.executable, installer.__file__, "--plugin-root", PLUGIN], env=env,
                   capture_output=True, check=True)

    assert PLUGIN.replace("\\", "/") in (work / "settings.json").read_text(encoding="utf-8")
    assert not (home / ".claude").exists()


def test_uninstall_leaves_a_status_line_that_is_not_ours(settings, tmp_path):
    write, read = settings
    own = tmp_path / "sushi-bar" / "statusline.py"
    own.parent.mkdir()
    own.write_text("print('mine')", encoding="utf-8")
    quoted = {"type": "command", "command": f'python "{own.as_posix()}"'}
    for block in (THEIRS, quoted):
        write(block)
        installer.uninstall()
        assert read() == block


def test_uninstall_removes_ours_after_its_version_is_gone(settings):
    write, read = settings
    write({"type": "command", "command": 'SUSHI_STATUSLINE_ASCII=1 "C:/py.exe" '
           '"C:/u/.claude/plugins/cache/sushi-bar/statusline/0.0.1/statusline.py"'})

    installer.uninstall()

    assert read() is None
