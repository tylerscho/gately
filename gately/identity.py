"""Each project's own look (identity), and the list of looks already taken so a new project does not repeat one.

A project's identity is written once, in the art direction and design steps of its first ui run, approved by the
owner, and kept in gately's state for that project (shared by every worktree). No project's look is built in.
"""
import re

from .store import atomic_write, home

SECTIONS = ["Summary", "Type", "Colour", "Layout and space", "Shape and surface", "Motion and interaction",
            "References", "Never"]


def path(project):
    return project.dir / "identity.md"


def get(project):
    if path(project).is_file():
        return path(project).read_text(encoding="utf-8")
    return None


def summary(text):
    match = re.search(r"^##\s+Summary\s*\n+(.+?)(?:\n\n|\n##|\Z)", text or "", re.M | re.S)
    if match:
        return " ".join(match.group(1).split())[:300]
    return " ".join((text or "").split())[:200]


def save(project, text, run_id):
    project.ensure()
    atomic_write(path(project), f"<!-- approved by the owner in run {run_id} -->\n" + text.strip() + "\n")


def taken(project):
    """Looks other projects already use, as one line each."""
    out = []
    projects = home() / "projects"
    if projects.is_dir():
        for other in sorted(projects.glob("*/identity.md")):
            if other.parent == project.dir:
                continue
            name = other.parent.name.rsplit("-", 1)[0]
            out.append(f"{name}: {summary(other.read_text(encoding='utf-8'))}")
    return out


def validate(text):
    found = re.findall(r"^##\s+(.+?)\s*$", text or "", re.M)
    missing = [s for s in SECTIONS if s not in found]
    problems = [f"identity.md is missing '## {s}'" for s in missing]
    if "{{" in (text or ""):
        problems.append("identity.md still has a {{...}} placeholder")
    return problems


def allows_monospace(text):
    """A look may use a monospace face on purpose, but only if its Type section says so."""
    match = re.search(r"^##\s+Type\s*\n(.*?)(?=^##\s|\Z)", text or "", re.M | re.S)
    section = (match.group(1) if match else "").lower()
    return "mono" in section and "no mono" not in section and "never mono" not in section
