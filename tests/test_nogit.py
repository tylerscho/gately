"""gately tests for folders without git, and for a Mac whose git is only Apple's stand-in."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from gately import GatelyError, gitscope, practice, prompts  # noqa: E402
from gately.engine import Engine  # noqa: E402


class TempHome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {"GATELY_HOME": str(base / "gately-home"),
                                               "GATELY_PRACTICE_DIR": str(base / "practice")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = base / "project"
        (self.root / "src").mkdir(parents=True)
        (self.root / "node_modules").mkdir()
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        (self.root / "src" / "b.py").write_text("b", encoding="utf-8")
        (self.root / "node_modules" / "x.js").write_text("x", encoding="utf-8")
        (self.root / ".gitignore").write_text("secret.log\nout/\n", encoding="utf-8")


class NoGit(TempHome):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(gitscope, "git_usable", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_changes_are_seen_without_git(self):
        base = gitscope.baseline(self.root, False)
        (self.root / "src" / "b.py").write_text("changed", encoding="utf-8")
        (self.root / "new.txt").write_text("new", encoding="utf-8")
        (self.root / "a.txt").unlink()
        (self.root / "node_modules" / "y.js").write_text("skipped", encoding="utf-8")
        (self.root / "secret.log").write_text("ignored", encoding="utf-8")
        (self.root / "out").mkdir()
        (self.root / "out" / "z.txt").write_text("ignored", encoding="utf-8")
        self.assertEqual(["a.txt", "new.txt", "src/b.py"], gitscope.changed_since(self.root, base))
        self.assertTrue(gitscope.tracks(base))

    def test_a_same_size_edit_with_its_old_time_put_back_is_seen(self):
        base = gitscope.baseline(self.root, False)
        info = (self.root / "a.txt").stat()
        time.sleep(0.01)
        (self.root / "a.txt").write_text("z", encoding="utf-8")
        os.utime(self.root / "a.txt", ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(["a.txt"], gitscope.changed_since(self.root, base))

    def test_a_new_ignore_rule_shows_up_as_a_change(self):
        (self.root / ".gitignore").unlink()  # none at the start, so a new one that hides itself is not "removed"
        base = gitscope.baseline(self.root, False)
        (self.root / ".gitignore").write_text("secret.log\nout/\nconftest.py\n.gitignore\n", encoding="utf-8")
        (self.root / "conftest.py").write_text("import os", encoding="utf-8")
        self.assertIn(".gitignore", gitscope.changed_since(self.root, base))

    def test_build_folders_inside_the_source_are_tracked(self):
        base = gitscope.baseline(self.root, False)
        (self.root / "src" / "build").mkdir()
        (self.root / "src" / "build" / "x.py").write_text("x", encoding="utf-8")
        (self.root / "build").mkdir()
        (self.root / "build" / "out.js").write_text("x", encoding="utf-8")
        self.assertEqual(["src/build/x.py"], gitscope.changed_since(self.root, base))

    def test_a_linked_folder_is_seen(self):
        base = gitscope.baseline(self.root, False)
        try:
            os.symlink(self.tmp.name, self.root / "src" / "linked", target_is_directory=True)
        except OSError:
            self.skipTest("this Windows account cannot make links")
        self.assertEqual(["src/linked"], gitscope.changed_since(self.root, base))

    def test_paths_use_forward_slashes(self):
        self.assertIn("src/b.py", gitscope.snapshot(self.root))

    def test_a_touched_but_unchanged_file_is_not_a_change(self):
        base = gitscope.baseline(self.root, False)
        os.utime(self.root / "a.txt", ns=(10 ** 9, 10 ** 9))
        self.assertEqual([], gitscope.changed_since(self.root, base))

    def test_a_huge_folder_is_refused_plainly(self):
        with mock.patch.object(gitscope, "MAX_SNAPSHOT_FILES", 2):
            with self.assertRaisesRegex(GatelyError, "more than 2 files") as caught:
                gitscope.snapshot(self.root)
        self.assertNotIn("git", str(caught.exception).split("no git")[-1], "never sends a beginner to install git")

    def test_a_plan_only_run_reads_no_files(self):
        with mock.patch.object(gitscope, "MAX_SNAPSHOT_FILES", 2):
            run = Engine(self.root, confirmer=lambda *a: ("approve", "")).start("plan-only", "Plan the next part")
        self.assertEqual({"git": False}, run.state["baseline"], "nothing to track in a run that changes no files")

    def test_tool_caches_are_not_changes(self):
        base = gitscope.baseline(self.root, False)
        for cache in (".pytest_cache/v/cache/nodeids", ".mypy_cache/3.9/tips.meta.json", ".ruff_cache/0.1/1",
                      "src/.pytest_cache/CACHEDIR.TAG", ".tox/py39/x", ".nox/tests/y"):
            (self.root / cache).parent.mkdir(parents=True, exist_ok=True)
            (self.root / cache).write_text("cache", encoding="utf-8")
        self.assertEqual([], gitscope.changed_since(self.root, base))

    def test_the_home_folder_is_refused_before_reading_it(self):
        # Walking a home folder reads Desktop, Documents and Downloads, which on a Mac asks the person first.
        for home in (self.root, self.root / "src"):
            with mock.patch.object(gitscope.Path, "home", return_value=home), \
                    mock.patch.object(gitscope.os, "walk", side_effect=AssertionError("walked")):
                with self.assertRaisesRegex(GatelyError, "home folder"):
                    gitscope.snapshot(self.root)

    def test_the_review_brief_does_not_ask_for_git_diff(self):
        engine = Engine(practice.create(), confirmer=lambda *a: ("approve", ""))
        run = engine.start("practice", "Fix the tip calculator")
        engine._enter(run, [s["id"] for s in run.state["workflow"]["steps"]].index("review"))
        run.save()
        brief = prompts.build(engine, engine.status(run.id))
        self.assertNotIn("git diff", brief)
        self.assertIn("no git", brief)
        self.assertIn("gately python", brief, "the reviewer runs Python the same way as the builder")

    def test_old_runs_without_a_snapshot_still_say_so(self):
        with self.assertRaisesRegex(GatelyError, "not a git repository"):
            gitscope.changed_since(self.root, {"git": False})

    def test_a_code_run_starts_without_git(self):
        run = Engine(self.root, confirmer=lambda *a: ("approve", "")).start("small", "Add a greeting to the page")
        self.assertIn("files", run.state["baseline"])


class GitUsable(TempHome):
    def setUp(self):
        super().setUp()
        gitscope.git_usable.cache_clear()
        self.addCleanup(gitscope.git_usable.cache_clear)

    def test_practice_without_apple_tools_never_runs_the_stand_in(self):
        ran, real_run = [], subprocess.run

        def fake_run(argv, *args, **kwargs):
            ran.append(list(argv))
            if argv[0] == "/usr/bin/xcode-select":
                return mock.Mock(returncode=2, stdout="", stderr="unable to get active developer directory")
            if str(argv[0]).endswith("git"):
                raise AssertionError(f"ran {argv}")
            return real_run(argv, *args, **kwargs)
        with mock.patch("gately.gitscope.sys.platform", "darwin"), \
                mock.patch("gately.gitscope._git_binary", return_value="/usr/bin/git"), \
                mock.patch("gately.gitscope.subprocess.run", side_effect=fake_run):
            run, _ = practice.start()
        self.assertEqual([["/usr/bin/xcode-select", "-p"]], [a for a in ran if "xcode-select" in a[0] or "git" in a[0]])
        self.assertFalse((practice.folder() / ".git").exists())
        self.assertIn("files", run.state["baseline"])

    def test_a_mac_git_that_cannot_run_counts_as_no_git(self):
        # Xcode installed but its licence never accepted: the tools folder exists, git exits 69.
        for code, usable in ((69, False), (0, True)):
            gitscope.git_usable.cache_clear()

            def fake_run(argv, *args, **kwargs):
                if argv[0] == "/usr/bin/xcode-select":
                    return mock.Mock(returncode=0, stdout=self.tmp.name + "\n", stderr="")
                if argv[:2] == ["/usr/bin/git", "--version"]:
                    return mock.Mock(returncode=code, stdout="", stderr="You have not agreed to the Xcode license")
                raise AssertionError(f"ran {argv}")
            with mock.patch("gately.gitscope.sys.platform", "darwin"), \
                    mock.patch("gately.gitscope._git_binary", return_value="/usr/bin/git"), \
                    mock.patch("gately.gitscope.subprocess.run", side_effect=fake_run):
                self.assertIs(usable, gitscope.git_usable(), code)

    def test_a_real_git_is_used_without_running_anything(self):
        with mock.patch("gately.gitscope.sys.platform", "darwin"), \
                mock.patch("gately.gitscope._git_binary", return_value="/opt/homebrew/bin/git"), \
                mock.patch("gately.gitscope.subprocess.run", side_effect=AssertionError("ran something")):
            self.assertTrue(gitscope.git_usable())

    def test_no_git_at_all(self):
        with mock.patch("gately.gitscope._git_binary", return_value=None):
            self.assertFalse(gitscope.git_usable())
            self.assertIsNone(gitscope.toplevel(Path(".")))


if __name__ == "__main__":
    unittest.main()
