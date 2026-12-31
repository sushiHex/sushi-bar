"""Offline checks for the billing guards, collect and clean.
Run: python -I -B test_build_slices.py (no billed calls)."""

import argparse
import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_slices as bs  # noqa: E402


def fake_claude(folder: Path, status: dict) -> str:
    """A `claude auth status` stand-in: a script that prints the given JSON."""
    script = folder / "fake_claude.py"
    script.write_text(f"import sys\nprint({json.dumps(json.dumps(status))})\n", encoding="utf-8")
    if os.name == "nt":
        shim = folder / "fake_claude.cmd"
        shim.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="ascii")
        return str(shim)
    shim = folder / "fake_claude"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="ascii")
    shim.chmod(0o755)
    return str(shim)


class FindingLimit(unittest.TestCase):
    def test_accepts_all_and_positive_counts(self):
        self.assertEqual(bs.finding_limit("all"), "all")
        self.assertEqual(bs.finding_limit("7"), "7")

    def test_rejects_everything_else(self):
        for bad in ("0", "-3", "", "ALL", "1.5", "٣"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=bad):
                bs.finding_limit(bad)


class CloudAuth(unittest.TestCase):
    def check(self, status):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exe = fake_claude(folder, status)
            bs.verify_cloud_auth(exe, folder, dict(os.environ))

    def test_subscription_login_passes(self):
        self.check({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"})

    def test_api_key_and_third_party_are_refused(self):
        for status in ({"loggedIn": True, "authMethod": "api_key"},
                       {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "bedrock"},
                       {"loggedIn": False, "authMethod": "claude.ai"}):
            with self.assertRaises(SystemExit, msg=str(status)):
                self.check(status)

    def test_missing_executable_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                bs.verify_cloud_auth(str(Path(tmp) / "nope"), Path(tmp), dict(os.environ))


class LaunchBilling(unittest.TestCase):
    """`claude` on PATH is a recording stub, so a regressed guard can never bill."""

    def run_launch(self, *extra, finished_meanwhile=False, manifest=None, state=()):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, bindir, record = root / "repo", root / "bin", root / "calls.txt"
            bindir.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / ".git" / "ultra-slices.json").write_text(
                json.dumps({"build": "t", "base_ref": "x", "commit": "0" * 40, "slices": [
                    {"n": n, "worktree": str(repo), "branch": "b", "base": "0" * 40,
                     "head": "0" * 40, "files": [], "lines": 0}
                    for n in ((1, 2) if finished_meanwhile else (1,))], **(manifest or {})}),
                encoding="utf-8")
            # What a second launch leaves once it has run slice 2 to the end.
            started = repo / ".git" / "ultra-findings" / "t" / "slice-2.started"
            for name in state:
                started.parent.mkdir(parents=True, exist_ok=True)
                (started.parent / name).write_bytes(b"")
            stub = bindir / "claude_stub.py"
            stub.write_text(f"import sys\nopen({str(record)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                            + (f"open({str(started)!r}, 'w').close()\n" if finished_meanwhile else "")
                            + "print('{}')\n", encoding="utf-8")
            if os.name == "nt":
                (bindir / "claude.cmd").write_text(f'@"{sys.executable}" "{stub}" %*\n', encoding="ascii")
            else:
                shim = bindir / "claude"
                shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub}" "$@"\n', encoding="ascii")
                shim.chmod(0o755)
            env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""))
            result = subprocess.run([sys.executable, "-I", "-B", str(HERE / "build_slices.py"),
                                     "launch", "--repo", str(repo), "--trust-workspace", *extra],
                                    capture_output=True, text=True, encoding="utf-8", env=env)
            calls = record.read_text(encoding="utf-8").splitlines() if record.exists() else []
            return result, calls

    def test_launch_without_the_acknowledgement_never_reaches_claude(self):
        result, calls = self.run_launch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--billing usage-credits", result.stderr + result.stdout)
        self.assertEqual(calls, [])

    def test_launch_with_the_acknowledgement_reaches_claude(self):
        result, calls = self.run_launch("--billing", "usage-credits")
        self.assertEqual(len(calls), 1, result.stderr + result.stdout)
        self.assertTrue(calls[0].startswith("ultrareview "), calls)

    def test_a_slice_another_launch_finished_meanwhile_is_not_billed_again(self):
        result, calls = self.run_launch("--billing", "usage-credits", "--jobs", "1",
                                        finished_meanwhile=True)
        self.assertEqual(len(calls), 1, result.stdout)
        self.assertIn("slice 2: another launch already ran it", result.stdout)
        self.assertIn("failed: [2]", result.stdout)  # it left no findings

    def test_a_claim_left_by_a_killed_launch_is_named_and_not_billed(self):
        result, calls = self.run_launch("--billing", "usage-credits", "--rerun",
                                        state=("slice-1.started", "slice-1.running"))
        self.assertEqual(calls, [])
        self.assertRegex(result.stdout, r"delete .*slice-1\.running and launch again")

    def test_a_slice_that_was_never_built_stops_the_launch(self):
        for extra, manifest, says in ((("--slices", "1,9"), {}, "slices [9] don't exist"),
                                      ((), {"count": 3}, "before slices [2, 3] were finished")):
            result, calls = self.run_launch("--billing", "usage-credits", *extra, manifest=manifest)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(says, result.stderr)
            self.assertEqual(calls, [])


