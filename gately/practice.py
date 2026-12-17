"""The practice run: a small sample project (a tip calculator with one bug) in ~/gately-practice, and a short
workflow with one real approval, so a new person learns gately by doing it once.

gately only makes and resets its own practice folder (marked with .gately-practice); it never touches a folder of the
same name that someone else made.
"""
import os
import shutil
from pathlib import Path

from . import GatelyError, gitscope, system
from .store import Project, Run
from .workflows import DATA

MARKER = ".gately-practice"
REQUEST = ("Practice: fix the tip calculator so a $50 bill with a 20% tip totals $60.00, and rebuild index.html so "
           "the page shows it.")
FILES = {"tips.py": "tips.py", "build.py": "build.py", "check_tips.py": "check_tips.py", "README.md": "README.md",
         "index.html": "index.html", "gitignore": ".gitignore"}
INIT = ("-c", "init.defaultBranch=main", "init", "-q")  # git before 2.28 has no init -b
IDENTITY = ("-c", "user.name=gately", "-c", "user.email=gately@localhost.invalid", "-c", "commit.gpgsign=false")
STATES = {"active": "running", "waiting": "waiting", "delivered": "delivered", "stopped": "stopped",
          "aborted": "aborted"}


def folder():
    return Path(os.environ.get("GATELY_PRACTICE_DIR") or Path.home() / "gately-practice").expanduser()


def create():
    """Make (or reset) the practice folder with the buggy sample: a git repository when git works, a plain folder
    otherwise (gately then keeps its own record of changed files)."""
    target = folder()
    if target.exists():
        if not (target / MARKER).is_file():
            raise GatelyError(f"{target} already exists and is not gately's practice folder; move it and try again")
        # Empty it but keep the folder and the marker: Windows cannot remove a folder a shell is working in, and a
        # reset that fails halfway can then be tried again.
        for child in target.iterdir():
            if child.name == MARKER:
                continue
            if child.is_dir() and not child.is_symlink():
                system.remove_tree(child)
            else:
                child.unlink()
    target.mkdir(parents=True, exist_ok=True)
    for source, name in FILES.items():
        shutil.copyfile(DATA / "practice" / source, target / name)
    (target / MARKER).write_text("Made by gately for the practice run. gately may reset this folder.\n", encoding="utf-8")
    if gitscope.git_usable():
        gitscope.git(target, *INIT)
        gitscope.git(target, "add", "-A")
        gitscope.git(target, *IDENTITY, "commit", "-q", "-m", "Practice project")
    return target


def start(make_engine=None):
    """Make the practice folder and start the practice run in it."""
    target = create()
    if make_engine is None:
        from .engine import Engine
        make_engine = Engine
    engine = make_engine(target)
    closed = engine.close_practice_runs()  # they worked in the folder that was just reset
    run = engine.start("practice", REQUEST)
    return run, (f"Started your practice run {run.id} in {target}.\n"
                 + (f"The earlier practice run ({', '.join(closed)}) is closed.\n" if closed else "")
                 + f"Next: gately prompt {run.id} (run gately's commands from {target})")


def _latest_run(project):
    runs = []
    for rid in project.run_ids():
        run = Run(project, rid)
        try:
            run.load()
        except (GatelyError, OSError, ValueError):
            continue
        runs.append(run)
    return max(runs, key=lambda r: r.state.get("created_at") or "", default=None)


def status():
    """What the first visit shows about the practice run, in plain facts."""
    target = folder()
    if not (target / MARKER).is_file():
        return {"state": "not started"}
    try:
        project = Project(target)
    except GatelyError:
        return {"state": "not started"}
    run = _latest_run(project)
    if run is None:
        return {"state": "not started"}
    state = run.state
    steps = state["workflow"]["steps"]
    index = state.get("index", 0)
    latest = {}
    for result in state.get("checks") or []:
        latest[result["id"]] = result["status"]
    try:
        changed = gitscope.changed_since(target, state["baseline"])
    except (GatelyError, KeyError):
        changed = []
    return {"state": STATES.get(state["status"], state["status"]), "run": run.id,
            "step": steps[index]["id"] if 0 <= index < len(steps) else None,
            "plan": [t["outcome"] for t in (state.get("plan") or {}).get("tasks", [])],
            "checks": [{"id": k, "status": v} for k, v in latest.items()],
            "changed": [name for name in changed if name != MARKER],
            "page": "practice/index.html" if (target / "index.html").is_file() else None}
