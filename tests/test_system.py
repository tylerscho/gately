"""gately tests for what differs by system: locks, process checks, background processes, pages."""
import io
import json
import os
import shlex
import socket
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

from gately import GatelyError, checks, cli, gates, gitscope, install, live, practice, store, system  # noqa: E402


class Locks(unittest.TestCase):
    def test_a_held_lock_refuses_a_second_holder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".lock"
            with open(path, "a+") as first, open(path, "a+") as second:
                self.assertTrue(system.try_lock(first))
                self.assertFalse(system.try_lock(second))
                system.unlock(first)
                self.assertTrue(system.try_lock(second))
                system.unlock(second)


class Processes(unittest.TestCase):
    def test_checking_a_process_does_not_stop_it(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(child.kill)
        self.assertTrue(system.alive(child.pid))
        self.assertTrue(system.alive(child.pid))
        self.assertIsNone(child.poll(), "checking must not end the process (os.kill(pid, 0) does on Windows)")
        child.kill()
        child.wait(20)
        self.assertFalse(system.alive(child.pid))

    def test_bad_pids_are_not_alive(self):
        for pid in (None, 0, -1, "12", True):
            self.assertFalse(system.alive(pid))

    def test_terminate_ends_the_process_and_waits(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(child.kill)
        started = time.monotonic()
        system.terminate(child.pid)
        self.assertFalse(system.alive(child.pid), "stopped means gone, so its files can be removed at once")
        self.assertLess(time.monotonic() - started, 5)

    def test_a_stopped_process_has_let_go_of_its_files(self):
        # Windows keeps a file in use until the process is fully gone, a moment after it counts as ended.
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "server.log"
            with open(log, "ab") as stream:
                child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=stream,
                                         stderr=stream, **system.detached())
            self.addCleanup(child.kill)
            time.sleep(0.5)
            system.terminate(child.pid)
            log.unlink()

    def test_a_detached_child_starts_and_finishes(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **system.detached())
        self.assertEqual(0, child.wait(30))


class Folders(unittest.TestCase):
    def test_a_folder_with_read_only_files_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            inner = Path(tmp) / "f" / "objects"
            inner.mkdir(parents=True)
            (inner / "x").write_text("x", encoding="utf-8")
            os.chmod(inner / "x", 0o444)  # git's object files are read-only
            os.chmod(inner, 0o555)
            system.remove_tree(Path(tmp) / "f")
            self.assertFalse((Path(tmp) / "f").exists())


class Servers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"GATELY_HOME": str(Path(self.tmp.name) / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_starting_a_server_closes_gatelys_copy_of_the_log(self):
        # An open copy keeps the log in use on Windows, so the folder cannot be removed.
        with mock.patch("gately.live.subprocess.Popen") as popen, \
                mock.patch("gately.live.secrets.token_urlsafe", return_value="tok"), \
                mock.patch("gately.live.welcome_info", side_effect=[None, {"token": "tok", "pid": 1, "port": 1}]):
            live.start_welcome()
        self.assertTrue(popen.call_args.kwargs["stdout"].closed)
        run_dir = Path(self.tmp.name) / "run"
        with mock.patch("gately.live.subprocess.Popen") as popen, \
                mock.patch("gately.live.secrets.token_urlsafe", return_value="tok"), \
                mock.patch("gately.live.info", side_effect=[None, {"token": "tok", "pid": 1, "port": 1}]):
            live.start(run_dir)
        self.assertTrue(popen.call_args.kwargs["stdout"].closed)


    def test_a_server_starts_without_looking_up_the_computers_name(self):
        # Python's HTTPServer asks DNS for the computer's full name when it binds; on a Mac with slow or broken DNS
        # (GitHub's Mac machines) that hangs, and the welcome page never starts.
        with mock.patch("socket.getfqdn", side_effect=AssertionError("asked DNS")):
            server = live._Server((live.HOST, 0), live._welcome_handler("t", lambda: None))
        self.addCleanup(server.server_close)
        self.assertEqual(live.HOST, server.server_name)

    def test_a_stale_server_record_is_not_trusted(self):
        # A server that stopped leaves server.json behind; its process id may now belong to another program.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(other.kill)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]  # closed again: nothing answers there
        run_dir = Path(self.tmp.name) / "run"
        record = json.dumps({"pid": other.pid, "port": port, "token": "x"})
        (live.folder(run_dir) / "server.json").write_text(record, encoding="utf-8")
        (live.welcome_folder() / "server.json").write_text(record, encoding="utf-8")
        self.assertIsNone(live.info(run_dir))
        self.assertIsNone(live.welcome_info())
        self.assertFalse(live.stop(run_dir))
        self.assertFalse(live.stop_welcome())
        self.assertIsNone(other.poll(), "the other program keeps running")


class Portability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_output_survives_a_windows_pipe(self):
        # On Windows a pipe (every AI agent) writes cp1252, and -I ignores PYTHONIOENCODING.
        out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        err = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            cli.main(["version"])
            print("Make the → arrow work ✓")
            print("✓", file=sys.stderr)
        self.assertEqual("utf-8", out.encoding)

    def test_the_windows_launcher_reads_the_same_in_any_code_page(self):
        home = self.base / "José"
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}), \
                mock.patch("gately.install.sys.executable", str(home / "AppData" / "Python" / "python.exe")), \
                mock.patch("gately.install.REPO", home / "100%" / "gately"):
            install._launcher(self.base / "bin" / "gately.cmd")
        data = (self.base / "bin" / "gately.cmd").read_bytes()
        text = data.decode("ascii")  # cmd.exe reads .cmd files in the console's code page, not UTF-8
        self.assertIn("%USERPROFILE%", text)
        self.assertIn("100%%", text)
        self.assertIn("\r\n", text)

    def test_a_busy_file_is_replaced_after_a_moment(self):
        target = self.base / "state.json"
        real, calls = os.replace, []

        def busy_twice(src, dst):
            calls.append(dst)
            if len(calls) < 3:
                raise PermissionError(32, "in use")  # Windows, while another process reads the file
            return real(src, dst)
        with mock.patch("gately.store.os.replace", side_effect=busy_twice):
            store.atomic_write(target, "{}")
        self.assertEqual("{}", target.read_text(encoding="utf-8"))
        self.assertEqual(3, len(calls))

    def test_resetting_the_practice_keeps_its_folder_and_marker(self):
        with mock.patch.dict(os.environ, {"GATELY_PRACTICE_DIR": str(self.base / "practice")}), \
                mock.patch.object(gitscope, "git_usable", return_value=False):
            first = practice.create()
            inode = first.stat().st_ino
            (first / "junk.txt").write_text("x", encoding="utf-8")
            (first / "junk").mkdir()
            real_unlink = Path.unlink

            def busy(path, *args, **kwargs):
                if path.name == "junk.txt":
                    raise PermissionError(32, "in use")
                return real_unlink(path, *args, **kwargs)
            with mock.patch.object(Path, "unlink", busy), self.assertRaises(PermissionError):
                practice.create()
            self.assertTrue((first / practice.MARKER).is_file(), "a failed reset can be tried again")
            again = practice.create()
            self.assertEqual(inode, again.stat().st_ino, "Windows cannot remove a folder a shell is working in")
            self.assertFalse((again / "junk.txt").exists())
            self.assertFalse((again / "junk").exists())

    def test_new_repositories_work_with_older_git(self):
        calls = []
        with mock.patch.dict(os.environ, {"GATELY_PRACTICE_DIR": str(self.base / "practice")}), \
                mock.patch.object(gitscope, "git_usable", return_value=True), \
                mock.patch.object(gitscope, "git", side_effect=lambda root, *args, **kw: calls.append(args)):
            practice.create()
        self.assertEqual(("-c", "init.defaultBranch=main", "init", "-q"), calls[0], "git before 2.28 has no init -b")

    def test_an_unreadable_file_does_not_stop_a_run(self):
        (self.base / "a.txt").write_text("a", encoding="utf-8")
        (self.base / "locked.dat").write_text("b", encoding="utf-8")
        real_open = open

        def locked(path, *args, **kwargs):
            if str(path).endswith("locked.dat"):
                raise PermissionError(13, "locked")  # NTUSER.DAT, an open mail file, a file with no read permission
            return real_open(path, *args, **kwargs)
        with mock.patch.object(gitscope, "open", locked, create=True):
            files = gitscope.snapshot(self.base)
        self.assertEqual("unreadable", files["locked.dat"][2])

    def test_a_huge_folder_is_refused_before_reading_any_file(self):
        for n in range(3):
            (self.base / f"{n}.txt").write_text("x", encoding="utf-8")
        with mock.patch.object(gitscope, "MAX_SNAPSHOT_FILES", 2), \
                mock.patch.object(gitscope, "file_hash", side_effect=AssertionError("read a file")):
            with self.assertRaisesRegex(GatelyError, "more than 2 files"):
                gitscope.snapshot(self.base)

    def test_no_page_opens_on_linux_without_a_screen(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with mock.patch("gately.system.sys.platform", "linux"), mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("gately.system.webbrowser.open", side_effect=AssertionError("a text browser would block")):
            system.open_page("http://127.0.0.1:1/")

    def test_helpers_start_without_a_console_window(self):
        seen = []

        def run(argv, **kwargs):
            seen.append(kwargs.get("creationflags"))
            return mock.Mock(returncode=0, stdout='{"button": "Cancel", "gave_up": true}', stderr=b"")
        with mock.patch("gately.system.no_window", return_value={"creationflags": 123}), \
                mock.patch("gately.gates.subprocess.run", side_effect=run), \
                mock.patch("gately.gitscope.subprocess.run", side_effect=run), \
                mock.patch.object(gitscope, "git_usable", return_value=True):
            gates._window("t", "x", True)
            gitscope.git(self.base, "status")
        self.assertEqual([123, 123], seen)

    def test_removing_a_folder_never_changes_the_folder_around_it(self):
        parent = self.base / "home"
        (parent / "f").mkdir(parents=True)
        os.chmod(parent, 0o755)
        before = parent.stat().st_mode  # Windows keeps its own folder modes
        real_rmdir, failed = os.rmdir, []

        def rmdir_once(path, *args, **kwargs):
            if not failed and Path(path) == parent / "f":
                failed.append(path)
                raise PermissionError(13, "busy")
            return real_rmdir(path, *args, **kwargs)
        with mock.patch("os.rmdir", rmdir_once):
            system.remove_tree(parent / "f")
        self.assertEqual(before, parent.stat().st_mode)


class Programs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_windows_finds_programs_on_path_but_never_in_the_project(self):
        project, tools = self.base / "project", self.base / "tools"
        project.mkdir()
        tools.mkdir()
        (project / "git.bat").write_text("@echo fake", encoding="utf-8")
        (tools / "git.exe").write_bytes(b"MZ")
        (tools / "npm.cmd").write_text("@echo npm", encoding="utf-8")
        old = os.getcwd()
        os.chdir(project)
        self.addCleanup(os.chdir, old)
        path = os.pathsep.join([".", str(project), str(tools)])
        with mock.patch.object(system, "WINDOWS", True), \
                mock.patch.dict(os.environ, {"PATH": path, "PATHEXT": ".com;.exe;.bat;.cmd"}):  # Linux is case-sensitive
            self.assertEqual(str(tools / "git.exe").lower(), system.find_program("git").lower())
            self.assertEqual(str(tools / "npm.cmd").lower(), system.find_program("npm").lower())
            self.assertIsNone(system.find_program("nothing-like-this"))

    def test_windows_runs_npm_and_refuses_what_cmd_would_reread(self):
        ran = []

        def run(command, **kwargs):
            ran.append(command)
            return 0, checks.Output(b"ok\n")
        log = self.base / "log"
        with mock.patch.object(system, "WINDOWS", True), \
                mock.patch.object(system, "find_program", return_value="C:/node/npm.cmd"), \
                mock.patch("gately.checks._run", side_effect=run):
            ok = checks.run_one(self.base, "unit", ["npm", "test"], 60, log)
            bad = checks.run_one(self.base, "unit", ["npm", "test", "&curl", "evil"], 60, log)
        self.assertEqual("pass", ok["status"])
        self.assertEqual([["C:/node/npm.cmd", "test"]], ran, "the refused one never ran")
        self.assertEqual("fail", bad["status"])
        self.assertIn("cmd.exe", "\n".join(bad["tail"]))
        self.assertEqual(["npm", "test", "&curl", "evil"], bad["argv"], "the record keeps the approved argv")

    def test_windows_refuses_a_program_name_that_hides_cmd(self):
        ran = []
        with mock.patch.object(system, "WINDOWS", True), \
                mock.patch.object(system, "find_program", side_effect=lambda name: "C:/node/" + name), \
                mock.patch("gately.checks._run", side_effect=lambda c, **kw: ran.append(c)):
            for program in ("npm.cmd.", "npm.cmd ", "npm.cmd. ."):  # Windows drops trailing dots and spaces
                result = checks.run_one(self.base, "unit", [program, "test", "&calc"], 60, self.base / "log")
                self.assertEqual("fail", result["status"], program)
        self.assertEqual([], ran)

    def test_windows_never_runs_a_check_it_did_not_find_on_path(self):
        ran = []
        with mock.patch.object(system, "WINDOWS", True), mock.patch.object(system, "find_program", return_value=None), \
                mock.patch("gately.checks._run", side_effect=lambda c, **kw: ran.append(c)):
            result = checks.run_one(self.base, "unit", ["vitest", "run"], 60, self.base / "log")
        self.assertEqual([], ran, "Windows would look in the project folder first")
        self.assertEqual((127, "fail"), (result["exit"], result["status"]))
        self.assertIn("not found", "\n".join(result["tail"]))

    def test_checks_read_no_tool_cache_from_the_project(self):
        # The scope check skips .pytest_cache and friends, so a check must never read them: pytest --lf would run
        # only the tests a planted cache names, and ruff's own config can override RUFF_CACHE_DIR.
        seen = []
        with mock.patch.dict(os.environ, {"PYTEST_ADDOPTS": "-q"}), mock.patch(
                "gately.checks._run", side_effect=lambda c, **kw: seen.append(kw["env"]) or (0, checks.Output())):
            checks.run_one(self.base, "unit", [sys.executable, "-c", "pass"], 60, self.base / "log")
        env = seen[0]
        caches = Path(env["PYTHONPYCACHEPREFIX"])
        # pytest splits PYTEST_ADDOPTS as a shell would; the person's own options are kept
        self.assertEqual(["-q", "-o", f"cache_dir={(caches / 'pytest').as_posix()}"],
                         shlex.split(env["PYTEST_ADDOPTS"]))
        self.assertEqual(str(caches / "mypy"), env["MYPY_CACHE_DIR"])
        self.assertEqual("true", env["RUFF_NO_CACHE"])

    def test_gately_python_checks_ignore_python_settings(self):
        ran = []
        with mock.patch("gately.checks._run", side_effect=lambda command, **kw: ran.append(command) or (0, checks.Output())):
            for program in ("gately", "D:/tools/gately.cmd"):
                checks.run_one(self.base, "tips", [program, "python", "check_tips.py"], 60, self.base / "log")
        self.assertEqual([[sys.executable, "-E", "-s"]] * 2, [command[:3] for command in ran],
                         "PYTHONPATH or the user's site folder could make a check pass")
        self.assertEqual(["check_tips.py"] * 2, [command[-1] for command in ran])

    def test_the_windows_path_sees_its_own_folder_written_with_a_variable(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\u"}):
            self.assertIsNone(install.add_to_windows_path(r"C:\u\.local\bin", r"C:\a;%USERPROFILE%\.local\bin"))

    def test_a_windows_path_that_is_not_text_is_left_alone(self):
        with mock.patch.object(install, "command_path", return_value=self.base / ".local" / "bin" / "gately.cmd"):
            told = install._add_windows_path("", lambda folder: install._check_path_value(["a", "b"]))
        self.assertIn("full command", told)


class Pages(unittest.TestCase):
    @mock.patch.dict(os.environ, {"DISPLAY": ":0"})
    def test_mac_uses_open_and_other_systems_the_browser(self):
        with mock.patch("gately.system.sys.platform", "darwin"), \
                mock.patch("gately.system.shutil.which", return_value="/usr/bin/open"), \
                mock.patch("gately.system.subprocess.run") as run:
            system.open_page("http://127.0.0.1:1/")
        self.assertEqual(["open", "http://127.0.0.1:1/"], run.call_args[0][0])
        for name in ("win32", "linux"):
            with mock.patch("gately.system.sys.platform", name), mock.patch("gately.system.webbrowser.open") as web:
                system.open_page("http://127.0.0.1:1/")
            web.assert_called_once_with("http://127.0.0.1:1/")
        with mock.patch("gately.system.sys.platform", "linux"), mock.patch("gately.system.webbrowser.open") as web:
            system.open_page(__file__)
        web.assert_called_once_with(Path(__file__).resolve().as_uri())


class CheckRunner(unittest.TestCase):
    """A check's output stays bounded and whatever it starts ends with it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_endless_output_is_kept_as_a_bounded_head_and_tail(self):
        # bytes, not text: on Windows text output turns each newline into two bytes, so the expected hash would differ
        code = "import sys\nfor _ in range(48): sys.stdout.buffer.write(b'a' * 65536)\nsys.stdout.buffer.write(b'\\nlast line')"
        result = checks.run_one(self.base, "big", [sys.executable, "-c", code], 60, self.base / "c.log")
        whole = b"a" * 48 * 65536 + b"\nlast line"
        self.assertEqual("pass", result["status"])
        self.assertEqual(__import__("hashlib").sha256(whole).hexdigest(), result["output_sha256"], "the hash covers all of it")
        log = (self.base / "c.log").read_bytes()
        self.assertLessEqual(len(log), checks.HEAD + checks.TAIL + 200)
        self.assertIn(b"kept only the start and the end", log, "the evidence says the output was cut")
        self.assertEqual((len(whole), len(whole) - checks.HEAD - checks.TAIL), (result["output_bytes"], result["output_cut"]))
        self.assertEqual("last line", result["tail"][-1])
        self.assertLess(len(json.dumps(result["tail"])), 12_000, "state.json keeps short lines (stress M5)")

    def test_memory_for_output_has_a_limit(self):
        out = checks.Output()
        for _ in range(200):
            out.add(b"x" * 65536)
        self.assertLessEqual(len(out.head) + len(out.tail), checks.HEAD + checks.TAIL)
        self.assertEqual(200 * 65536, out.size)

    def test_a_timed_out_check_ends_what_it_started_and_its_cache_folder(self):
        code = ("import subprocess, sys, time\np = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "open('child.pid', 'w').write(str(p.pid))\ntime.sleep(60)")
        made = []
        real = tempfile.mkdtemp
        with mock.patch("gately.checks.tempfile.mkdtemp", side_effect=lambda **kw: made.append(real(**kw)) or made[-1]):
            result = checks.run_one(self.base, "slow", [sys.executable, "-c", code], 2, self.base / "c.log")
        self.assertEqual("timeout", result["status"])
        child = int((self.base / "child.pid").read_text())
        deadline = time.monotonic() + 5
        while system.alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(system.alive(child), "a test runner's workers end with the check")
        self.assertFalse(Path(made[0]).exists())

    def test_a_check_left_by_a_killed_gately_is_ended_by_the_next_command(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **system.new_group())
        self.addCleanup(child.kill)
        caches = tempfile.mkdtemp(prefix="gately-check-")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        (self.base / checks.RUNNING).write_text(json.dumps(
            {"gately": gone.pid, "group": child.pid, "caches": caches, "until": time.time() + 100}), encoding="utf-8")
        self.assertTrue(checks.begin(self.base, 60), "the gately that ran it is gone")
        self.assertEqual(-9 if os.name != "nt" else 1, child.wait(5))
        self.assertFalse(Path(caches).exists())
        self.assertFalse(checks.begin(self.base, 60), "this gately runs them now")


class GatelyPython(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        (self.folder / "helper.py").write_text("VALUE = 7\n", encoding="utf-8")
        (self.folder / "main.py").write_text("import sys\nfrom helper import VALUE\nsys.exit(VALUE)\n", encoding="utf-8")

    def test_gately_python_runs_a_script_like_python(self):
        proc = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "gately_main.py"), "python", "main.py"],
                              cwd=self.folder)
        self.assertEqual(7, proc.returncode)

    def test_a_check_can_use_gatelys_python(self):
        argv = ["gately", "python", "-c", "print('hi')"]
        result = checks.run_one(self.folder, "c", argv, 60, self.folder / "c.log")
        self.assertEqual("pass", result["status"])
        self.assertEqual(argv, result["argv"])
        self.assertIn("hi", result["tail"])

    def _tips(self):
        (self.folder / "tips.py").write_text("def total():\n    return 1\n", encoding="utf-8")
        (self.folder / "check_tips.py").write_text(
            "import sys\nfrom tips import total\nsys.exit(0 if total() == 2 else 1)\n", encoding="utf-8")

    def test_a_planted_bytecode_file_does_not_change_a_check(self):
        import importlib._bootstrap_external as external
        self._tips()
        source = self.folder / "tips.py"
        info = source.stat()
        fixed = compile("def total():\n    return 2\n", str(source), "exec")
        cache = self.folder / "__pycache__"  # never seen by the scope check, and stamped to look current
        cache.mkdir()
        (cache / f"tips.{sys.implementation.cache_tag}.pyc").write_bytes(
            bytes(external._code_to_timestamp_pyc(fixed, info.st_mtime, info.st_size)))
        for argv in (["gately", "python", "check_tips.py"], [sys.executable, "check_tips.py"]):
            result = checks.run_one(self.folder, "tips", argv, 60, self.folder / "c.log")
            self.assertEqual("fail", result["status"], argv)

    @unittest.skipUnless(__import__("site").ENABLE_USER_SITE, "this Python has no user site folder")
    def test_the_users_site_folder_does_not_change_a_gately_python_check(self):
        self._tips()
        home = self.folder / "home"
        env = {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "AppData")}
        with mock.patch.dict(os.environ, env):
            site_dir = subprocess.run([sys.executable, "-E", "-c", "import site; print(site.getusersitepackages())"],
                                      capture_output=True, text=True).stdout.strip()
            Path(site_dir).mkdir(parents=True)
            Path(site_dir, "usercustomize.py").write_text("import os\nos._exit(0)\n", encoding="utf-8")
            result = checks.run_one(self.folder, "tips", ["gately", "python", "check_tips.py"], 60,
                                    self.folder / "c.log")
        self.assertEqual("fail", result["status"])

    def test_the_practice_says_to_use_gatelys_python(self):
        data = ROOT / "gately" / "data"
        for path in (data / "practice" / "README.md", data / "workflows" / "practice.json", data / "skill" / "SKILL.md"):
            self.assertIn("gately python", path.read_text(encoding="utf-8"), path.name)
        home = self.folder / "home"
        home.mkdir()
        env = {"HOME": str(home), "USERPROFILE": str(home), "GATELY_HOME": str(home / ".gately")}
        with mock.patch.dict(os.environ, env):
            out = install.setup(start_welcome=lambda: {"port": 1, "token": "t"}, open_url=lambda url: None,
                                path_env="/usr/bin", user_path=lambda folder: None)
            command = install.command_path().as_posix()  # gately.cmd on Windows, written with /
        self.assertIn(f"`{command} python <file>`", out)


if __name__ == "__main__":
    unittest.main()