class Slices(unittest.TestCase):
    """A throwaway repo of two one-file slices, without any `claude`."""

    TEXT = "".join(f"line {i}\n" for i in range(10))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        self.git(None, "init", "-q", "-b", "main", str(self.repo))
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self.git(self.repo, "config", key, value)
        for name in ("a.py", "b.py"):
            (self.repo / name).write_bytes(self.TEXT.encode())
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "init")
        self.plan = self.repo.parent / "plan.json"
        self.plan.write_text(json.dumps({"base_ref": "main", "max_lines": 10, "margin": 0}),
                             encoding="utf-8")

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout

    def tool(self, command, *extra):
        result = subprocess.run([sys.executable, "-I", "-B", str(HERE / "build_slices.py"), command,
                                 "--repo", str(self.repo), *extra],
                                capture_output=True, text=True, encoding="utf-8")
        return result.returncode, result.stdout + result.stderr

    def build(self):
        code, out = self.tool("build", "--plan", str(self.plan))
        self.assertEqual(code, 0, out)

    def worktree(self, n):
        return self.repo.parent / f"repo-ultra-{n}"

    def delete(self, folder):
        def writable(func, path, _exc):  # git's object files are read-only on Windows
            os.chmod(path, stat.S_IWRITE)
            func(path)
        shutil.rmtree(folder, onerror=writable)

    def test_the_same_edit_in_two_slices_is_collected(self):
        self.build()
        for n in (1, 2):
            (self.worktree(n) / "a.py").write_bytes(self.TEXT.replace("line 3", "fixed").encode())
        code, out = self.tool("collect")
        self.assertEqual(code, 0, out)
        self.assertIn("slice 2: applied", out)
        self.assertIn("fixed", self.git(self.repo, "show", "ultra/fixes:a.py"))
        self.assertIn("no slice has uncollected edits", self.tool("collect")[1])

    def test_an_edit_that_was_undone_does_not_stop_the_other_slices(self):
        self.build()
        (self.worktree(1) / "a.py").write_bytes(b"changed\n")
        self.git(self.worktree(1), "commit", "-qam", "fix")
        self.git(self.worktree(1), "revert", "--no-edit", "HEAD")
        (self.worktree(2) / "b.py").write_bytes(b"fixed\n")
        code, out = self.tool("collect")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git(self.repo, "show", "ultra/fixes:b.py"), "fixed\n")
        self.assertEqual(self.tool("clean")[0], 0)

    def test_edits_are_collected_byte_for_byte_whatever_the_git_config(self):
        for key, value in (("apply.whitespace", "error"), ("diff.context", "0")):
            self.git(self.repo, "config", key, value)
        self.build()
        edited = self.TEXT.replace("line 3", "fixed  ").replace("line 7\n", "").encode()
        (self.worktree(1) / "a.py").write_bytes(edited)
        code, out = self.tool("collect")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.repo.parent / "repo-ultra-fixes" / "a.py").read_bytes(), edited)

    def test_clean_finishes_after_a_worktree_folder_was_deleted(self):
        self.build()
        self.delete(self.worktree(1))
        code, out = self.tool("clean")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git(self.repo, "branch", "--list", "ultra/*"), "")

    def test_clean_keeps_an_edit_that_is_only_staged(self):
        self.build()
        file = self.worktree(1) / "a.py"
        original = file.read_bytes()
        file.write_bytes(b"fixed\n")
        self.git(self.worktree(1), "add", "a.py")
        file.write_bytes(original)
        code, out = self.tool("clean")
        self.assertNotEqual(code, 0)
        self.assertIn("edits not collected", out)
        self.assertTrue(self.worktree(1).exists())

    def test_clean_keeps_commits_whose_worktree_folder_was_deleted(self):
        self.build()
        (self.worktree(1) / "a.py").write_bytes(b"fixed\n")
        self.git(self.worktree(1), "commit", "-qam", "fix")
        self.delete(self.worktree(1))
        code, out = self.tool("clean")
        self.assertNotEqual(code, 0)
        self.assertIn("commits not collected", out)
        self.assertTrue(self.worktree(2).exists(), "it must check every slice before removing any")

    def test_clean_keeps_commits_of_an_unfinished_slice_whose_folder_was_deleted(self):
        self.build()
        self.git(self.worktree(1), "commit", "-q", "--allow-empty", "-m", "work")
        manifest = self.repo / ".git" / "ultra-slices.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["slices"][0]["head"] = None  # what an interrupted build leaves
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.delete(self.worktree(1))
        self.assertIn("commits not collected", self.tool("clean")[1])
        self.assertIn("work", self.git(self.repo, "log", "--format=%s", "ultra/slice-1"))

    @unittest.skipUnless(os.name == "nt", "elsewhere the user runs the sessions")
    def test_cloud_starts_each_slice_once_across_a_failed_launch(self):
        """Popen is intercepted for everything but git: no session can start."""
        self.git(self.repo, "remote", "add", "origin", "https://example.invalid/r.git")
        brief = self.repo.parent / "brief.md"
        brief.write_text("Look for bugs.", encoding="utf-8")
        started, failing = [], [True]
        real = subprocess.Popen

        def popen(argv, *args, **kwargs):
            if argv[0] == "git":
                return real(argv, *args, **kwargs)
            n = 1 if "slice-1.jsonl" in argv[-1] else 2
            if n == 2 and failing[0]:
                raise OSError("no console")
            started.append(n)

        def cloud(slices):
            args = argparse.Namespace(repo=self.repo, cwd=None, plan=self.plan, run="r", slices=slices,
                                      brief=brief, max_findings="all", dry_run=False, visible=False)
            with mock.patch("shutil.which", return_value="claude.exe"), \
                    mock.patch.object(bs, "verify_cloud_auth"), \
                    mock.patch.object(subprocess, "Popen", popen), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                bs.cloud(args)
            return out.getvalue()

        with self.assertRaisesRegex(SystemExit, "slice 2 did not start.*\\n.*--slices 2"):
            cloud(None)
        failing[0] = False
        cloud("2")
        self.assertEqual(started, [1, 2])

        # An overlapping launch read run.json while slice 2 was still planned.
        state = self.repo / ".git" / "ultra-cloud" / "r" / "run.json"
        data = json.loads(state.read_text(encoding="utf-8"))
        data["slices"][1]["status"] = "planned"
        state.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("another launch has it", cloud("2"))
        self.assertEqual(started, [1, 2])

    def cloud_dry_run(self, claude, slices, earlier=None, text="Look for bugs \u2192 report them."):
        """`cloud --dry-run` in this process: it returns before anything is spawned."""
        self.git(self.repo, "remote", "add", "origin", "https://example.invalid/r.git")
        brief = self.repo.parent / "brief.md"
        brief.write_bytes(text.encode("utf-8"))
        if earlier:
            commit = self.git(self.repo, "rev-parse", "HEAD").strip()
            folder = self.repo / ".git" / "ultra-cloud" / "r"
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps(
                {"run": "r", "commit": commit, "origin": "https://example.invalid/r.git",
                 "slices": [{"n": n, "files": [f], "status": s} for n, f, s in earlier]}),
                encoding="utf-8")
        args = argparse.Namespace(repo=self.repo, cwd=None, plan=self.plan, run="r", slices=slices,
                                  brief=brief, max_findings="all", dry_run=True, visible=False)
        with mock.patch("shutil.which", return_value=claude), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            bs.cloud(args)
        return out.getvalue()

    def test_cloud_takes_a_slice_an_interrupted_launch_never_reached(self):
        earlier = [(1, "a.py", "launched"), (2, "b.py", "planned")]
        self.assertIn("run r: 1 cloud session(s)", self.cloud_dry_run("claude.exe", "2", earlier))

    def test_cloud_refuses_a_slice_that_may_have_started(self):
        with self.assertRaisesRegex(SystemExit, r"already launched slice\(s\) \[1, 2\]"):
            self.cloud_dry_run("claude.exe", None, [(1, "a.py", "launched"), (2, "b.py", "launching")])

    def test_a_brief_that_starts_with_a_dash_is_not_taken_for_an_option(self):
        out = self.cloud_dry_run("claude.exe", "1", text="- Look for bugs.\n- Skip style.")
        self.assertIn("\n- Look for bugs.\n", out)
        self.assertFalse(out.split("\n", 1)[1].startswith("-"), out)  # after the count line

    def single(self, *extra):
        """build_slice.py on this repo; returns (exit code, output)."""
        result = subprocess.run([sys.executable, "-I", "-B", str(HERE / "build_slice.py"),
                                 "--repo", str(self.repo), "--worktree", str(self.repo.parent / "audit"),
                                 "--branch", "audit/x", "--base-ref", "main", *extra],
                                capture_output=True, text=True, encoding="utf-8")
        return result.returncode, result.stdout + result.stderr

    def test_a_submodule_among_the_chosen_paths_is_skipped(self):
        commit = self.git(self.repo, "rev-parse", "HEAD").strip()
        self.git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},lib/sub")
        self.git(self.repo, "commit", "-q", "-m", "submodule")
        code, out = self.single("lib", "a.py")
        self.assertEqual(code, 0, out)
        self.assertIn("skipped (not a file): lib/sub", out)
        self.assertIn("slice: 1 files", out)

    def test_rebuild_refuses_to_drop_committed_fixes(self):
        self.assertEqual(self.single("a.py")[0], 0)
        self.assertEqual(self.single("--rebuild", "b.py")[0], 0)  # scaffolding alone is no loss
        audit = self.repo.parent / "audit"
        (audit / "b.py").write_bytes(b"fixed\n")
        self.git(audit, "commit", "-qam", "fix")
        code, out = self.single("--rebuild", "a.py")
        self.assertNotEqual(code, 0)
        self.assertIn("has 1 commit(s) that no other branch has", out)
        self.assertEqual((audit / "b.py").read_bytes(), b"fixed\n")
        self.git(audit, "branch", "kept")  # as the message says
        code, out = self.single("--rebuild", "a.py")
        self.assertEqual(code, 0, out)
        (audit / "a.py").write_bytes(b"fixed\n")
        self.git(audit, "commit", "-qa", "--amend", "--no-edit")  # under the script's own subject
        self.assertIn("refusing to drop", self.single("--rebuild", "b.py")[1])

    @unittest.skipUnless(os.name == "nt", "batch files are a Windows matter")
    def test_cloud_refuses_a_batch_file_that_would_cut_the_prompt(self):
        with self.assertRaisesRegex(SystemExit, "batch file"):
            self.cloud_dry_run("C:/npm/claude.CMD", None)


if __name__ == "__main__":
    unittest.main()
