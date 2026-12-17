"""Stage reports (Markdown from templates) and plan.json: preparing, validating and parsing them."""
import json
import re
from pathlib import Path

from . import GatelyError
from .gitscope import valid_glob
from .store import sha256
from .workflows import DATA, STEP_ID, TEMPLATES

PLACEHOLDER = re.compile(r"\{\{.*?\}\}", re.S)
CRITERION = re.compile(r"^\s*[-*]\s*(AC\d+)\s*[:.)-]\s*(\S.*)$")
FINDING = re.compile(r"^\s*[-*]\s*\[(blocker|major|minor|note)\]\s+([^\s:]+):(\d+)\s+-\s+(\S.*)$", re.I)
MAX_REPORT = 256 * 1024
PLAN_FILE = "plan.json"


def template_text(key):
    return (DATA / "templates" / TEMPLATES[key]["file"]).read_text(encoding="utf-8")


def report_path(run, index, step_id):
    return run.artifacts / f"{index + 1:02d}-{step_id}.md"


def read(path):
    path = Path(path)
    if not path.is_file():
        raise GatelyError(f"missing {path.name}")
    if path.stat().st_size > MAX_REPORT:
        raise GatelyError(f"{path.name} is over 256 KB")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise GatelyError(f"{path.name} is not plain UTF-8 text; save it as UTF-8") from None


def file_hash(path):
    path = Path(path)
    return sha256(path.read_bytes()) if path.is_file() else None


def sections(text):
    found, current = {}, None
    for line in text.splitlines():
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            current = heading.group(1).strip()
            found[current] = []
        elif current is not None:
            found[current].append(line)
    return {k: "\n".join(v).strip() for k, v in found.items()}


def words(text):
    return len(re.findall(r"[A-Za-z0-9]+", text))


IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")
SHOT = re.compile(r"^\s*[-*]\s*(?:([^:]{1,40}):\s*)?(\S+\.(?:png|jpe?g))\s*$", re.I)
BUILTINS = {"design-lint": "gately design check (built in, runs no command)"}


def screenshots(text_section, base_dir, since_ts, minimum):
    """Image files listed in a section, each inside the run's folder, a real PNG or JPEG, made during this step."""
    found, problems = [], []
    base = Path(base_dir).resolve()
    for line in text_section.splitlines():
        match = SHOT.match(line)
        if not match:
            continue
        label, name = (match.group(1) or "").strip(), match.group(2)
        target = (base / name).resolve()
        if base not in target.parents:
            problems.append(f"screenshot {name} must be inside {base}")
            continue
        if not target.is_file():
            problems.append(f"screenshot {name} does not exist")
            continue
        with open(target, "rb") as stream:
            head = stream.read(8)
        if not head.startswith(IMAGE_MAGIC) or target.stat().st_size < 200:
            problems.append(f"{name} is not a PNG or JPEG image")
            continue
        if since_ts and target.stat().st_mtime < since_ts - 2:
            problems.append(f"{name} was made before this step began; take it again")
            continue
        found.append({"label": label or target.stem, "path": str(target.relative_to(base))})
    if len(found) < minimum:
        problems.append(f"at least {minimum} screenshots are needed (desktop and phone width), listed as "
                        f"'- desktop: screenshots/name.png'")
    return found, problems


STATE_LINE = re.compile(r"^\s*[-*]\s*(\S.{3,})$")
CHECKED_LINE = re.compile(r"^\s*[-*]\s*\[(pass|fail)\]\s*(\S.{3,})$", re.I)


