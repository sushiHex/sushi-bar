"""Reading the live ultracode toggle out of the session transcript.

Claude Code sends no ultracode field to a status line and an interactive
`/effort` toggle is never written to settings. But the command's own output is
persisted to the transcript as a plain user record:

    {"type":"user","message":{"role":"user",
     "content":"<local-command-stdout>Ultracode on (this session only): ..."}}

The last such record is what the session is running.

The trap: a tool result quoting that text would be a false positive. Real
records carry `content` as a STRING; tool results carry a LIST of blocks. The
reader requires the string form.
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import sys
import tracemalloc

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import statusline as sl  # noqa: E402


TAG = "<local-command-stdout>"


def _printed(text: str) -> str:
    """A record of what a slash command printed."""
    return json.dumps({
        "type": "user",
        "message": {"role": "user", "content": f"{TAG}{text}</local-command-stdout>"},
    })


def _cmd(toggle: str) -> str:
    return _printed({
        "on": "Ultracode on (this session only): dynamic workflows on every task. "
              "Effort stays high.",
        "off": "Ultracode off. Effort stays high. And some more words to match its length.",
    }[toggle])


def _tool_result_quoting(toggle: str) -> str:
    """What one of my own greps looks like — same text, list content."""
    return json.dumps({
        "type": "user",
        "message": {
            "role": "user",
            "content": [{
                "type": "tool_result",
                "tool_use_id": "toolu_x",
                "content": f"{TAG}Ultracode {toggle}",
            }],
        },
    })


def _chat(text: str) -> str:
    return json.dumps({"type": "assistant",
                       "message": {"role": "assistant", "content": text}})


@pytest.fixture
def transcript(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text("", encoding="utf-8")

    def append(*lines: str):
        with path.open("a", encoding="utf-8") as fh:
            for line in lines:
                fh.write(line + "\n")

    return path, append


@pytest.fixture(autouse=True)
def _fresh_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "_EFFORT_DIR", str(tmp_path / "effort"))


def test_no_effort_command_reads_as_unknown(transcript):
    path, append = transcript
    append(_chat("hello"))

    assert sl.transcript_ultracode(str(path)) == ""


def test_the_last_toggle_wins(transcript):
    path, append = transcript
    append(_cmd("on"), _chat("..."), _cmd("off"))

    assert sl.transcript_ultracode(str(path)) == "off"


def test_ultracode_is_read_when_it_is_last(transcript):
    path, append = transcript
    append(_cmd("off"), _cmd("off"), _cmd("on"))

    assert sl.transcript_ultracode(str(path)) == "on"


def test_a_tool_result_quoting_the_text_is_ignored(transcript):
    """The trap. Grepping for this string puts it in the transcript; without
    the string/list distinction the bar would read its own output."""
    path, append = transcript
    append(_cmd("off"), _tool_result_quoting("on"))

    assert sl.transcript_ultracode(str(path)) == "off"


def test_assistant_prose_quoting_the_text_is_ignored(transcript):
    path, append = transcript
    append(_cmd("off"),
           _chat(TAG + "Ultracode on"))

    assert sl.transcript_ultracode(str(path)) == "off"


# As Claude Code printed them: /effort ultracode, /effort ultracode off, the slider.
@pytest.mark.parametrize("printed, toggle", [
    ("Ultracode on (this session only): dynamic workflows on every task. Effort stays xhigh.", "on"),
    ("Ultracode off. Effort stays high.", "off"),
    ("Set effort level to xhigh (saved as your default for new sessions): Deeper reasoning than "
     "high, just below maximum (on supported models) \u00b7 Ultracode on", "on"),
    ("Set effort level to high (saved as your default for new sessions): Comprehensive "
     "implementation with extensive testing and documentation \u00b7 Ultracode off", "off"),
])
def test_every_wording_of_the_toggle_is_read(transcript, printed, toggle):
    path, append = transcript
    append(_cmd("off" if toggle == "on" else "on"), _printed(printed))

    assert sl.transcript_ultracode(str(path)) == toggle


@pytest.mark.parametrize("printed", [
    "Set effort level to high (saved as your default for new sessions): Comprehensive",
    # Before 2.1.284, when it was a level and lasted for that session only.
    "Set effort level to ultracode (this session only): xhigh + dynamic workflow orchestration",
    "Set model to Opus 5.6. Ultracode on",
    "Set effort level to high (this session only): Ultracode on request only",
])
def test_other_output_leaves_the_toggle_as_it_was(transcript, printed):
    path, append = transcript
    append(_printed(printed))
    assert sl.transcript_ultracode(str(path)) == ""

    append(_cmd("off"), _printed(printed))
    assert sl.transcript_ultracode(str(path)) == "off"


def test_a_missing_transcript_reads_as_unknown(tmp_path):
    assert sl.transcript_ultracode(str(tmp_path / "gone.jsonl")) == ""


def test_a_malformed_line_does_not_break_the_read(transcript):
    path, append = transcript
    append(_cmd("on"), '{not json, "' + TAG + "Ultracode off")

    assert sl.transcript_ultracode(str(path)) == "on"


# ── the incremental read ─────────────────────────────────────────────────


@pytest.fixture
def reads(monkeypatch):
    """Every (start, end) byte range read from a transcript."""
    ranges = []
    real = sl._read

    def spy(fh, start, end):
        ranges.append((start, end))
        return real(fh, start, end)

    monkeypatch.setattr(sl, "_read", spy)
    return ranges


def test_sessions_side_by_side_each_read_only_what_was_appended(tmp_path, reads):
    """One shared slot made every render of every session a cold read."""
    paths = [tmp_path / "a.jsonl", tmp_path / "b.jsonl"]
    for path, toggle in zip(paths, ("on", "off")):
        path.write_text(_cmd(toggle) + "\n" + (_chat("x" * 500) + "\n") * 50,
                        encoding="utf-8")
        assert sl.transcript_ultracode(str(path)) == toggle

    for _ in range(3):
        for path, toggle in zip(paths, ("on", "off")):
            before = path.stat().st_size
            with path.open("a", encoding="utf-8") as fh:
                fh.write(_chat("more talk") + "\n")
            reads.clear()
            assert sl.transcript_ultracode(str(path)) == toggle
            assert reads and min(start for start, _end in reads) >= before


def test_nothing_new_means_nothing_is_read(transcript, reads):
    path, append = transcript
    append(_chat("no effort command here"))
    assert sl.transcript_ultracode(str(path)) == ""

    reads.clear()
    assert sl.transcript_ultracode(str(path)) == ""
    assert reads == []


def test_memory_stays_flat_on_a_large_transcript(transcript):
    """Records of 8 MB, so one line is far larger than a chunk too."""
    path, append = transcript
    append(_cmd("on"), *[_chat("x" * (8 << 20))] * 4)

    tracemalloc.start()
    try:
        assert sl.transcript_ultracode(str(path)) == "on"
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 2 << 20


def test_a_line_quoting_the_mark_many_times_is_read_once(transcript, reads):
    """One read per mark turned a 1 MB transcript into 1.5 GB of reads."""
    path, append = transcript
    block = {"type": "tool_result", "content": TAG + "Ultracode on"}
    line = json.dumps({"type": "user", "message": {"role": "user", "content": [block] * 600}})
    append(_cmd("off"), *[line] * 20)

    assert sl.transcript_ultracode(str(path)) == "off"
    assert sum(end - start for start, end in reads) < 4 * path.stat().st_size


def test_a_mark_straddling_a_boundary_is_found_on_one_side(monkeypatch):
    """Every alignment, for the edge between two chunks and for the one between
    two steps of a first look: exactly one of the two ranges claims the mark."""
    monkeypatch.setattr(sl, "_CHUNK", 64)
    data = (_cmd("off") + "\n" + "x" * 200 + "\n").encode("utf-8")
    fh = io.BytesIO(data)
    for edge in range(len(data) + 1):
        sides = [sl._newest_toggle(fh, 0, edge), sl._newest_toggle(fh, edge, len(data))]
        assert sorted(sides) == ["", "off"], edge


def test_a_huge_first_read_is_spread_over_renders(transcript, reads, monkeypatch):
    path, append = transcript
    append(_cmd("on"), *[_chat("x" * 1000)] * 40)
    monkeypatch.setattr(sl, "_CHUNK", 1000)
    monkeypatch.setattr(sl, "_MAX_RECORD", 2000)
    monkeypatch.setattr(sl, "_STEP", 10_000)
    monkeypatch.setattr(sl, "_BUDGET", 0)

    seen = []
    for _ in range(6):
        reads.clear()
        seen.append(sl.transcript_ultracode(str(path)))
        assert sum(end - start for start, end in reads) < path.stat().st_size / 2

    assert seen[0] == ""
    assert seen[-1] == "on"


def test_a_command_during_the_backfill_wins(transcript, monkeypatch):
    path, append = transcript
    append(_cmd("on"), *[_chat("x" * 1000)] * 40)
    monkeypatch.setattr(sl, "_STEP", 10_000)
    monkeypatch.setattr(sl, "_BUDGET", 0)
    assert sl.transcript_ultracode(str(path)) == ""

    append(_cmd("off"))

    assert [sl.transcript_ultracode(str(path)) for _ in range(6)] == ["off"] * 6


@pytest.mark.parametrize("cut", [120, None], ids=["mid-record", "only the newline missing"])
@pytest.mark.parametrize("seen_before", [False, True])
def test_an_unfinished_last_line_is_left_for_the_next_pass(transcript, cut, seen_before):
    path, append = transcript
    append(_cmd("off"))
    if seen_before:
        assert sl.transcript_ultracode(str(path)) == "off"
    record = _cmd("on")
    cut = cut or len(record)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(record[:cut])
    assert sl.transcript_ultracode(str(path)) == "off"

    with path.open("a", encoding="utf-8") as fh:
        fh.write(record[cut:] + "\n")
    assert sl.transcript_ultracode(str(path)) == "on"


def test_a_long_unfinished_line_is_not_read_again_every_render(transcript, reads):
    path, append = transcript
    append(_cmd("on"))
    assert sl.transcript_ultracode(str(path)) == "on"
    with path.open("a", encoding="utf-8") as fh:
        fh.write("x" * (3 * sl._MAX_RECORD))
    assert sl.transcript_ultracode(str(path)) == "on"

    reads.clear()
    assert sl.transcript_ultracode(str(path)) == "on"
    assert reads == []

    append("", _cmd("off"))
    assert sl.transcript_ultracode(str(path)) == "off"


@pytest.mark.parametrize("broken", [
    {"ultracode": None}, {"ultracode": "high"}, {"offset": 1.5}, {"offset": "9"}, {"back": -1}, {"path": 3}, "not json",
])
def test_a_damaged_state_file_is_started_over(transcript, broken):
    """Raising here would leave no status line at all."""
    path, append = transcript
    append(_cmd("on"))
    sl.transcript_ultracode(str(path))
    state_file = pathlib.Path(sl._EFFORT_DIR, os.listdir(sl._EFFORT_DIR)[0])
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state_file.write_text(broken if isinstance(broken, str) else json.dumps({**state, **broken}),
                          encoding="utf-8")

    assert sl.transcript_ultracode(str(path)) == "on"


def test_a_path_the_system_rejects_reads_as_unknown():
    assert sl.transcript_ultracode("a\0b") == ""


def test_a_failed_replace_still_returns_the_toggle(transcript, monkeypatch):
    """Windows refuses it while another render has the state file open."""
    def refuse(*_a):
        raise PermissionError

    path, append = transcript
    append(_cmd("on"))
    monkeypatch.setattr(sl.os, "replace", refuse)

    assert sl.transcript_ultracode(str(path)) == "on"
    assert os.listdir(sl._EFFORT_DIR) == []


def test_only_the_state_of_a_deleted_transcript_is_dropped(tmp_path):
    paths = [tmp_path / f"{name}.jsonl" for name in ("gone", "live", "new")]
    for path in paths:
        path.write_text(_cmd("on") + "\n", encoding="utf-8")
    for path in paths[:2]:
        sl.transcript_ultracode(str(path))
    paths[0].unlink()

    sl.transcript_ultracode(str(paths[2]))

    kept = {json.loads(p.read_text(encoding="utf-8"))["path"]
            for p in pathlib.Path(sl._EFFORT_DIR).iterdir()}
    assert kept == {str(paths[1]), str(paths[2])}


def test_a_later_change_is_picked_up_incrementally(transcript):
    path, append = transcript
    append(_cmd("off"))
    assert sl.transcript_ultracode(str(path)) == "off"

    append(_cmd("on"))
    assert sl.transcript_ultracode(str(path)) == "on"


def test_the_remembered_value_survives_when_nothing_new_arrives(transcript):
    path, append = transcript
    append(_cmd("on"))
    assert sl.transcript_ultracode(str(path)) == "on"

    assert sl.transcript_ultracode(str(path)) == "on"


def test_a_shrunken_transcript_is_rescanned_from_the_start(transcript):
    """A different session, or a rewritten file. Reading from a stale offset
    would return whatever bytes happened to be there."""
    path, append = transcript
    append(_cmd("on"), _chat("x" * 400))
    assert sl.transcript_ultracode(str(path)) == "on"

    path.write_text(_cmd("off") + "\n", encoding="utf-8")

    assert sl.transcript_ultracode(str(path)) == "off"


def test_switching_transcripts_does_not_reuse_the_other_cache(transcript, tmp_path):
    path, append = transcript
    append(_cmd("on"))
    assert sl.transcript_ultracode(str(path)) == "on"

    other = tmp_path / "other.jsonl"
    other.write_text(_cmd("off") + "\n", encoding="utf-8")

    assert sl.transcript_ultracode(str(other)) == "off"


# ── how it feeds the label ───────────────────────────────────────────────


@pytest.mark.parametrize("setting", [True, False])
@pytest.mark.parametrize("printed, expected", [
    (_cmd("on"), True),
    (_cmd("off"), False),
    (_printed("Set effort level to high (this session only): blah"), None),
], ids=["on", "off", "only a level"])
def test_a_toggle_beats_settings_and_a_level_does_not(tmp_path, monkeypatch, setting, printed, expected):
    """A toggle writes nothing to settings, so a settings file can only ever be
    staler than the transcript. Picking a level says nothing about ultracode."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "settings.json").write_text(json.dumps({"ultracode": setting}), encoding="utf-8")
    t = tmp_path / "s.jsonl"
    t.write_text(printed + "\n", encoding="utf-8")

    assert sl.ultracode_active("high", str(tmp_path / "proj"), str(t)) is (
        setting if expected is None else expected)
