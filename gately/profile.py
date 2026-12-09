"""What the person told gately on the first visit: what they make, how much they have built, which AI they use, what
they want to do first and how their designs should start. Kept in ~/.gately/profile.json, on this Mac only.

Only known answers are kept; anything else in a saved file or a posted answer is dropped.
"""
import json
import shutil
from pathlib import Path

from .store import atomic_write, home, now

CHOICES = {"making": ("web", "app", "tool", "unsure"), "experience": ("none", "little", "fair"),
           "ai": ("claude", "codex"), "first": ("fix", "add", "new"), "design": ("default", "plain")}
TEXT_LIMITS = {"first_words": 300, "design_like": 200}
APPS = {"claude": ("claude", "Claude.app"), "codex": ("codex", "Codex.app")}


def path():
    return home() / "profile.json"


def _clean(data):
    out = {}
    if not isinstance(data, dict):
        return out
    for key, allowed in CHOICES.items():
        if data.get(key) in allowed:
            out[key] = data[key]
    for key, limit in TEXT_LIMITS.items():
        if isinstance(data.get(key), str):
            out[key] = " ".join(data[key].split())[:limit]
    return out


def load():
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = _clean(raw)
    if isinstance(raw, dict) and isinstance(raw.get("updated_at"), str):
        out["updated_at"] = raw["updated_at"]
    return out


def save(changes):
    data = load()
    data.update(_clean(changes))
    data["updated_at"] = now()
    atomic_write(path(), json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return data


def beginner(data=None):
    """True only when the person said they have built nothing or a little; unanswered means no change."""
    data = load() if data is None else data
    return data.get("experience") in ("none", "little")


def detect_ai(find=shutil.which, apps_dir=Path("/Applications")):
    """The AI tools on this Mac, as profile values: a command on the PATH or an app in /Applications."""
    found = []
    for key, (command, app) in APPS.items():
        if find(command) or (Path(apps_dir) / app).exists():
            found.append(key)
    return found