def validate_report(key, path, baseline_hash, base_dir=None, since_ts=None, expected_states=None):
    spec = TEMPLATES[key]
    text = read(path)
    problems = []
    if file_hash(path) == baseline_hash:
        problems.append(f"{Path(path).name} has not changed since this step began")
    if PLACEHOLDER.search(text):
        problems.append("replace every {{...}} placeholder")
    found = sections(text)
    for name in spec["sections"]:
        if name not in found:
            problems.append(f"missing section '## {name}'")
        elif words(found[name]) < 1:
            problems.append(f"section '## {name}' is empty")
    if words(text) < spec["min_words"]:
        problems.append(f"too short: {words(text)} words, at least {spec['min_words']} expected")
    criteria = {}
    if spec.get("criteria"):
        for line in found.get("Acceptance criteria", "").splitlines():
            match = CRITERION.match(line)
            if match:
                if match.group(1) in criteria:
                    problems.append(f"{match.group(1)} is listed twice")
                criteria[match.group(1)] = match.group(2).strip()
        if not criteria:
            problems.append("no acceptance criteria in the form '- AC1: ...'")
    shots = []
    if spec.get("screenshots_section") and base_dir is not None:
        shots, shot_problems = screenshots(found.get(spec["screenshots_section"], ""), base_dir, since_ts,
                                           spec.get("screenshots_min", 0))
        problems += shot_problems
    for name in spec.get("requires_files", []):
        target = Path(base_dir or Path(path).parent) / name
        if not target.is_file() or target.stat().st_size < 200:
            problems.append(f"write {name} beside the report (a self-contained page: no links to the internet)")
        elif since_ts and target.stat().st_mtime < since_ts - 2:
            problems.append(f"{name} was not updated during this step")
        elif re.search(r"(?i)(src|href)\s*=\s*[\"']https?://|@import\s+url\(\s*[\"']?https?://", target.read_text(
                encoding="utf-8", errors="replace")):
            problems.append(f"{name} loads something from the internet; make it self-contained")
    choices = []
    if spec.get("choices_section"):
        choices = [re.sub(r"^\s*[-*]\s*", "", line).strip() for line in found.get(spec["choices_section"], "").splitlines()
                   if re.match(r"^\s*[-*]\s*\S", line)]
        if len(choices) < 3:
            problems.append(f"list at least three design choices under '## {spec['choices_section']}'")
    states = []
    if spec.get("states_section"):
        states = [m.group(1).strip() for m in map(STATE_LINE.match, found.get(spec["states_section"], "").splitlines()) if m]
        if len(states) < spec.get("states_min", 3):
            problems.append(f"list at least {spec.get('states_min', 3)} states and transitions under "
                            f"'## {spec['states_section']}' (end, background, after sleep, reload, reset, errors, "
                            "how the user is told)")
    checked = []
    if spec.get("checked_section"):
        for line in found.get(spec["checked_section"], "").splitlines():
            if not line.strip():
                continue
            match = CHECKED_LINE.match(line)
            if not match:
                problems.append(f"state not in the form '- [pass] what: file:line': {line.strip()[:70]}")
                continue
            checked.append({"result": match.group(1).lower(), "text": match.group(2).strip()})
        need = max(3, len(expected_states or []))
        if len(checked) < need:
            problems.append(f"check every state from the requirement ({need}) under '## {spec['checked_section']}', "
                            "each marked [pass] or [fail]")
    learned = []
    if spec.get("taste_section"):
        for line in found.get(spec["taste_section"], "").splitlines():
            match = re.match(r"^\s*[-*]\s*(like|dislike|inspiration)\s*:\s*(\S.+)$", line, re.I)
            if match:
                learned.append((match.group(1).lower(), match.group(2).strip()))
    findings, verdict = [], None
    if spec.get("findings"):
        findings, verdict, finding_problems = parse_review(found)
        problems += finding_problems
    if problems:
        raise GatelyError(f"{Path(path).name} is not ready:\n  - " + "\n  - ".join(problems))
    return {"criteria": criteria, "findings": findings, "verdict": verdict, "screenshots": shots,
            "choices": choices, "learned": learned, "states": states, "checked": checked}


def parse_review(found):
    problems, findings = [], []
    for line in found.get("Findings", "").splitlines():
        if not line.strip() or re.match(r"^\s*[-*]\s*none\.?\s*$", line, re.I):
            continue
        match = FINDING.match(line)
        if not match:
            problems.append(f"finding not in the form '- [major] path:LINE - text': {line.strip()[:80]}")
            continue
        findings.append({"severity": match.group(1).lower(), "path": match.group(2),
                         "line": int(match.group(3)), "text": match.group(4).strip()})
    first = (found.get("Verdict", "").split() or [""])[0].strip(".:,").lower()
    if first not in ("pass", "fail"):
        problems.append("the verdict must start with pass or fail")
    return findings, first, problems


def plan_path(run):
    return run.artifacts / PLAN_FILE


PLAN_SKELETON = {
    "tasks": [{"id": "t1", "outcome": "{{what will be true}}", "paths": ["{{path}}"]}],
    "allowed_paths": ["{{path or glob}}"],
    "checks": [{"id": "{{check-name}}", "argv": ["{{command}}", "{{argument}}"], "required": True,
                "criteria": ["AC1"]}],
}


