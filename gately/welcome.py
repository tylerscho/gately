"""The first visit: the data behind the welcome page, and what it can ask gately to do (save answers, make a new
project folder, keep feedback). The page itself is gately/data/welcome.html, served by live.py on this Mac only.
"""
import json
import os
import re
from pathlib import Path

from . import VERSION, GatelyError, gitscope, practice, profile, taste
from .store import atomic_write, home, now
from .workflows import DATA

SCREENS = ("hello", "making", "experience", "ai", "first", "design", "value", "answers", "practice", "done",
           "project", "feedback")
QUESTIONS = ("making", "experience", "ai", "first")
IDENTITY = ("-c", "user.name=gately", "-c", "user.email=gately@localhost.invalid", "-c", "commit.gpgsign=false")
FEEDBACK_AGAIN = ("yes", "maybe", "no")


def projects_dir():
    return Path(os.environ.get("GATELY_PROJECTS_DIR") or Path.home() / "Projects").expanduser()


def slug(name):
    text = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:40].strip("-")
    if not text:
        raise GatelyError("give the project a name with letters or numbers")
    return text


def make_project(name):
    """A new, empty project the person asked for: a folder under ~/Projects, with git and a first commit when git
    works."""
    folder = projects_dir() / slug(name)
    if folder.exists() and any(folder.iterdir()):
        raise GatelyError("a folder with that name already has files in it")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text(f"# {' '.join(str(name).split())}\n", encoding="utf-8")
    if gitscope.git_usable():
        gitscope.git(folder, *practice.INIT)
        gitscope.git(folder, "add", "README.md")
        gitscope.git(folder, *IDENTITY, "commit", "-q", "-m", f"Start {folder.name}")
    return folder


def save_feedback(body):
    body = body if isinstance(body, dict) else {}
    entry = {"confusing": " ".join(str(body.get("confusing") or "").split())[:1500],
             "again": body.get("again") if body.get("again") in FEEDBACK_AGAIN else "", "at": now()}
    store = home() / "feedback.json"
    try:
        kept = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = []
    atomic_write(store, json.dumps((kept if isinstance(kept, list) else []) + [entry], indent=2) + "\n")
    return entry


def release_config():
    out = {"feedback_name": "", "feedback_email": "", "repository": ""}
    try:
        data = json.loads((DATA / "release.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for key in out:
        if isinstance(data.get(key), str):
            out[key] = data[key][:200]
    return out


def practice_status():
    from . import practice
    return practice.status()


def resume_screen(state):
    answers = state.get("profile") or {}
    for key in QUESTIONS:
        if key not in answers:
            return "hello" if not any(k in answers for k in QUESTIONS) else key
    practice = (state.get("practice") or {}).get("state", "not started")
    if practice == "delivered":
        return "done"
    if practice in ("running", "waiting", "stopped"):
        return "practice"
    return "value"


FIRST_VISIT = "first visit"


def save_answers(body):
    """Save first-visit answers; a design answer starts the person's taste from that preset (unless they have edited
    their taste by hand), and the site they like becomes one inspiration once they press Continue."""
    body = body if isinstance(body, dict) else {}
    saved = profile.save(body)
    if body.get("design") in profile.CHOICES["design"] and not taste.settings()["edited"]:
        if taste.settings()["preset"] != body["design"] or not taste.settings_path().is_file():
            taste.apply_preset(body["design"])
    like = saved.get("design_like", "")
    if body.get("final") is True and "design_like" in body:
        before = taste.load()
        data = taste.load()
        data["Inspirations"] = [e for e in data["Inspirations"] if not e["text"].endswith(f"{FIRST_VISIT})")]
        taste.save(data)
        if like:
            try:
                taste.add("inspiration", like if len(like) >= 4 else f"{like} (a site I like)", source=FIRST_VISIT)
            except GatelyError:
                taste.save(before)  # never lose the earlier one, never block the first visit
    return state()


KINDS = ("like", "dislike", "inspiration")


def taste_state():
    from .designlint import RULE_HELP
    return {"settings": taste.settings(), "taste": taste.load(), "rules_help": RULE_HELP,
            "presets": {name: {"name": p["name"], "about": p["about"]} for name, p in taste.presets().items()}}


def taste_action(body):
    """One change from the Your taste page. Raises GatelyError for anything it does not know."""
    body = body if isinstance(body, dict) else {}
    if isinstance(body.get("preset"), str):
        taste.apply_preset(body["preset"])
    elif isinstance(body.get("rule"), str):
        taste.set_level(body["rule"], body.get("level"))
    elif isinstance(body.get("verdict_add"), str):
        taste.add_verdict(body["verdict_add"])
    elif isinstance(body.get("verdict_remove"), int):
        taste.remove_verdict(body["verdict_remove"])
    elif body.get("add") in KINDS and isinstance(body.get("text"), str) and body["text"].strip():
        taste.add(body["add"], body["text"], source="your taste page")
    elif body.get("remove") in KINDS and isinstance(body.get("index"), int):
        taste.remove(body["remove"], body["index"] + 1)
    elif isinstance(body.get("confirm"), list) and all(isinstance(n, int) for n in body["confirm"]):
        taste.confirm([n + 1 for n in body["confirm"]])
    elif isinstance(body.get("drop"), list) and all(isinstance(n, int) for n in body["drop"]):
        taste.confirm([n + 1 for n in body["drop"]], drop=True)
    else:
        raise GatelyError("that change is not something the taste page can make")
    return taste_state()


def taste_page():
    from .review import _fonts
    return (DATA / "taste.html").read_text(encoding="utf-8").replace("/*FONTS*/", _fonts())


def page():
    from .review import _fonts
    return (DATA / "welcome.html").read_text(encoding="utf-8").replace("/*FONTS*/", _fonts())


def state():
    data = {"profile": profile.load(), "detected": profile.detect_ai(), "practice": practice_status(),
            "release": release_config(), "version": VERSION, "projects_dir": str(projects_dir()), "guides": True}
    data["resume"] = resume_screen(data)
    settings = taste.settings()
    data["taste_note"] = ("You changed your taste by hand, so it was kept. Open Your taste to start again from a preset."
                          if settings["edited"] and data["profile"].get("design") not in (None, settings["preset"]) else "")
    return data
