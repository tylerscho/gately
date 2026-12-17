"""gately tests for the desktop app: the final confirmation it takes, and the pages it shows."""
import io
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))  # test_keel, whether run by module name or by discover
sys.dont_write_bytecode = True

from gately import VERSION, GatelyError, app, gates, install, prompts, store  # noqa: E402
from gately.engine import Engine  # noqa: E402
import test_keel as keel  # noqa: E402


def _fail(*args, **kwargs):
    raise AssertionError("a test tried to open a page or a dialog on this Mac")


class AppHome(unittest.TestCase):
    """A scratch home, and nothing that can open a page or a dialog."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = {"HOME": str(self.tmp), "USERPROFILE": str(self.tmp), "GATELY_HOME": str(self.tmp / ".gately")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for target in ("gately.system.open_page", "gately.gates._dialog", "gately.gates._window", "gately.gates._tty"):
            patcher = mock.patch(target, side_effect=_fail)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.fakes = []
        self.addCleanup(self.stop_fakes)

    def stop_fakes(self):
        for fake in self.fakes:
            fake.stop()

    def run_dir(self, name, marker, state=None, result=None):
        path = store.home() / "projects" / "p" / "runs" / name
        path.mkdir(parents=True)
        for file, data in (("ask.json", marker), ("state.json", state), ("ask-result.json", result)):
            if data is not None:
                (path / file).write_text(json.dumps(data), encoding="utf-8")
        return path

    def fake(self, **kwargs):
        fake = FakeApp(**kwargs)
        self.fakes.append(fake)
        return fake


class FakeApp:
    """Stands in for the app: a server on 127.0.0.1 and an app.json that points at it."""

    def __init__(self, answer=None, raw=None, status=200, delay=0, ping={"app": "gately"}):
        self.asks = []
        self.token = secrets.token_urlsafe(48)[:64]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code, body):
                data = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(200, json.dumps(ping))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.asks.append({"auth": self.headers.get("Authorization"), "body": body})
                time.sleep(delay)
                try:
                    self.reply(status, raw if raw is not None else json.dumps(answer))
                except OSError:  # the caller gave up waiting
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.write_info()

    def write_info(self, **changes):
        data = {"pid": os.getpid(), "port": self.port, "token": self.token, **changes}
        (store.home() / app.FILE).write_text(json.dumps(data), encoding="utf-8")

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class AppAsks(AppHome):
    def test_a_running_app_takes_the_final_confirmation(self):
        fake = self.fake(answer={"button": "Approve", "gave_up": False, "text": ""})
        self.assertEqual("app", gates.method())
        self.assertEqual(("approve", ""), gates.confirm("Confirm: approve", 'Approve "x" and continue?'))
        self.assertEqual("app", gates.last_way)
        self.assertEqual(f"Bearer {fake.token}", fake.asks[-1]["auth"])
        self.assertEqual({"title": "gately: Confirm: approve", "text": 'Approve "x" and continue?', "mode": "two",
                          "label": "Approve", "seconds": gates.DIALOG_SECONDS}, fake.asks[-1]["body"])

    def test_a_dead_app_or_a_stranger_is_not_asked(self):
        self.assertIsNone(app.running())                       # no app.json
        self.fake(ping={})                                     # something on the port that is not the app
        self.assertIsNone(app.running())
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        self.fake().write_info(pid=child.pid)                  # the app has quit
        self.assertIsNone(app.running())
        self.assertNotEqual("app", gates.method())

    def test_an_answer_that_is_not_the_apps_is_cancel(self):
        for raw in ('{"button": "Approve", "gave_up": false, "text": "", "more": 1}',
                    '{"button": "Cancel", "button": "Approve", "gave_up": false, "text": ""}',
                    '{"button": "Yes", "gave_up": false, "text": ""}', 'Approve'):
            self.fake(raw=raw)
            self.assertEqual(("cancel", ""), gates.confirm("Confirm: approve", "x"), raw)

    def test_when_the_app_declines_the_next_window_asks(self):
        self.fake(status=501)
        with mock.patch("gately.gates.sys.platform", "darwin"), mock.patch("gately.gates.os.path.exists", return_value=True), \
                mock.patch("gately.gates._dialog", return_value=("approve", "")) as dialog:
            self.assertEqual(("approve", ""), gates.confirm("Confirm: approve", "x"))
        dialog.assert_called_once()
        self.assertEqual("applescript", gates.last_way)

    def test_three_buttons_a_text_box_and_long_text_never_go_to_the_app(self):
        fake = self.fake(answer={"button": "Approve", "gave_up": False, "text": ""})
        with mock.patch("gately.gates.sys.platform", "darwin"), mock.patch("gately.gates.os.path.exists", return_value=True), \
                mock.patch("gately.gates._dialog", return_value=("cancel", "")):
            gates.confirm("t", "x", allow_sendback=True)
            gates.confirm("t", "x", ask_reason=True)
            gates.confirm("t", "x" * (gates.DIALOG_LIMIT + 1))
        self.assertEqual([], fake.asks)

    def test_a_slow_app_counts_as_cancel(self):
        self.fake(answer={"button": "Approve", "gave_up": False, "text": ""}, delay=3)
        with mock.patch.object(gates, "DIALOG_SECONDS", 1), mock.patch.object(app, "GRACE", 0):
            self.assertEqual(("cancel", ""), gates.confirm("Confirm: approve", "x"))


class AppShowsPages(AppHome):
    def test_the_page_opens_in_the_apps_window_when_it_runs(self):
        self.fake()
        run_dir = self.run_dir("a", {"pid": os.getpid(), "started_ts": time.time(), "step": "plan"})
        Engine(self.project)._show(run_dir, "http://127.0.0.1:1/t/x/")
        marker = json.loads((run_dir / "ask.json").read_text(encoding="utf-8"))
        self.assertEqual("http://127.0.0.1:1/t/x/", marker["link"])
        self.assertIn("opened", marker)                         # system.open_page is patched to fail

    def test_without_the_app_the_browser_opens_as_before(self):
        run_dir = self.run_dir("a", {"pid": os.getpid(), "started_ts": time.time(), "step": "plan"})
        with mock.patch("gately.system.open_page") as page:
            Engine(self.project)._show(run_dir, "http://127.0.0.1:1/t/x/")
        page.assert_called_once_with("http://127.0.0.1:1/t/x/")


REQUEST = json.dumps({"port": 4321, "token": "a" * 64})


class AppSetup(AppHome):
    def setUp(self):
        super().setUp()
        self.home = self.tmp
        patcher = mock.patch.object(install, "from_app", return_value="0.9.0")
        patcher.start()
        self.addCleanup(patcher.stop)

    def no_welcome(self):
        raise AssertionError("no welcome page may start here")

    @unittest.skipIf(os.name == "nt", "the darwin patch makes a symlink")
    def test_the_app_writes_a_launcher_pinned_to_its_python(self):
        with mock.patch("gately.install.sys.platform", "darwin"):
            install.install()
        launcher = self.home / ".local" / "bin" / "gately"
        self.assertFalse(launcher.is_symlink())
        text = launcher.read_text(encoding="utf-8")
        for part in ("gately launcher", Path(sys.executable).as_posix(), "-I -B", "gately_main.py", "not where it was"):
            self.assertIn(part, text)

    @unittest.skipIf(os.name == "nt", "makes a symlink")
    def test_the_app_takes_over_a_command_installed_the_old_way(self):
        old = self.home / "old" / "bin" / "gately"; old.parent.mkdir(parents=True); old.write_text("#!/bin/sh\n")
        local_bin = self.home / ".local" / "bin"; local_bin.mkdir(parents=True)
        os.symlink(old, local_bin / "gately")
        with mock.patch("gately.install.sys.platform", "darwin"):
            install.install(); install.install()               # the AI may run gately setup again later
        self.assertIn(sys.executable, (local_bin / "gately").read_text(encoding="utf-8"))

    @unittest.skipIf(os.name == "nt", "makes a symlink")
    def test_a_clone_takes_the_command_back_from_the_app(self):
        command = self.home / ".local" / "bin" / "gately"
        with mock.patch("gately.install.sys.platform", "darwin"):
            install.install()
            self.assertFalse(command.is_symlink())
            with mock.patch.object(install, "from_app", return_value=None):
                install.install()
        self.assertTrue(command.is_symlink())
        self.assertEqual(str(install.REPO / "bin" / "gately"), os.readlink(command))

    @unittest.skipIf(os.name == "nt", "makes a symlink")
    def test_a_clone_replaces_a_dangling_link_to_a_moved_copy(self):
        command = self.home / ".local" / "bin" / "gately"; command.parent.mkdir(parents=True)
        os.symlink(self.home / "gone" / "bin" / "gately", command)
        with mock.patch("gately.install.sys.platform", "darwin"), mock.patch.object(install, "from_app", return_value=None):
            install.install()
        self.assertEqual(str(install.REPO / "bin" / "gately"), os.readlink(command))

    @unittest.skipIf(os.name == "nt", "makes a symlink")
    def test_a_clone_still_leaves_someone_elses_command_alone(self):
        command = self.home / ".local" / "bin" / "gately"; command.parent.mkdir(parents=True)
        command.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        with mock.patch("gately.install.sys.platform", "darwin"), mock.patch.object(install, "from_app", return_value=None):
            out = install.install()
        self.assertEqual("#!/bin/sh\necho mine\n", command.read_text(encoding="utf-8"))
        self.assertFalse(command.is_symlink())
        self.assertIn("skip", out)

    @unittest.skipIf(os.name == "nt", "runs the sh launcher")
    def test_the_apps_command_never_uses_the_computers_python(self):
        install.install()
        text = install.skill_text()
        self.assertNotIn("/usr/bin/env", (self.home / ".local" / "bin" / "gately").read_text(encoding="utf-8"))
        self.assertIn((self.home / ".local" / "bin" / "gately").as_posix(), text)
        self.assertNotIn(str(install.REPO / "bin" / "gately"), text)
        out = subprocess.run([str(self.home / ".local" / "bin" / "gately"), "version"], env={"PATH": "/nonexistent",
                             "HOME": str(self.home), "GATELY_HOME": os.environ["GATELY_HOME"]}, capture_output=True, text=True)
        self.assertEqual(f"gately {VERSION}", out.stdout.strip())

    def test_the_app_refuses_a_place_it_will_not_stay(self):
        with mock.patch("gately.install.sys.platform", "darwin"):
            self.assertTrue(install.misplaced("/Volumes/gately/gately.app/Contents/Resources/python/bin/python3"))
            self.assertTrue(install.misplaced("/private/var/folders/x/T/AppTranslocation/A1/d/gately.app/Contents/Resources/python/bin/python3"))
            self.assertFalse(install.misplaced("/Applications/gately.app/Contents/Resources/python/bin/python3"))
            with mock.patch("gately.install.sys.executable", "/Volumes/gately/gately.app/Contents/Resources/python/bin/python3"):
                out = install.setup_app(REQUEST, start_welcome=self.no_welcome, path_env="", user_path=lambda f: None)
        self.assertIn("Applications", out["problem"])
        self.assertFalse((self.home / ".local" / "bin" / "gately").exists())
        self.assertFalse((Path(os.environ["GATELY_HOME"]) / "app.json").exists())

    def test_setup_for_the_app_says_first_open_once(self):
        first = install.setup_app(REQUEST, start_welcome=lambda: {"port": 1, "token": "t"}, path_env="", user_path=lambda f: None)
        self.assertEqual((True, None), (first["first"], first["problem"]))
        self.assertTrue(first["welcome"].startswith("http://127.0.0.1:1/t/t/"))
        path = Path(os.environ["GATELY_HOME"]) / "app.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((os.getppid(), 4321, "a" * 64, "0.9.0", sys.executable), (data["pid"], data["port"], data["token"], data["version"], data["python"]))
        if os.name != "nt":
            self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
        again = install.setup_app(REQUEST, start_welcome=self.no_welcome, path_env="", user_path=lambda f: None)
        self.assertEqual((False, None), (again["first"], again["welcome"]))

    def test_setup_for_the_app_refuses_a_bad_request_or_a_git_copy(self):
        for request in ("", "{}", json.dumps({"port": "x", "token": "a" * 64}), json.dumps({"port": 1, "token": "short"})):
            self.assertIn("bad request", install.setup_app(request, path_env="", user_path=lambda f: None)["problem"])
        with mock.patch.object(install, "from_app", return_value=None):
            self.assertIn("only for the gately app", install.setup_app(REQUEST, path_env="", user_path=lambda f: None)["problem"])

    def test_the_skill_tells_codex_how_to_reach_gatelys_folders(self):
        text = install.skill_text()
        self.assertIn("writable_roots", text)
        self.assertIn(f"{Path.home().as_posix()}/.gately", text)
        self.assertNotIn("{{", text)
        lines = text.splitlines()
        indent = lambda key: next(l for l in lines if key in l)[:-len(next(l for l in lines if key in l).lstrip())]
        self.assertEqual(indent("[sandbox_workspace_write]"), indent("writable_roots = ["))

    def test_doctor_says_which_copy_runs(self):
        self.assertIn("the gately app, version 0.9.0", install.doctor()[0])

    def test_no_python_gately_starts_writes_bytecode_into_its_own_folder(self):
        for path in (ROOT / "gately").glob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "[sys.executable" in line:
                    self.assertTrue('"-B"' in line or "pycache_prefix" in line, f"{path.name}:{number}")


class Waiting(AppHome):
    def test_only_open_approvals_with_a_page_are_waiting(self):
        live_marker = {"pid": os.getpid(), "started_ts": time.time(), "step": "plan", "link": "http://127.0.0.1:1/a"}
        state = {"project_name": "demo", "request": "Add a greeting", "status": "waiting"}
        self.run_dir("a", live_marker, state)
        self.run_dir("b", {**live_marker, "link": None}, state)  # page not ready
        self.run_dir("c", live_marker, state, result={"step": "plan", "outcome": "approved"})
        self.run_dir("d", {**live_marker, "started_ts": time.time() - 3 * 3600}, state)  # too old
        ended = subprocess.Popen([sys.executable, "-c", "pass"])
        ended.wait()
        self.run_dir("e", {**live_marker, "pid": ended.pid}, state)
        self.run_dir("f", live_marker, {**state, "status": "aborted"})  # stopped by the owner: nothing waits
        self.run_dir("g", live_marker, {**state, "status": "active"})  # decided, and moved on
        self.run_dir("h", {**live_marker, "started_ts": live_marker["started_ts"] + 1}, {**state, "status": "stopped"})
        self.assertEqual([{"run": "a", "link": "http://127.0.0.1:1/a", "opened": live_marker["started_ts"],
                           "text": "demo: Add a greeting"}, {"run": "h", "link": "http://127.0.0.1:1/a",
                           "opened": live_marker["started_ts"] + 1, "text": "demo: Add a greeting"}], app.waiting())

    def test_a_marker_without_a_usable_opened_time_is_left_out(self):
        good = {"pid": os.getpid(), "started_ts": time.time(), "step": "plan", "link": "http://127.0.0.1:1/a"}
        state = {"project_name": "demo", "request": "x", "status": "waiting"}
        self.run_dir("a", good, state)
        self.run_dir("b", {**good, "started_ts": "yesterday"}, state)
        self.run_dir("c", {**good, "opened": "now"}, state)
        self.run_dir("d", {k: v for k, v in good.items() if k != "started_ts"}, state)
        self.run_dir("e", {**good, "started_ts": True}, state)
        self.assertEqual(["a"], [w["run"] for w in app.waiting()])

    def test_watch_prints_at_start_and_on_each_change_and_stops(self):
        out, stop = io.StringIO(), threading.Event()
        thread = threading.Thread(target=app.watch, kwargs={"interval": 0.05, "out": out, "stop": stop})
        thread.start()
        time.sleep(0.2)
        self.run_dir("a", {"pid": os.getpid(), "started_ts": time.time(), "step": "plan", "link": "http://127.0.0.1:1/a"},
                     {"project_name": "demo", "request": "x", "status": "waiting"})
        time.sleep(0.2)
        stop.set()
        thread.join(5)
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([[], ["a"]], [[w["run"] for w in line["waiting"]] for line in lines])

    def test_watch_ends_when_the_app_goes_away(self):
        with subprocess.Popen([sys.executable, "-I", "-B", str(ROOT / "gately_main.py"), "app", "watch"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ.copy()) as proc:
            self.assertEqual({"waiting": []}, json.loads(proc.stdout.readline()))
            proc.stdin.close()
            self.assertEqual(0, proc.wait(10))

    def test_pages_for_the_menu(self):
        with mock.patch("gately.live.start_welcome", return_value={"port": 1, "token": "t"}):
            self.assertEqual("http://127.0.0.1:1/t/t/taste", app.page("taste"))
            with self.assertRaises(GatelyError):
                app.page("settings")


class ApprovalViaApp(keel.Base):
    def setUp(self):
        super().setUp()
        env = {"HOME": str(self.home.parent), "USERPROFILE": str(self.home.parent)}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for target in ("gately.system.open_page", "gately.gates._dialog", "gately.gates._window", "gately.gates._tty"):
            patcher = mock.patch(target, side_effect=_fail)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.home.mkdir(parents=True, exist_ok=True)
        self.fake = FakeApp(answer={"button": "Approve", "gave_up": False, "text": ""})
        self.addCleanup(self.fake.stop)

    def test_an_approval_the_app_confirmed_is_recorded_as_via_app(self):
        run = self.at_gate()
        review = {"gately_review": 1, "run": run.id, "step": "approve", "items": [], "notes": [], "overall": ""}
        engine = Engine(self.repo, browser=lambda r, s, p: {"decision": "approve", "review": review})
        engine.approve(run.id)
        self.assertEqual("Confirm: approve", self.fake.asks[-1]["body"]["title"].replace("gately: ", ""))
        self.assertEqual("app", self.run_state(run)["approvals"][-1]["via"])


class FirstPrompt(AppHome):
    def first_prompt(self, request):
        engine = Engine(self.project, confirmer=lambda title, text, allow_sendback: ("approve", ""))
        run = engine.start("small", request)
        return prompts.build(engine, engine.status(run.id))

    def test_the_first_prompt_offers_the_design_helpers_once(self):
        with mock.patch.object(install, "from_app", return_value="0.9.0"), \
                mock.patch("gately.references.configured", return_value={"claude": False, "codex": False}), \
                mock.patch("gately.references.unslop_added", return_value={"claude": False, "codex": False}):
            first = self.first_prompt("Add a greeting")
            second = self.first_prompt("Add a footer")
        self.assertIn("Design helpers (ask the person first)", first)
        self.assertIn("Then carry on with the step below.", first)
        self.assertTrue(first.startswith("# gately run"))
        self.assertNotIn("Design helpers", second)

    def test_a_git_install_never_puts_them_in_a_prompt(self):
        with mock.patch.object(install, "from_app", return_value=None):
            self.assertNotIn("Design helpers", self.first_prompt("Add a greeting"))

    def test_the_skill_and_welcome_page_say_what_changed(self):
        skill = (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Check for updates", skill)
        self.assertNotIn("open in your browser", skill)
        self.assertIn("Your AI may ask once", (ROOT / "gately" / "data" / "welcome.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
