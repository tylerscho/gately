"""The run state machine: start, submit, fail, run checks, approve, send back, skip, escalate, abort, check."""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import GatelyError, artifacts, checks, dashboard, designlint, gates, gitscope, identity, lessons, live, notes, review, taste, workflows
from .store import Project, Run, atomic_write, locked, now

OPEN = ("active", "waiting", "stopped")
CATCH_KINDS = (
    ("outside the approved plan", "scope"), ("changed outside the plan", "scope"), ("is not ready", "unfinished"),
    ("files changed during the review", "reviewer-edit"), ("files changed since the implement step", "stale"),
    ("not been approved by a person", "unapproved-command"), ("plan.json changed after", "plan-changed"),
    ("findings cite files", "bad-review"), ("nothing to submit now", "out-of-order"),
    ("no checks to run now", "out-of-order"), ("nothing is waiting", "out-of-order"),
    ("there is no active step", "out-of-order"), ("must include gately's", "unfinished"),
)


def catch_kind(message):
    for needle, kind in CATCH_KINDS:
        if needle in message:
            return kind
    return "other"


ASK_FILE = "ask.json"
ASK_RESULT = "ask-result.json"
AGAIN = {"not confirmed": "the owner did not confirm (they cancelled, or want to decide again on the page). Tell them, "
                          "and when they are ready run gately ask {rid} again.",
         "no decision": "no decision came in time. Tell the owner, and when they are ready run gately ask {rid} again."}


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class Engine:
    def __init__(self, cwd=None, confirmer=None, browser=None):
        self.project = Project(cwd)
        self.confirmer = confirmer
        self.browser = browser  # tests pass a function standing in for the owner's decision on the page

    # ------------------------------------------------------------------ helpers
    def _ask(self, title, text, allow_sendback=False, ask_reason=False, confirm_label="Approve"):
        return gates.confirm(title, text, allow_sendback, self.confirmer, ask_reason=ask_reason,
                             confirm_label=confirm_label)

    def _pick(self, run_id):
        if run_id:
            return run_id
        open_runs = []
        for rid in self.project.run_ids():
            state = json.loads((self.project.runs_dir / rid / "state.json").read_text(encoding="utf-8"))
            if state.get("status") in OPEN:
                open_runs.append(rid)
        if not open_runs:
            raise GatelyError("no open run in this project; start one with `gately start <workflow> \"<request>\"`")
        if len(open_runs) > 1:
            raise GatelyError("several open runs; name one: " + ", ".join(open_runs))
        return open_runs[0]

    @contextmanager
    def _run(self, run_id=None, command=""):
        run = Run(self.project, self._pick(run_id))
        if not run.exists():
            raise GatelyError(f"no run {run.id} in project {self.project.name}")
        with locked(run.dir):
            run.load(repair=True)
            try:
                yield run
            except GatelyError as error:
                self._log_catch(run, command, str(error))
                raise
            run.save()
        self.refresh()

    @staticmethod
    def _log_catch(run, command, message):
        """Every refusal is kept (outside the hash chain) so the UI can show what gately stopped."""
        steps = run.state["workflow"]["steps"]
        i = run.state.get("index", 0)
        entry = {"at": now(), "command": command, "step": steps[i]["id"] if 0 <= i < len(steps) else None,
                 "kind": catch_kind(message), "message": message[:1200]}
        with open(run.dir / "catches.jsonl", "a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def refresh():
        try:
            dashboard.write()
        except Exception:  # the page is a convenience; never let it break a command
            pass

    @staticmethod
    def _step(run, index=None):
        steps = run.state["workflow"]["steps"]
        i = run.state["index"] if index is None else index
        return steps[i] if 0 <= i < len(steps) else None

    @staticmethod
    def _index_of(run, step_id):
        for i, step in enumerate(run.state["workflow"]["steps"]):
            if step["id"] == step_id:
                return i
        raise GatelyError(f"this workflow has no step {step_id!r}")

    def _here(self, run):
        if Path(run.state["worktree"]) != self.project.root:
            raise GatelyError(f"run {run.id} works in {run.state['worktree']}; run gately from that folder")

    def _approved_checks(self):
        return checks.approved(self.project)

    def _changed(self, run):
        return gitscope.changed_since(self.project.root, run.state["baseline"])

    def _candidate_problems(self, run):
        cand = run.state.get("candidate")
        if not cand:
            return []
        changed = self._changed(run)
        _, files = gitscope.fingerprint(self.project.root, changed)
        problems = []
        added = sorted(set(changed) - set(cand["paths"]))
        gone = sorted(set(cand["paths"]) - set(changed))
        edited = sorted(p for p in set(changed) & set(cand["paths"]) if files[p] != cand["files"].get(p))
        if added:
            problems.append("newly changed: " + ", ".join(added[:12]))
        if gone:
            problems.append("changes undone: " + ", ".join(gone[:12]))
        if edited:
            problems.append("edited again: " + ", ".join(edited[:12]))
        return problems

    def _plan_gate_between(self, run, plan_index):
        steps = run.state["workflow"]["steps"]
        for step in steps[plan_index + 1:]:
            if step["type"] == "gate":
                return True
            if step["type"] == "script":
                return False
        return False

    # ------------------------------------------------------------------ moving between steps
    def _enter(self, run, index, reason=None):
        step = self._step(run, index)
        run.state["index"] = index
        record = run.state["steps"][step["id"]]
        record.update(status="active", started_at=now(), started_ts=time.time(), finished_at=None, enter_reason=reason)
        if step["type"] == "agent":
            path = artifacts.report_path(run, index, step["id"])
            if not path.exists():
                atomic_write(path, artifacts.template_text(step["template"]))
            record["report"] = path.name
            record["report_baseline"] = artifacts.file_hash(path)
            if step.get("plan"):
                plan = artifacts.plan_path(run)
                if not plan.exists():
                    atomic_write(plan, json.dumps(artifacts.PLAN_SKELETON, indent=2) + "\n")
                record["plan_baseline"] = artifacts.file_hash(plan)
        run.state["status"] = "waiting" if step["type"] == "gate" else "active"
        run.event("enter", step=step["id"], reason=reason)
        skip_why = None
        if step.get("skip_when") == "identity" and identity.get(self.project):
            skip_why = "this project already has its look"
        if step.get("picks") and run.state["steps"].get(step["picks"], {}).get("status") == "skipped":
            skip_why = "nothing to pick: this project already has its look"
        if skip_why:
            record.update(status="skipped", finished_at=now(), skip_reason=skip_why)
            run.event("skip", step=step["id"], reason=skip_why)
            if step.get("skip_when") == "identity":
                run.state["needs_identity"] = False
            return self._advance(run)
        if step.get("skip_when") == "identity":
            run.state["needs_identity"] = True

    def _advance(self, run):
        nxt = run.state["index"] + 1
        if nxt < len(run.state["workflow"]["steps"]):
            self._enter(run, nxt)
            return None
        return self._deliver(run)

    def _send_to(self, run, target_id, reason, by):
        target = self._index_of(run, target_id)
        if target > run.state["index"]:
            raise GatelyError("you can only send a run back to this step or an earlier one")
        steps = run.state["workflow"]["steps"]
        for step in steps[target:]:
            run.state["steps"][step["id"]]["status"] = "pending"
        if any(s.get("implements") for s in steps[target:]):
            run.state["candidate"] = None
        if any(s.get("plan") for s in steps[target:]):
            run.state["plan_approved_hash"] = None
        run.state.setdefault("sendbacks", []).append({"to": target_id, "reason": reason, "by": by, "at": now()})
        run.event("sendback", to=target_id, reason=reason, by=by)
        self._enter(run, target, reason)

    def _fail_step(self, run, reason):
        step = self._step(run)
        record = run.state["steps"][step["id"]]
        record["failures"] = record.get("failures", 0) + 1
        record["status"] = "failed"
        record["last_failure"] = reason
        run.event("fail", step=step["id"], reason=reason, failures=record["failures"])
        if record["failures"] >= step.get("max_failures", 2):
            run.state["status"] = "stopped"
            run.event("stopped", step=step["id"])
            return "stopped"
        self._send_to(run, step.get("on_fail") or step["id"], reason, by="workflow")
        return "sent back"

    # ------------------------------------------------------------------ commands
    def start(self, workflow_name, request, area=None):
        request = " ".join((request or "").split())
        if not 3 <= len(request) <= 4000:
            raise GatelyError("describe the request in 3 to 4,000 characters")
        wf = workflows.load(workflow_name, self.project.root)
        if any(s.get("implements") for s in wf["steps"]) and not self.project.is_git:
            raise GatelyError("this workflow changes code, so the project must be a git repository; "
                            "use plan-only here, or run `git init` first")
        self.project.ensure()
        with locked(self.project.dir):
            run = Run(self.project, self.project.new_run_id(request))
            state = {
                "version": 1, "id": run.id, "project": self.project.id, "project_name": self.project.name,
                "worktree": str(self.project.root), "request": request, "area": area, "workflow": wf,
                "status": "active", "index": 0,
                "steps": {s["id"]: {"status": "pending", "failures": 0} for s in wf["steps"]},
                "baseline": gitscope.baseline(self.project.root, self.project.is_git),
                "criteria": {}, "plan": None, "plan_hash": None, "plan_approved_hash": None, "candidate": None,
                "checks": [], "approvals": [], "sendbacks": [], "created_at": now(), "finished_at": None,
            }
            run.create(state)
            run.event("start", workflow=wf["name"], workflow_hash=wf["hash"], origin=wf["origin"], request=request,
                      baseline_head=state["baseline"].get("head"))
            self._enter(run, 0)
            run.save()
        self.refresh()
        return run

    def submit(self, run_id=None, reviewer=None):
        with self._run(run_id, "submit") as run:
            step = self._step(run)
            if run.state["status"] != "active" or not step or step["type"] != "agent":
                raise GatelyError(self.next_action(run.state, prefix="nothing to submit now. "))
            self._here(run)
            record = run.state["steps"][step["id"]]
            report = run.artifacts / record["report"]
            parsed = artifacts.validate_report(step["template"], report, record["report_baseline"],
                                               base_dir=run.artifacts, since_ts=record.get("started_ts"),
                                               expected_states=run.state.get("states") if step.get("review") else None)
            if parsed.get("states"):
                run.state["states"] = parsed["states"]
            record["screenshots"] = parsed.get("screenshots", [])
            record["choices"] = parsed.get("choices", [])
            if step.get("plan") and step["template"] == "ui-design" and run.state.get("needs_identity"):
                ident = run.artifacts / "identity.md"
                problems = identity.validate(ident.read_text(encoding="utf-8")) if ident.is_file() else [
                    f"write {ident} with this project's look (sections: {', '.join(identity.SECTIONS)})"]
                if problems:
                    raise GatelyError("02-design is not ready:\n  - " + "\n  - ".join(problems))
            if artifacts.TEMPLATES[step["template"]].get("requires_files"):
                record["mockup"] = artifacts.TEMPLATES[step["template"]]["requires_files"][0]
            for kind, text in parsed.get("learned", []):
                taste.add(kind, text, source=f"inferred in run {run.id}", proposed=True)
            if parsed["criteria"]:
                run.state["criteria"] = parsed["criteria"]
            if step.get("plan"):
                small = not self._plan_gate_between(run, run.state["index"])
                plan = artifacts.validate_plan(artifacts.plan_path(run), run.state["criteria"],
                                               self._approved_checks(), small)
                if any(s.get("expect") == "regression-fails" for s in run.state["workflow"]["steps"]) and not any(
                        c.get("regression") for c in plan["checks"]):
                    raise GatelyError("plan.json is not ready:\n  - mark the check that shows the bug with "
                                    "\"regression\": true")
                for name in step.get("require_checks", []):
                    if not any(c.get("builtin") == name and c.get("required", True) for c in plan["checks"]):
                        raise GatelyError(f"plan.json is not ready:\n  - this workflow's plan must include gately's "
                                        f"{name} check: {{\"id\": \"design\", \"builtin\": \"{name}\", "
                                        f"\"required\": true, \"criteria\": [\"AC1\"]}}")
                run.state["plan"] = plan
                run.state["plan_hash"] = artifacts.file_hash(artifacts.plan_path(run))
            if step.get("implements"):
                self._capture_candidate(run)
            elif step.get("review"):
                result = self._check_review(run, parsed)
                if result:
                    record["report_hash"] = artifacts.file_hash(report)
                    outcome = self._fail_step(run, result)
                    return run, f"review failed ({result}); {outcome}"
            elif run.state.get("candidate"):
                problems = self._candidate_problems(run)
                if problems:
                    raise GatelyError("files changed since the implement step: " + "; ".join(problems) +
                                    f". Undo them, or run `gately fail {run.id} --reason ...` to go back")
            record.update(status="done", finished_at=now(), report_hash=artifacts.file_hash(report))
            live.stop(run.dir)
            run.event("submit", step=step["id"], report_hash=record["report_hash"], plan_hash=run.state["plan_hash"]
                      if step.get("plan") else None, reviewer=reviewer,
                      candidate=(run.state["candidate"] or {}).get("fingerprint"))
            if reviewer:
                record["reviewer"] = {"name": reviewer, "source": "reported by the assistant"}
            delivered = self._advance(run)
            return run, delivered or f"{step['id']} done"

    def _capture_candidate(self, run):
        plan = run.state.get("plan")
        if not plan:
            raise GatelyError("there is no plan to hold the change to")
        changed = self._changed(run)
        if not changed:
            raise GatelyError("no file has changed since the run began")
        outside = [p for p in changed if not gitscope.matches(p, plan["allowed_paths"])]
        if outside:
            raise GatelyError("changed outside the approved plan: " + ", ".join(outside[:20]) +
                            (" ..." if len(outside) > 20 else "") +
                            f". Undo those edits, or run `gately fail {run.id} --reason ...` so the plan can change")
        fingerprint, files = gitscope.fingerprint(self.project.root, changed)
        run.state["candidate"] = {"paths": changed, "fingerprint": fingerprint, "files": files, "at": now()}

    def _check_review(self, run, parsed):
        problems = self._candidate_problems(run)
        if problems:
            raise GatelyError("files changed during the review (" + "; ".join(problems) +
                            "). A reviewer must not edit; undo those edits and submit again")
        cand = run.state["candidate"]["paths"]
        unknown = [f["path"] for f in parsed["findings"]
                   if not gitscope.valid_glob(f["path"]) or (
                       f["path"] not in cand and not (self.project.root / f["path"]).is_file())]
        if unknown:
            raise GatelyError("findings cite files that do not exist: " + ", ".join(sorted(set(unknown))))
        blocking = [f for f in parsed["findings"] if f["severity"] in ("blocker", "major")]
        failed_states = [c for c in parsed.get("checked", []) if c["result"] == "fail"]
        run.state["last_review_states"] = parsed.get("checked", [])
        run.state["last_review"] = {"findings": parsed["findings"], "verdict": parsed["verdict"], "at": now()}
        if blocking:
            return f"{len(blocking)} blocking finding(s)"
        if failed_states:
            return f"{len(failed_states)} state(s) not handled: " + "; ".join(c["text"][:60] for c in failed_states[:3])
        if parsed["verdict"] == "fail":
            return "the verdict is fail"
        return None

    def fail(self, run_id, reason):
        reason = " ".join((reason or "").split())
        if len(reason) < 8:
            raise GatelyError("say what is blocking, in a sentence")
        with self._run(run_id, "fail") as run:
            step = self._step(run)
            if run.state["status"] != "active" or step["type"] == "gate":
                raise GatelyError(self.next_action(run.state, prefix="there is no active step to fail. "))
            return run, self._fail_step(run, reason)

    def run_checks(self, run_id=None):
        with self._run(run_id, "run-checks") as run:
            step = self._step(run)
            if run.state["status"] != "active" or step["type"] != "script":
                raise GatelyError(self.next_action(run.state, prefix="no checks to run now. "))
            self._here(run)
            approved = self._approved_checks()
            if step.get("checks"):
                todo = [{"id": c, "use": c, "required": True} for c in step["checks"]]
            else:
                todo = run.state["plan"]["checks"]
            for check in todo:
                if "builtin" in check:
                    continue
                if "use" in check:
                    if check["use"] not in approved:
                        raise GatelyError(f"no approved project check named {check['use']!r}")
                else:
                    plan_now = artifacts.file_hash(artifacts.plan_path(run))
                    if not run.state.get("plan_approved_hash") or run.state["plan_approved_hash"] != run.state[
                            "plan_hash"] or plan_now != run.state["plan_hash"]:
                        raise GatelyError("these commands have not been approved by a person, or plan.json changed "
                                        "after approval; gately will not run them")
            problems = self._candidate_problems(run)
            if problems:
                raise GatelyError("files changed since the implement step: " + "; ".join(problems) +
                                f". Undo them, or run `gately fail {run.id} --reason ...` to go back")
            changed = self._changed(run) if run.state["baseline"].get("git") else []
            before, _ = gitscope.fingerprint(self.project.root, changed)
            results = []
            for check in todo:
                argv = artifacts.resolve_argv(check, approved)
                seq = len(run.state["checks"]) + len(results) + 1
                log = run.evidence / f"{seq:03d}-{check['id']}.log"
                if "builtin" in check:
                    result = self._builtin(check, changed, log)
                else:
                    result = checks.run_one(self.project.root, check["id"], argv, check.get("timeout", 900), log)
                after_changed = self._changed(run) if run.state["baseline"].get("git") else []
                after, _ = gitscope.fingerprint(self.project.root, after_changed)
                if after != before:
                    result["status"] = "fail"
                    result["note"] = "the check changed files, so its result is not about the reviewed change"
                result.update(seq=seq, step=step["id"], fingerprint=before, required=check.get("required", True),
                              regression=bool(check.get("regression")))
                result["log"] = str(Path(result["log"]).relative_to(run.dir))
                results.append(result)
            run.state["checks"].extend(results)
            run.event("checks", step=step["id"], fingerprint=before,
                      results=[{k: r[k] for k in ("id", "status", "exit", "seconds", "output_sha256")} for r in results])
            if step.get("expect") == "regression-fails":
                reg = [r for r in results if r["regression"]]
                ok = bool(reg) and all(r["status"] == "fail" and r["exit"] not in (126, 127) and not r.get("note")
                                       for r in reg)
                why = "the regression check passed, so the bug is not reproduced"
            else:
                ok = all(r["status"] == "pass" for r in results if r["required"])
                why = "required check(s) failed: " + ", ".join(r["id"] for r in results
                                                               if r["required"] and r["status"] != "pass")
            if ok:
                run.state["steps"][step["id"]].update(status="done", finished_at=now())
                outcome = self._advance(run) or f"{step['id']} done"
            else:
                outcome = self._fail_step(run, why)
            return run, results, outcome

    def _builtin(self, check, changed, log):
        started = time.monotonic()
        allow_mono = identity.allows_monospace(identity.get(self.project) or "")
        findings = designlint.scan(self.project.root, changed, allow_mono=allow_mono, levels=taste.levels())
        errors = [f for f in findings if f["level"] == "error"]
        lines = [f"{f['level']} {f['path']}:{f['line']} {f['rule']}: {f['detail']}" for f in findings]
        summary = f"gately design check: {len(errors)} error(s), {len(findings) - len(errors)} warning(s) in {len(changed)} changed file(s)"
        text = "\n".join([summary] + lines) + "\n"
        Path(log).write_text(text, encoding="utf-8")
        return {"id": check["id"], "argv": ["gately", check["builtin"]], "exit": 1 if errors else 0,
                "status": "fail" if errors else "pass", "seconds": round(time.monotonic() - started, 2),
                "output_sha256": hashlib.sha256(text.encode()).hexdigest(), "log": str(log),
                "tail": ([summary] + lines)[-25:], "at": now(), "findings": findings[:200]}

    def _browser_decision(self, run_id):
        """Open the review page from the local server and wait for the owner's decision there. Returns the decision,
        a dict with an error, or None when there is no page to decide on (the dialog is used instead)."""
        run = Run(self.project, self._pick(run_id))
        run.load()
        step = self._step(run)
        if run.state["status"] != "waiting" or not step or step["type"] != "gate":
            return None
        page = self._review_page(run, step, self._gate_summary(run, step))
        if page is None:
            return None
        if self.browser is not None:
            return self.browser(run, step, page)
        data = live.start(run.dir)
        link = live.url(data) + "files/" + Path(page).relative_to(run.artifacts).as_posix()
        marker = _read_json(run.dir / ASK_FILE)
        if marker:  # opened by `gately ask`: keep the link, so a closed tab can be opened again
            marker["link"] = link
            atomic_write(run.dir / ASK_FILE, json.dumps(marker))
        self._open_url(link)
        sys.stderr.write(f"\nWaiting for your decision in the browser (up to an hour):\n{link}\n")
        entry = live.wait_decision(run.dir, 3600)
        live.stop(run.dir)
        if entry is None:
            return {"error": "no decision came from the browser within an hour; run gately approve again"}
        return entry

    # ------------------------------------------------------------ approvals the AI opens (the person still decides)
    def ask(self, run_id=None):
        """Open the approval for the owner in the background and return at once. The owner decides on the review page
        and confirms in gately's window; the assistant follows with ask_wait."""
        run = Run(self.project, self._pick(run_id))
        run.load()
        step = self._step(run)
        stopped = run.state["status"] == "stopped" and step
        if not stopped and (run.state["status"] != "waiting" or not step or step["type"] != "gate"):
            raise GatelyError(self.next_action(run.state, prefix="nothing is waiting for the owner. "))
        if not (sys.platform == "darwin" and shutil.which("osascript")):
            raise GatelyError(f"On this computer the owner approves in a Terminal: gately approve {run.id}")
        marker = run.dir / ASK_FILE
        current = _read_json(marker)
        if current.get("step") == step["id"] and _alive(current.get("pid")) and not (run.dir / ASK_RESULT).is_file():
            link = current.get("link")
            if link:
                self._open_url(link)
            return run, (f"Already waiting for you in the browser at '{step['id']}'."
                         + (f" Opened the page again: {link}" if link else "")
                         + f"\nNext (assistant): gately ask {run.id} --wait --timeout 100")
        (run.dir / ASK_RESULT).unlink(missing_ok=True)
        log = open(run.dir / "ask.log", "ab")
        child = subprocess.Popen([sys.executable, "-I", "-B", str(live.MAIN), "_ask", f"--run={run.id}"],
                                 cwd=str(self.project.root), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True)
        atomic_write(marker, json.dumps({"pid": child.pid, "started_at": now(), "step": step["id"]}))
        return run, ("Waiting for you in the browser: the approval page is opening. Read it, then press Approve or "
                     "Send back there. Only you press Approve.\n"
                     f"Next (assistant): gately ask {run.id} --wait --timeout 100, until it says what they decided.")

    def ask_wait(self, run_id=None, timeout=100):
        """What the owner decided in the approval opened by ask, waiting up to timeout seconds. Reads files only."""
        rid = self._pick(run_id)
        run_dir = Run(self.project, rid).dir
        deadline = time.monotonic() + max(0, timeout)
        while True:
            marker = _read_json(run_dir / ASK_FILE)
            result = _read_json(run_dir / ASK_RESULT)
            if result and (not marker or result.get("step") == marker.get("step")):
                outcome = result.get("outcome", "not confirmed")
                if outcome in AGAIN:
                    return outcome, AGAIN[outcome].format(rid=rid)
                return outcome, result.get("text", "")
            if not marker:
                raise GatelyError("no approval is open for this run; run gately ask first")
            if not _alive(marker.get("pid")):
                return "no decision", AGAIN["no decision"].format(rid=rid)
            if time.monotonic() >= deadline:
                return "waiting", "the owner has not decided yet; run gately ask --wait again"
            time.sleep(1)

    def _ask_child(self, run_id):
        """The background half of ask: today's browser approval and confirmation window, with the outcome recorded."""
        run = Run(self.project, self._pick(run_id))
        run.load()
        step = self._step(run)
        step_id = step["id"] if step else None
        try:
            _, text = self.approve(run.id)
        except GatelyError as error:
            text = str(error)
        after = Run(self.project, run.id)
        after.load()
        if (step_id and after.state["steps"].get(step_id, {}).get("status") == "done") or text.startswith("one more round"):
            outcome = "approved"
        elif text.startswith("sent back"):
            outcome = "sent back"
        elif "no decision" in text:
            outcome = "no decision"
        else:
            outcome = "not confirmed"
        atomic_write(run.dir / ASK_RESULT, json.dumps({"outcome": outcome, "text": text, "at": now(), "step": step_id}))

    def _open_url(self, link):
        if sys.platform == "darwin" and shutil.which("open"):
            subprocess.run(["open", link], check=False, capture_output=True)

    def approve(self, run_id=None):
        decision = None
        if self.browser is not None or (self.confirmer is None and sys.platform == "darwin" and shutil.which("osascript")):
            decision = self._browser_decision(run_id)
        with self._run(run_id, "approve") as run:
            state = run.state
            step = self._step(run)
            if state["status"] == "stopped":
                record = state["steps"][step["id"]]
                answer, _ = self._ask(f"Allow one more round for '{step['id']}'?",
                                      self._summary(run) + f"\n\nIt failed {record['failures']} times. "
                                      f"Last reason: {record.get('last_failure')}")
                if answer != "approve":
                    return run, "not approved"
                record["failures"] = step.get("max_failures", 2) - 1
                state.setdefault("approvals", []).append({"step": step["id"], "kind": "extra-round", "at": now()})
                run.event("approve", step=step["id"], kind="extra-round")
                self._send_to(run, step.get("on_fail") or step["id"], "extra round approved by the owner", by="owner")
                return run, "one more round allowed"
            if state["status"] != "waiting" or step["type"] != "gate":
                raise GatelyError(self.next_action(state, prefix="nothing is waiting for approval. "))
            if "plan" in step.get("show", []):
                if artifacts.file_hash(artifacts.plan_path(run)) != state.get("plan_hash"):
                    raise GatelyError("plan.json changed after it was submitted; send the run back to the plan step")
            if decision is not None and decision.get("error"):
                return run, "not approved: " + decision["error"]
            if decision is not None:
                answer, reason, got = decision["decision"], "", ""
                rv = review.parse(run, decision["review"], "browser review")
                wanted, learned, picked = review.apply(run, rv) if rv else ([], [], [])
                if rv:
                    run.event("review", step=step["id"], changes=len(wanted), loved=len(learned),
                              picked=[p["text"][:60] for p in picked], via="browser")
            else:
                summary = self._gate_summary(run, step)
                page = self._review_page(run, step, summary)
                if page is not None:
                    self._open(page)
                sys.stderr.write("\n" + self._gate_details(run, step) + (f"\nPage: {page}\n" if page else "\n"))
                answer, reason = self._ask(step.get("title", "Approve"), self._dialog_text(summary, page is not None),
                                           allow_sendback=True)
                got = self._collect_notes(run, step)
                rv, wanted, picked = self._collect_review(run, step)
            if step.get("picks"):
                wanted = [n for n in wanted if n.get("section") != "direction"] if answer == "approve" else wanted
            if rv:
                got += f"; your review read ({len(wanted)} change(s)" + (f", picked {picked[0]['text'][:30]}" if picked else "") + ")"
            if decision is not None:
                what = run.state["request"][:80]
                if answer == "sendback":
                    n = len(wanted)
                    text = (f"Send back \"{what}\" with {n} change{'s' if n != 1 else ''}?\n\nThe assistant gets every "
                            "comment and note you left, with where you placed it.")
                    ok, _ = self._ask("Confirm: send it back", text, confirm_label="Send back")
                else:
                    pick = f" with {picked[0]['text'][:60]}" if picked else ""
                    extra = (f"\n\nYour {len(wanted)} comment{'s' if len(wanted) != 1 else ''} go along"
                             + (" to the design step." if step.get("picks") else " and get made in the next steps."
                                if self._builds_later(run, step) else
                                " on record only: nothing after this step changes the code. Send back to have them made.")
                             if wanted else "")
                    ok, _ = self._ask("Confirm: approve", f"Approve \"{what}\"{pick} and continue?{extra}",
                                      confirm_label="Approve")
                if ok != "approve":
                    return run, "not confirmed; decide again on the page and run gately approve again" + got
            if answer == "approve" and wanted and decision is None:
                again, _ = self._ask("Send your changes back instead?",
                                     f"Your review asks for {len(wanted)} change(s). Approve anyway, or send it back so "
                                     "they get made?", allow_sendback=True)
                answer = "sendback" if again == "sendback" else again
            if answer == "approve" and step.get("picks") and not picked and not wanted:
                return run, "not approved: pick a look on the page (or say what to take from each), press Approve my pick, then approve again" + got
            if answer == "cancel":
                return run, "not approved (cancelled)" + got
            if answer == "sendback":
                if not reason and not wanted and not notes.open_notes(run):
                    again, reason = self._ask("What should change?", "Type what to change, then press Send back.", ask_reason=True)
                    if again != "sendback":
                        return run, "not sent back (cancelled)" + got
                target = step.get("sendback_to") or self._previous_agent(run)
                waiting = len(notes.open_notes(run))
                why = (reason or "changes from your review") + (f" (plus {waiting} review note(s) in your brief)" if waiting else "")
                self._send_to(run, target, why, by="owner")
                return run, f"sent back to {target}" + got
            if step.get("picks"):
                waiting = notes.open_notes(run)
                latest = max([n.get("round", 0) for n in waiting] + [0])
                state["look_choice"] = {"picked": [p["text"] for p in picked],
                                        "notes": [self._located(n, latest) for n in waiting], "at": now()}
            hashes = {sid: state["steps"][sid].get("report_hash") for sid in step.get("show", []) if sid in state["steps"]}
            if "plan" in step.get("show", []):
                state["plan_approved_hash"] = state["plan_hash"]
                hashes["plan"] = state["plan_hash"]
            state.setdefault("approvals", []).append({"step": step["id"], "kind": "gate", "at": now(), "shown": hashes})
            state["steps"][step["id"]].update(status="done", finished_at=now())
            run.event("approve", step=step["id"], kind="gate", shown=hashes)
            saved_look = self._save_identity(run, step)
            carry = (None if step.get("picks") or not self._builds_later(run, step)
                     else next((w.get("round") for w in wanted if w.get("round")), None))
            closed = notes.close_open(run, f"approved at {step['id']}", keep_round=carry)
            if saved_look:
                got += "; this project's look is saved"
            if carry is not None:
                got += f"; your {len(wanted)} note(s) go to the next steps to be made"
            return run, (self._advance(run) or "approved") + got + (
                f" ({closed} earlier note(s) closed)" if closed else "")


    def _open(self, path):
        """On a Mac, open a page for a real person (never during tests)."""
        if self.confirmer is None and sys.platform == "darwin" and shutil.which("open"):
            subprocess.run(["open", str(path)], check=False, capture_output=True)

    def _save_identity(self, run, step):
        """When the design that carries a new project's look is approved, keep the look for the project."""
        if not run.state.get("needs_identity") or "design" not in step.get("show", []):
            return False
        path = run.artifacts / "identity.md"
        if not path.is_file():
            return False
        identity.save(self.project, path.read_text(encoding="utf-8"), run.id)
        run.state["needs_identity"] = False
        run.event("identity", step=step["id"])
        return True

    def _collect_review(self, run, step):
        since = run.state["steps"].get(step["id"], {}).get("started_ts", 0)
        found = review.find_saved(run.id, step["id"], since)
        if not found:
            return None, [], []
        rv = review.read(run, found[-1])
        if rv is None:
            return None, [], []
        new, learned, picked = review.apply(run, rv)
        run.event("review", step=step["id"], changes=len(new), loved=len(learned), picked=[p["text"][:60] for p in picked])
        return rv, new, picked

    @staticmethod
    def _located(n, latest):
        """A note's text with where it was placed, so the next step knows which direction and element it means."""
        where = str(n.get("frame") or "").strip()
        element = " ".join(str(n.get("element_text") or "").split())
        if element and element != "overall":
            where = (where + ": " if where else "") + '"' + element[:50] + '"'
        old = "" if n.get("round", 0) == latest else " (earlier round, already handled)"
        return n["text"].strip() + (f" [on {where}]" if where else "") + old

    def fork(self, run_id, pick, into):
        """Owner: carry a run whose look was picked on in another clone of the project, from the design step, with a
        different pick. The original run is not touched. Two runs never share a folder, so they never edit the same files."""
        src = Run(self.project, self._pick(run_id))
        src.load()
        steps = src.state["workflow"]["steps"]
        at = next((i for i, s in enumerate(steps) if s.get("picks")), None)
        if at is None or src.state["steps"][steps[at]["id"]].get("status") != "done":
            raise GatelyError("fork works on a ui run whose look has been picked; this one has not reached that point")
        target = Engine(into, confirmer=self.confirmer, browser=self.browser)
        if not target.project.is_git:
            raise GatelyError(f"{into} is not a git repository: clone this project there first (git clone <this folder> <new folder>)")
        if target.project.id == self.project.id:
            raise GatelyError("fork into a separate clone of the project (git clone), not this folder or one of its worktrees")
        letter = (pick or "").strip().upper()[:1]
        directions = self._page_items(src, steps[at], self._gate_summary(src, steps[at])).get("directions", [])
        chosen = [d["text"] for d in directions if d["text"].upper().startswith(letter + ":")]
        if not letter or not chosen:
            raise GatelyError(f"no direction {pick!r} in run {src.id}; the directions are " +
                              ", ".join(d["text"][:1] for d in directions))
        request = src.state["request"]
        ok, _ = self._ask("Fork this run", f"Carry \"{request[:80]}\" on in {target.project.name} with look "
                          f"{chosen[0][:70]}?\n\nIt starts at the design step. The original run is not changed.",
                          confirm_label="Fork")
        if ok != "approve":
            return None, "not forked (cancelled)"
        store = src.dir / "notes.json"
        src_notes = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else []
        picked_notes = [n for n in src_notes if n.get("step") == steps[at]["id"]]
        latest = max([n.get("round", 0) for n in picked_notes] + [0])
        target.project.ensure()
        with locked(target.project.dir):
            run = Run(target.project, target.project.new_run_id(request))
            state = {
                "version": 1, "id": run.id, "project": target.project.id, "project_name": target.project.name,
                "worktree": str(target.project.root), "request": request, "area": src.state.get("area"),
                "workflow": src.state["workflow"], "status": "active", "index": at,
                "steps": {s["id"]: {"status": "pending", "failures": 0} for s in steps},
                "baseline": gitscope.baseline(target.project.root, True),
                "criteria": dict(src.state.get("criteria") or {}), "states": list(src.state.get("states") or []),
                "needs_identity": not identity.get(target.project), "plan": None, "plan_hash": None,
                "plan_approved_hash": None, "candidate": None, "checks": [],
                "approvals": [dict(a, forked_from=src.id) for a in src.state.get("approvals", [])
                              if a.get("step") in {s["id"] for s in steps[:at + 1]}],
                "sendbacks": [], "created_at": now(), "finished_at": None,
                "forked_from": {"run": src.id, "project": self.project.name, "chain_head": src.chain_head(), "pick": letter},
                "look_choice": {"picked": chosen, "notes": [self._located(n, latest) for n in picked_notes],
                                "at": now(), "forked_from": src.id},
            }
            for s in steps[:at + 1]:
                state["steps"][s["id"]] = dict(src.state["steps"][s["id"]])
            run.create(state)
            for s in steps[:at + 1]:
                name = src.state["steps"][s["id"]].get("report")
                if name and (src.artifacts / name).is_file():
                    shutil.copy2(src.artifacts / name, run.artifacts / name)
            if (src.artifacts / "directions").is_dir():
                shutil.copytree(src.artifacts / "directions", run.artifacts / "directions")
            if picked_notes:
                atomic_write(run.dir / "notes.json", json.dumps(
                    [dict(n, status="addressed", closed_reason="picked in the original run") for n in picked_notes],
                    indent=2, ensure_ascii=False) + "\n")
            run.event("fork", source=src.id, source_project=self.project.name, source_chain_head=src.chain_head(),
                      pick=chosen[0][:80])
            target._advance(run)
            run.save()
        target.refresh()
        return run, f"forked into {target.project.name} as {run.id}, at step {target._step(run)['id']}"

    def _builds_later(self, run, step):
        """True when a step after this gate still writes code, so notes approved here can still be made."""
        steps = run.state["workflow"]["steps"]
        at = next((i for i, s in enumerate(steps) if s["id"] == step["id"]), len(steps))
        return any(s.get("implements") for s in steps[at + 1:])

    def _next_steps(self, run, step):
        """The steps an approval here starts, up to and including the next time the owner decides."""
        steps = run.state["workflow"]["steps"]
        at = next((i for i, s in enumerate(steps) if s["id"] == step["id"]), len(steps))
        out = []
        for s in steps[at + 1:]:
            out.append({"type": s["type"], "title": s.get("title") or s["id"]})
            if s["type"] == "gate":
                break
        return out

    def _review_page(self, run, step, summary=None):
        """The page a gate opens: three directions, the mockup, or the screenshots before and after."""
        summary = self._page_items(run, step, summary or self._gate_summary(run, step))
        summary["builds_later"] = bool(step.get("picks")) or self._builds_later(run, step)
        if step.get("picks"):
            pages = []
            spec = artifacts.TEMPLATES.get("direction", {})
            for letter in spec.get("directions", []):
                rel = f"directions/{letter}.html"
                if (run.artifacts / rel).is_file():
                    name = next((d["text"] for d in summary.get("directions", []) if d["text"].startswith(letter.upper() + ":")), letter.upper())
                    pages.append((letter, name.split(":", 1)[-1].strip()[:60], rel))
            if pages:
                return review.build_directions(run, step["id"], pages, summary)
        for item in step.get("show", []):
            record = run.state["steps"].get(item, {})
            if record.get("mockup") and (run.artifacts / record["mockup"]).is_file():
                return review.build_mockup(run, step["id"], run.artifacts / record["mockup"], summary)
        groups = []
        for item in step.get("show", []):
            shots = run.state["steps"].get(item, {}).get("screenshots") or []
            if shots:
                title = "Before" if item == "design" else ("After" if item == "review" else item)
                groups.append((title, [(s["label"], s["path"]) for s in shots]))
        return review.build_screens(run, step["id"], groups, summary)

    def review(self, run_id=None):
        """Build (and on a Mac open) the click-to-comment page for the current gate, or the latest design."""
        run = Run(self.project, self._pick(run_id))
        run.load()
        step = self._step(run)
        if not step or step["type"] != "gate":
            step = {"id": "review", "show": [s["id"] for s in run.state["workflow"]["steps"]]}
        page = self._review_page(run, step, self._gate_summary(run, step))
        if page is None:
            raise GatelyError("this run has no mockup or screenshots yet")
        self._open(page)
        return page

    def _collect_notes(self, run, step):
        """Import notes the owner saved from the review page while the gate was open."""
        since = run.state["steps"].get(step["id"], {}).get("started_ts", 0)
        found = notes.find_saved(run.id, since)
        if not found:
            return ""
        imported, learned = notes.import_file(run, found[-1])
        if not imported:
            return ""
        run.event("notes", step=step["id"], count=len(imported), learned=len(learned), file=found[-1].name)
        return f"; {len(imported)} note(s) read" + (f", {len(learned)} added to your taste" if learned else "")

    # ------------------------------------------------------------------ live design
    def live_start(self, run_id=None):
        with self._run(run_id, "live") as run:
            step = self._step(run)
            if run.state["status"] != "active" or not step or step["type"] != "agent":
                raise GatelyError("live design runs during an assistant step, with the design to review")
            data = live.start(run.dir)
            try:
                run.event("live", step=step["id"], what="start", port=data["port"])
            except Exception:
                live.stop(run.dir)
                raise
        self._open(live.url(data))
        return run, live.url(data)

    def live_wait(self, run_id=None, timeout=300):
        run = Run(self.project, self._pick(run_id))
        run.load()
        if not live.info(run.dir):
            raise GatelyError("no live session is running; start one with `gately live start`")
        items = live.wait(run.dir, timeout)
        if items:
            with self._run(run.id, "live") as locked_run:
                locked_run.event("live", what="feedback", count=len(items),
                                 kinds=sorted({i["kind"] for i in items}))
        return items

    def live_publish(self, run_id, round_no, labels, text=None):
        run = Run(self.project, self._pick(run_id))
        run.load()
        variants = live.publish(run.dir, round_no, labels, text)
        if text:
            live.say(run.dir, text)
        return variants

    def live_say(self, run_id, text, done_ids=()):
        run = Run(self.project, self._pick(run_id))
        run.load()
        live.say(run.dir, text, done_ids)

    def live_stop(self, run_id=None):
        run = Run(self.project, self._pick(run_id))
        run.load()
        return live.stop(run.dir)

    def import_notes(self, run_id, path=None):
        with self._run(run_id, "notes") as run:
            if path is None:
                found = notes.find_saved(run.id)
                if not found:
                    raise GatelyError(f"no gately-notes-{run.id}*.json in {notes.downloads()}; pass --file")
                path = found[-1]
            imported, learned = notes.import_file(run, path)
            run.event("notes", step=self._step(run)["id"] if self._step(run) else None, count=len(imported),
                      learned=len(learned), file=Path(path).name)
            return run, imported, learned

    def _previous_agent(self, run):
        steps = run.state["workflow"]["steps"]
        for i in range(run.state["index"] - 1, -1, -1):
            if steps[i]["type"] == "agent":
                return steps[i]["id"]
        raise GatelyError("there is no earlier step to send it back to")

    def sendback(self, run_id, to, reason):
        with self._run(run_id, "sendback") as run:
            if run.state["status"] not in OPEN:
                raise GatelyError(f"run is {run.state['status']}")
            target = self._index_of(run, to)
            answer, typed = self._ask(f"Send run {run.id} back to '{to}'?", self._summary(run) + f"\n\nReason: {reason}")
            if answer != "approve":
                return run, "not sent back"
            self._send_to(run, run.state["workflow"]["steps"][target]["id"], reason, by="owner")
            return run, f"sent back to {to}"

    def skip(self, run_id, reason):
        reason = " ".join((reason or "").split())
        if len(reason) < 8:
            raise GatelyError("give the reason for skipping in a sentence")
        with self._run(run_id, "skip") as run:
            step = self._step(run)
            if run.state["status"] != "active" or not step.get("optional"):
                raise GatelyError("only an optional step can be skipped, and only while it is active")
            run.state["steps"][step["id"]].update(status="skipped", finished_at=now(), skip_reason=reason)
            run.event("skip", step=step["id"], reason=reason)
            return run, self._advance(run) or f"{step['id']} skipped"

    def escalate(self, run_id, reason):
        with self._run(run_id, "escalate") as run:
            if run.state["workflow"]["name"] != "small" or run.state["status"] != "active":
                raise GatelyError("only an open small run can be escalated")
            if run.state["index"] != 0:
                raise GatelyError("escalate during the first step, before the checks run")
            wf = workflows.load("standard", self.project.root)
            run.state.update(workflow=wf, criteria={}, plan=None, plan_hash=None, plan_approved_hash=None,
                             candidate=None, steps={s["id"]: {"status": "pending", "failures": 0} for s in wf["steps"]})
            run.event("escalate", to="standard", reason=reason, workflow_hash=wf["hash"])
            self._enter(run, 0, f"escalated from small: {reason}")
            return run, "now a standard run"

    def abort(self, run_id=None):
        with self._run(run_id, "abort") as run:
            if run.state["status"] not in OPEN:
                raise GatelyError(f"run is already {run.state['status']}")
            answer, _ = self._ask(f"Abort run {run.id}?", self._summary(run) + "\n\nFiles stay as they are.")
            if answer != "approve":
                return run, "not aborted"
            run.state.update(status="aborted", finished_at=now())
            run.event("abort")
            return run, "aborted"

    def _deliver(self, run):
        problems = self._verify(run, final=True)
        if problems:
            run.state["status"] = "stopped"
            run.event("delivery-blocked", problems=problems)
            return "not delivered: " + "; ".join(problems)
        run.state.update(status="delivered", finished_at=now())
        run.event("delivered")
        return "delivered"

    def _verify(self, run, final=False):
        problems = list(run.verify_chain())
        for i, step in enumerate(run.state["workflow"]["steps"]):
            record = run.state["steps"][step["id"]]
            if record.get("status") == "done" and record.get("report_hash"):
                if artifacts.file_hash(run.artifacts / record["report"]) != record["report_hash"]:
                    problems.append(f"{record['report']} changed after it was submitted")
        if run.state.get("plan_hash") and artifacts.file_hash(artifacts.plan_path(run)) != run.state["plan_hash"]:
            problems.append("plan.json changed after it was submitted")
        if run.state.get("candidate") and run.state["status"] != "delivered":
            problems += self._candidate_problems(run)
        if final and run.state.get("candidate"):
            fp = run.state["candidate"]["fingerprint"]
            scripts = [s for s in run.state["workflow"]["steps"] if s["type"] == "script" and s.get("expect", "pass") == "pass"]
            for step in scripts:
                latest = {}
                for r in run.state["checks"]:
                    if r["step"] == step["id"]:
                        latest[r["id"]] = r
                if not latest or any(r["required"] and (r["status"] != "pass" or r["fingerprint"] != fp)
                                     for r in latest.values()):
                    problems.append(f"the checks of step {step['id']} did not all pass on the delivered change")
        return problems

    def check(self, run_id=None):
        run = Run(self.project, self._pick(run_id))
        with locked(run.dir):
            run.state = json.loads(run.state_path.read_text(encoding="utf-8"))
            problems = self._verify(run)
            plan = run.state.get("plan")
            if plan and run.state["baseline"].get("git") and run.state["status"] in OPEN and Path(
                    run.state["worktree"]) == self.project.root:
                outside = [p for p in self._changed(run) if not gitscope.matches(p, plan["allowed_paths"])]
                if outside:
                    problems.append("changed outside the plan: " + ", ".join(outside[:20]))
        return run, problems

    # ------------------------------------------------------------------ reading
    def status(self, run_id=None):
        run = Run(self.project, self._pick(run_id))
        run.load()
        return run

    def runs(self):
        out = []
        for rid in self.project.run_ids():
            state = json.loads((self.project.runs_dir / rid / "state.json").read_text(encoding="utf-8"))
            out.append(state)
        return out

    def _summary(self, run):
        state = run.state
        step = self._step(run)
        return (f"Run {run.id} ({state['workflow']['name']}) in {state['project_name']}\n"
                f"Request: {state['request'][:300]}\nStep: {step['id'] if step else '-'}")

    def _gate_summary(self, run, step):
        """What a gate asks the owner to approve, as data: one source for the dialog and the browser page."""
        state = run.state
        show = step.get("show", [])
        out = {"title": step.get("title", "Approve"), "request": state["request"], "run": run.id, "goal": "",
               "direction": "", "criteria": [], "checks": [], "files": [], "choices": {"clash": [], "new": [], "liked": []},
               "results": [], "kind": step["id"], "goal_md": "", "direction_md": "", "direction_label": "", "out_of_scope_md": "",
               "next": self._next_steps(run, step) if step.get("type") == "gate" else []}
        for item in show:
            record = state["steps"].get(item, {})
            if record.get("report"):
                found = artifacts.sections((run.artifacts / record["report"]).read_text(encoding="utf-8"))
                if not out["goal"] and found.get("Goal"):
                    out["goal"] = " ".join(found["Goal"].split())[:280]
                if not out["goal_md"] and (found.get("Goal") or found.get("Bug")):
                    out["goal_md"] = (found.get("Goal") or found.get("Bug"))[:20000]
                if not out["out_of_scope_md"] and found.get("Out of scope"):
                    out["out_of_scope_md"] = found["Out of scope"][:20000]
                for name in ("Chosen direction", "Approach"):
                    if not out["direction"] and found.get(name):
                        out["direction"] = " ".join(found[name].split())[:320]
                        out["direction_md"] = found[name][:20000]
                        out["direction_label"] = name
            if record.get("choices"):
                sorted_ = taste.compare(record["choices"])
                out["choices"]["clash"] += [{"choice": c, "because": d} for c, d in sorted_["clash"]]
                out["choices"]["new"] += [c for c, _ in sorted_["new"]]
                out["choices"]["liked"] += [c for c, _ in sorted_["liked"]]
        if any(i in show for i in ("requirement", "solo", "reproduce")) and state.get("criteria"):
            out["criteria"] = [f"{k}: {v}" for k, v in state["criteria"].items()]
        out["states"] = list(state.get("states") or []) if any(i in show for i in ("requirement", "solo")) else []
        if "plan" in show and state.get("plan"):
            approved = self._approved_checks()
            out["files"] = list(state["plan"]["allowed_paths"])
            for c in state["plan"]["checks"]:
                if "builtin" in c:
                    out["checks"].append({"name": "gately design check", "detail": "built in, runs no command",
                                          "command": None})
                elif "use" in c and c["use"] not in approved:
                    out["checks"].append({"name": c["id"], "detail": f"project check {c['use']} is no longer approved",
                                          "command": None})
                else:
                    argv = artifacts.resolve_argv(c, approved)
                    out["checks"].append({"name": " ".join(argv)[:90], "command": shlex.join(argv),
                                          "detail": "a check you approved before" if "use" in c else "a new command"})
        if "checks" in show:
            latest = {}
            for r in state["checks"]:
                latest[r["id"]] = r
            out["results"] = [{"id": k, "status": v["status"], "seconds": v["seconds"]} for k, v in latest.items()]
        return out

    def _page_items(self, run, step, s):
        """The gate summary as items the review page lets the owner decide on one by one."""
        ch = s["choices"]
        page = {"run": run.id, "step": step["id"], "request": s["request"], "goal": s["goal"],
                "direction": s["direction"], "kind_label": s["title"],
                "choices": [{"text": c["choice"], "tag": "Clashes with your dislike: " + re.sub(r"\s*\(\d{4}-.*$", "", c["because"])} for c in ch["clash"]]
                + [{"text": c, "tag": "New to you"} for c in ch["new"]]
                + [{"text": c, "tag": "Matches what you like"} for c in ch["liked"]],
                "criteria": [{"text": c} for c in s["criteria"]],
                "checks": [{"text": c.get("command") or c["name"], "tag": c["detail"], "command": bool(c.get("command"))}
                           for c in s["checks"]],
                "states": [{"text": x} for x in s.get("states", [])],
                "directions": [], "files": list(s["files"]), "results": list(s["results"]), "next": list(s["next"]),
                "goal_md": s["goal_md"], "direction_md": s["direction_md"], "direction_label": s["direction_label"],
                "out_of_scope_md": s["out_of_scope_md"]}
        if step.get("picks"):
            record = run.state["steps"].get(step["picks"], {})
            if record.get("report"):
                found = artifacts.sections((run.artifacts / record["report"]).read_text(encoding="utf-8"))
                for letter in ("A", "B", "C"):
                    body = " ".join(found.get(f"Direction {letter}", "").split())
                    if body:
                        page["directions"].append({"text": f"{letter}: {body[:140]}", "tag": ""})
                if found.get("Recommendation"):
                    page["goal"] = "Recommended: " + " ".join(found["Recommendation"].split())[:240]
        page["clash_count"] = len(ch["clash"])
        return page

    @staticmethod
    def _dialog_text(s, has_page):
        """A short, path-free summary for the macOS dialog; the browser page has the rest."""
        lines = [s["request"][:120], ""]
        if s["goal"]:
            lines.append(s["goal"][:170] + ("..." if len(s["goal"]) > 170 else ""))
            lines.append("")
        facts = []
        if s.get("states"):
            facts.append(f"{len(s['states'])} situations it must handle (what happens when)")
        if s["criteria"]:
            n = len(s["criteria"])
            facts.append(f"{n} thing{'s' if n != 1 else ''} it must do (acceptance criteria)")
        if s["checks"]:
            names = ", ".join(c["name"].replace("node --test ", "").split("/")[-1] if c["name"] != "gately design check"
                              else "design check" for c in s["checks"])
            facts.append(f"gately will run {len(s['checks'])} check{'s' if len(s['checks']) != 1 else ''}: {names[:110]}")
        if s["files"]:
            shown = ", ".join(s["files"][:3]) + (f" and {len(s['files']) - 3} more" if len(s["files"]) > 3 else "")
            facts.append(f"May change {len(s['files'])} file{'s' if len(s['files']) != 1 else ''}: {shown}")
        ch = s["choices"]
        total = len(ch["clash"]) + len(ch["new"]) + len(ch["liked"])
        if total:
            bits = [f"{total} design choices"]
            bits.append(f"{len(ch['clash'])} clash with your dislikes" if ch["clash"] else "none clash with your dislikes")
            if ch["new"]:
                bits.append(f"{len(ch['new'])} new to you")
            facts.append(". ".join(bits[:1]) + ": " + ", ".join(bits[1:]))
        if s["results"]:
            passed = sum(1 for r in s["results"] if r["status"] == "pass")
            facts.append(f"Checks: {passed} of {len(s['results'])} passed")
        lines += [f"- {f}" for f in facts]
        lines.append("")
        if has_page:
            lines.append("It is open in your browser: everything starts as Keep, so mark only what should change, then "
                         "press Send back or Approve at the bottom.")
            lines.append("Then choose the same here. Send back makes the changes you marked; Approve moves on.")
        else:
            lines.append("Send back if something should change; gately will ask what.")
        return "\n".join(lines)

    def _gate_details(self, run, step):
        state = run.state
        lines = [self._summary(run), ""]
        for item in step.get("show", []):
            if item == "plan" and state.get("plan"):
                plan = state["plan"]
                lines.append("Files the change may touch:")
                lines += [f"  {p}" for p in plan["allowed_paths"]]
                lines.append("Commands gately will run if you approve:")
                approved = self._approved_checks()
                for c in plan["checks"]:
                    if "builtin" in c:
                        lines.append(f"  {c['id']} ({artifacts.BUILTINS[c['builtin']]})")
                        continue
                    if "use" in c and c["use"] not in approved:
                        lines.append(f"  {c['id']}: project check {c['use']!r} is no longer approved")
                        continue
                    argv = artifacts.resolve_argv(c, approved)
                    label = "project check " + c["use"] if "use" in c else "new command"
                    lines.append(f"  {c['id']} ({label}{', required' if c.get('required', True) else ''}): "
                                 f"{' '.join(argv)}")
            elif item == "checks":
                lines.append("Latest check results:")
                for r in state["checks"][-12:]:
                    lines.append(f"  {r['id']}: {r['status']} (exit {r['exit']}, {r['seconds']} s)")
            elif item in state["steps"] and state["steps"][item].get("report"):
                lines.append(f"Report: {run.artifacts / state['steps'][item]['report']}")
                for shot in state["steps"][item].get("screenshots") or []:
                    lines.append(f"  screenshot ({shot['label']}): {run.artifacts / shot['path']}")
                choices = state["steps"][item].get("choices") or []
                if choices:
                    sorted_ = taste.compare(choices)
                    if sorted_["clash"]:
                        lines.append("Design choices that clash with your dislikes:")
                        lines += [f"  {c}  (you said: {d})" for c, d in sorted_["clash"]]
                    if sorted_["new"]:
                        lines.append("Design choices new to you (like or dislike them in your notes):")
                        lines += [f"  {c}" for c, _ in sorted_["new"]]
                    if sorted_["liked"]:
                        lines.append(f"Matches your likes: {len(sorted_['liked'])} choice(s)")
                if item in ("requirement", "solo", "reproduce") and state.get("criteria"):
                    lines += [f"  {k}: {v}" for k, v in state["criteria"].items()]
        return "\n".join(lines)

    @staticmethod
    def next_action(state, prefix=""):
        rid = state["id"]
        steps = state["workflow"]["steps"]
        i = state["index"]
        step = steps[i] if 0 <= i < len(steps) else None
        status = state["status"]
        if status == "delivered":
            return prefix + "delivered; nothing left to do"
        if status == "aborted":
            return prefix + "aborted"
        if status == "stopped":
            return (prefix + f"stopped at '{step['id']}'. The assistant runs `gately ask {rid}` so the owner can allow one "
                    f"more round in gately's window; or the owner runs `gately approve {rid}`, "
                    f"`gately sendback {rid} <step> --reason ...` or `gately abort {rid}`")
        if step["type"] == "gate":
            return prefix + (f"waiting for the owner: the assistant runs `gately ask {rid}` (the owner decides in the "
                             f"browser), or the owner runs `gately approve {rid}`")
        if step["type"] == "script":
            return prefix + f"assistant: run `gately run-checks {rid}`"
        return prefix + f"assistant: read `gately prompt {rid}`, do step '{step['id']}', then `gately submit {rid}`"

    # ------------------------------------------------------------------ owner settings
    def add_check(self, check_id, argv):
        if not workflows.STEP_ID.fullmatch(check_id or ""):
            raise GatelyError("a check name is a lowercase hyphenated word")
        if not argv:
            raise GatelyError("give the command after --, for example: gately checks add unit -- npm test")
        self.project.ensure()
        answer, _ = self._ask(f"Approve the project check '{check_id}'?",
                              f"Project: {self.project.name} ({self.project.root})\n"
                              f"gately may run this whenever a run uses it:\n  {' '.join(argv)}")
        if answer != "approve":
            return "not added"
        with locked(self.project.dir):
            data = checks.approved(self.project)
            data[check_id] = {"argv": list(argv), "approved_at": now()}
            checks.save_approved(self.project, data)
        return f"check '{check_id}' approved"

    def remove_check(self, check_id):
        with locked(self.project.dir):
            data = checks.approved(self.project)
            if check_id not in data:
                raise GatelyError(f"no check named {check_id!r}")
            del data[check_id]
            checks.save_approved(self.project, data)
        return f"check '{check_id}' removed"

    def add_lesson(self, rule, area, everywhere):
        self.project.ensure()
        where = "all projects" if everywhere else f"project {self.project.name}"
        answer, _ = self._ask("Add this lesson?", f"For {where}, section {area}:\n  {rule}")
        if answer != "approve":
            return "not added"
        path = lessons.add(self.project, rule, area, everywhere)
        return f"lesson added to {path}"
