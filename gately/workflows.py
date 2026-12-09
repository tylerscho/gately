"""Workflow files: built in, per user (~/.gately/workflows) or per project (.gately/workflows).

A workflow is a list of steps:
  agent  an assistant does the step with a role, fills a template, then runs `gately submit`
  gate   a person approves (a macOS dialog, or a code typed at the terminal)
  script gately runs checks: the plan's checks once a gate approved that plan, or named project checks

A workflow file can never name a command. Commands come only from an approved plan or `gately checks add`.
"""
import json
import re
from pathlib import Path

from . import GatelyError
from .store import canonical, home, sha256

DATA = Path(__file__).resolve().parent / "data"
ROLES = {p.stem for p in (DATA / "roles").glob("*.md")}
TEMPLATES = json.loads((DATA / "templates" / "manifest.json").read_text(encoding="utf-8"))
STEP_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
AGENT_KEYS = {"id", "type", "role", "template", "title", "plan", "implements", "review", "optional", "on_fail",
              "max_failures", "instructions", "guides", "require_checks", "skip_when"}
GUIDES = {"design"}
GATE_KEYS = {"id", "type", "title", "show", "instructions", "sendback_to", "picks"}
SCRIPT_KEYS = {"id", "type", "title", "run", "checks", "expect", "on_fail", "max_failures"}


def sources(project_root):
    found = {}
    for origin, folder in (("built-in", DATA / "workflows"), ("user", home() / "workflows"),
                           ("project", Path(project_root) / ".gately" / "workflows")):
        if folder.is_dir():
            for path in sorted(folder.glob("*.json")):
                found[path.stem] = (origin, path)
    return found


def load(name, project_root):
    found = sources(project_root)
    if name not in found:
        raise GatelyError(f"no workflow named {name!r}; known: {', '.join(sorted(found))}")
    origin, path = found[name]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise GatelyError(f"{path} is not valid JSON: {error}") from None
    validate(data, path)
    data = {**data, "name": name}
    return {"name": name, "origin": origin, "path": str(path), "hash": sha256(canonical(data)),
            "description": data.get("description", ""), "steps": data["steps"]}


def validate(data, path):
    def fail(message):
        raise GatelyError(f"workflow {path}: {message}")

    if not isinstance(data, dict) or not isinstance(data.get("steps"), list) or not data["steps"]:
        fail("needs a non-empty list of steps")
    seen = []
    implements = plans = 0
    for step in data["steps"]:
        if not isinstance(step, dict):
            fail("every step must be an object")
        sid = step.get("id")
        if not isinstance(sid, str) or not STEP_ID.fullmatch(sid) or sid in seen:
            fail(f"step id {sid!r} must be a unique lowercase hyphenated word")
        kind = step.get("type")
        allowed = {"agent": AGENT_KEYS, "gate": GATE_KEYS, "script": SCRIPT_KEYS}.get(kind)
        if allowed is None:
            fail(f"step {sid}: type must be agent, gate or script")
        extra = set(step) - allowed
        if extra:
            fail(f"step {sid}: unknown fields {', '.join(sorted(extra))} (a workflow cannot carry commands)")
        if kind == "agent":
            if step.get("role") not in ROLES:
                fail(f"step {sid}: role must be one of {', '.join(sorted(ROLES))}")
            if step.get("template") not in TEMPLATES:
                fail(f"step {sid}: template must be one of {', '.join(sorted(TEMPLATES))}")
            if not set(step.get("guides", [])) <= GUIDES:
                fail(f"step {sid}: guides must be from {', '.join(sorted(GUIDES))}")
            if step.get("require_checks") and not step.get("plan"):
                fail(f"step {sid}: require_checks only applies to a step that writes the plan")
            plans += bool(step.get("plan"))
            implements += bool(step.get("implements"))
            if step.get("review") and not implements:
                fail(f"step {sid}: a review must come after an implementing step")
        if kind == "script":
            if step.get("run", "plan-checks") != "plan-checks" and not step.get("checks"):
                fail(f"step {sid}: run must be plan-checks, or list named project checks in checks")
            if step.get("checks") is not None and (not isinstance(step["checks"], list) or not all(
                    isinstance(c, str) and STEP_ID.fullmatch(c) for c in step["checks"])):
                fail(f"step {sid}: checks must be a list of project check names")
            if step.get("run", "plan-checks") == "plan-checks" and not step.get("checks") and not plans:
                fail(f"step {sid}: runs the plan's checks but no earlier step writes a plan")
            if step.get("expect", "pass") not in ("pass", "regression-fails"):
                fail(f"step {sid}: expect must be pass or regression-fails")
        if kind == "agent" and step.get("skip_when") not in (None, "identity"):
            fail(f"step {sid}: skip_when can only be identity")
        if kind == "gate" and step.get("sendback_to") is not None and step["sendback_to"] not in seen:
            fail(f"step {sid}: sendback_to must name an earlier step")
        if kind == "gate":
            show = step.get("show", [])
            if not isinstance(show, list) or not all(isinstance(s, str) for s in show):
                fail(f"step {sid}: show must be a list of step ids, plan or checks")
        target = step.get("on_fail")
        if target is not None and target != sid and target not in seen:
            fail(f"step {sid}: on_fail must name this step or an earlier one")
        mf = step.get("max_failures", 2)
        if type(mf) is not int or not 1 <= mf <= 10:
            fail(f"step {sid}: max_failures must be 1 to 10")
        seen.append(sid)
    if implements > 1:
        fail("only one step may implement")
