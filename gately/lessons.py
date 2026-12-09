"""Lessons both assistants get in every prompt, and raw feedback kept for later.

Sources, all read on every `gately prompt`: ~/.gately/lessons.md (every project), the project's lessons in gately's state
folder (shared by all its worktrees), and .gately/lessons.md in the repository if the team keeps one there.
Only the owner adds a lesson (`gately lesson add`, confirmed by a person).
"""
import re

from . import GatelyError
from .store import atomic_write, home, now

MAX_RULES_PER_SECTION = 5
MAX_CHARS = 6000


def files(project):
    return [("all projects", home() / "lessons.md"), ("this project", project.dir / "lessons.md"),
            ("repository", project.root / ".gately" / "lessons.md")]


def _sections(text):
    found, current = {}, "General"
    for line in text.splitlines():
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            current = heading.group(1)
            found.setdefault(current, [])
        elif line.strip().startswith(("-", "*")):
            found.setdefault(current, []).append(line.strip()[1:].strip())
    return found


def gather(project, area=None):
    wanted = {"general"} | ({area.lower()} if area else set())
    out = []
    for label, path in files(project):
        if not path.is_file():
            continue
        for section, rules in _sections(path.read_text(encoding="utf-8")).items():
            if section.lower() in wanted and rules:
                out.append(f"From {label}, {section}:")
                out += [f"- {rule}" for rule in rules]
    text = "\n".join(out)
    return text[:MAX_CHARS]


def add(project, rule, area="General", everywhere=False):
    rule = " ".join(rule.split())
    if len(rule) < 12:
        raise GatelyError("a lesson needs a full sentence: what to do and how to check it")
    path = home() / "lessons.md" if everywhere else project.dir / "lessons.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else "# Lessons\n"
    sections = _sections(text)
    if len(sections.get(area, [])) >= MAX_RULES_PER_SECTION:
        raise GatelyError(f"'{area}' already has {MAX_RULES_PER_SECTION} lessons; remove one first (`gately lesson remove`)")
    if f"## {area}" in text:
        text = re.sub(rf"(^## {re.escape(area)}\s*\n(?:[-*].*\n)*)", lambda m: m.group(1) + f"- {rule}\n", text,
                      count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\n\n## {area}\n- {rule}\n"
    atomic_write(path, text)
    return path


def remove(project, number, area="General", everywhere=False):
    path = home() / "lessons.md" if everywhere else project.dir / "lessons.md"
    if not path.is_file():
        raise GatelyError("there are no lessons to remove")
    rules = _sections(path.read_text(encoding="utf-8")).get(area, [])
    if not 1 <= number <= len(rules):
        raise GatelyError(f"'{area}' has {len(rules)} lessons")
    target = rules[number - 1]
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    in_area, out, removed = False, [], False
    for line in lines:
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            in_area = heading.group(1) == area
        if in_area and not removed and line.strip()[1:].strip() == target and line.strip()[:1] in "-*":
            removed = True
            continue
        out.append(line)
    atomic_write(path, "".join(out))
    return target


def feedback(project, text, area=None, run_id=None):
    path = project.dir / "feedback.md"
    old = path.read_text(encoding="utf-8") if path.is_file() else "# Feedback (raw, not loaded into prompts)\n"
    entry = f"\n- {now()} [{area or 'General'}]{f' run {run_id}' if run_id else ''}: {' '.join(text.split())}\n"
    atomic_write(path, old + entry)
    return path