def validate_plan(path, criteria, approved_checks, small):
    try:
        plan = json.loads(read(path))
    except ValueError as error:
        raise GatelyError(f"plan.json is not valid JSON: {error}") from None
    except RecursionError:
        raise GatelyError("plan.json is nested too deeply") from None
    problems = []

    def need(condition, message):
        if not condition:
            problems.append(message)

    need(isinstance(plan, dict), "plan.json must be an object")
    if not isinstance(plan, dict):
        raise GatelyError("plan.json is not ready:\n  - " + "\n  - ".join(problems))
    need(not PLACEHOLDER.search(json.dumps(plan)), "replace every {{...}} placeholder")
    extra = set(plan) - {"tasks", "allowed_paths", "checks", "notes"}
    need(not extra, f"unknown fields: {', '.join(sorted(extra))}")
    allowed = plan.get("allowed_paths")
    need(isinstance(allowed, list) and allowed and all(valid_glob(p) for p in allowed),
         "allowed_paths must be a non-empty list of relative paths or globs (no '..', no leading '/')")
    tasks = plan.get("tasks")
    need(isinstance(tasks, list) and tasks, "tasks must be a non-empty list")
    for task in tasks if isinstance(tasks, list) else []:
        need(isinstance(task, dict) and isinstance(task.get("outcome"), str) and words(task.get("outcome", "")) >= 2,
             f"task {task.get('id') if isinstance(task, dict) else task!r} needs an outcome")
    checks = plan.get("checks")
    need(isinstance(checks, list) and checks, "checks must be a non-empty list")
    ids, covered = set(), set()
    for check in checks if isinstance(checks, list) else []:
        if not isinstance(check, dict):
            problems.append("every check must be an object")
            continue
        cid = check.get("id")
        need(isinstance(cid, str) and STEP_ID.fullmatch(cid) and cid not in ids, f"check id {cid!r} must be a unique lowercase hyphenated word")
        if not isinstance(cid, str):
            continue  # the rest of the messages name the check by its id
        ids.add(cid)
        extra = set(check) - {"id", "argv", "use", "builtin", "required", "criteria", "timeout", "regression"}
        need(not extra, f"check {cid}: unknown fields {', '.join(sorted(extra))}")
        has_argv, has_use, has_builtin = "argv" in check, "use" in check, "builtin" in check
        need(has_argv + has_use + has_builtin == 1, f"check {cid}: give exactly one of argv, use or builtin")
        if has_builtin:
            need(isinstance(check["builtin"], str) and check["builtin"] in BUILTINS,
                 f"check {cid}: builtin must be one of {', '.join(BUILTINS)}")
        if has_argv:
            argv = check["argv"]
            need(isinstance(argv, list) and argv and len(argv) <= 100 and all(
                isinstance(a, str) and a and "\0" not in a and len(a) <= 4000 for a in argv),
                f"check {cid}: argv must be a non-empty list of strings")
            need(not small, f"check {cid}: a small run can only use named project checks ('use'); "
                            "approve a command with `gately checks add`, or `gately escalate`")
        if has_use:
            need(isinstance(check["use"], str) and check["use"] in approved_checks,
                 f"check {cid}: no approved project check named {check['use']!r} "
                 "(the owner adds one with `gately checks add`)")
        need(type(check.get("required", True)) is bool, f"check {cid}: required must be true or false")
        timeout = check.get("timeout", 900)
        need(type(timeout) is int and 1 <= timeout <= 3600, f"check {cid}: timeout must be 1 to 3600 seconds")
        refs = check.get("criteria", [])
        need(isinstance(refs, list) and all(isinstance(r, str) and r in criteria for r in refs),
             f"check {cid}: criteria must name acceptance criteria from the requirement ({', '.join(criteria) or 'none'})")
        if check.get("required", True) and isinstance(refs, list):
            covered.update(r for r in refs if isinstance(r, str) and r in criteria)
    missing = sorted(set(criteria) - covered)
    need(not missing, f"no required check covers {', '.join(missing)}")
    if problems:
        raise GatelyError("plan.json is not ready:\n  - " + "\n  - ".join(problems))
    return plan


def resolve_argv(check, approved_checks):
    if "builtin" in check:
        return ["gately", check["builtin"]]
    if "use" in check:
        return approved_checks[check["use"]]["argv"]
    return check["argv"]
