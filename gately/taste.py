"""The owner's design taste, learned as runs go: Likes, Dislikes and Inspirations in ~/.gately/taste.md.

Confirmed entries come from the owner: `gately taste add`, or their own review notes marked like or dislike.
Entries an assistant infers are kept under "Proposed" until they confirm them (`gately taste confirm`), so nothing is
learned behind their back. Every design prompt gets the confirmed entries as rules and the proposed ones as hints.
"""
import json
import re
from datetime import date

from . import GatelyError
from .store import atomic_write, home
from .workflows import DATA

KINDS = {"like": "Likes", "dislike": "Dislikes", "inspiration": "Inspirations"}
SECTIONS = ["Likes", "Dislikes", "Inspirations", "Proposed"]
ENTRY = re.compile(r"^-\s+(?:\[(like|dislike|inspiration)\]\s+)?(.+?)\s*$")
STOP = set("a an the and or of to in on for with is are be no not too very more less it this that its use uses "
           "using than at as by from".split())


def path():
    return home() / "taste.md"


def load():
    text = path().read_text(encoding="utf-8") if path().is_file() else ""
    found = {name: [] for name in SECTIONS}
    current = None
    for line in text.splitlines():
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            current = heading.group(1) if heading.group(1) in found else None
            continue
        match = ENTRY.match(line.strip())
        if current and match:
            found[current].append({"kind": match.group(1), "text": match.group(2)})
    return found


def save(data):
    out = ["# Design taste", "",
           "Kept by gately. Confirmed entries are rules for every design step; proposed ones wait for the owner.", ""]
    for name in SECTIONS:
        out.append(f"## {name}")
        for entry in data[name]:
            tag = f"[{entry['kind']}] " if name == "Proposed" and entry.get("kind") else ""
            out.append(f"- {tag}{entry['text']}")
        out.append("")
    atomic_write(path(), "\n".join(out))


def _clean(text):
    text = " ".join((text or "").split())
    if len(text) < 4:
        raise GatelyError("say what you like or dislike in a few words")
    return text[:400]


def _stamp(source=None, ref=None):
    bits = [date.today().isoformat()]
    if ref:
        bits.append(f"ref {ref}")
    if source:
        bits.append(source)
    return f" ({', '.join(bits)})"


def add(kind, text, ref=None, source=None, proposed=False):
    if kind not in KINDS:
        raise GatelyError("kind must be like, dislike or inspiration")
    data = load()
    entry_text = _clean(text) + _stamp(source, ref)
    if any(_core(e["text"]) == _core(entry_text) for e in data[KINDS[kind]]):
        return None
    if proposed:
        if any(_core(e["text"]) == _core(entry_text) for e in data["Proposed"]):
            return None
        data["Proposed"].append({"kind": kind, "text": entry_text})
    else:
        data[KINDS[kind]].append({"kind": kind, "text": entry_text})
    save(data)
    return entry_text


def _core(text):
    return re.sub(r"\s*\(\d{4}-\d{2}-\d{2}[^)]*\)\s*$", "", text).strip().lower()


def proposed():
    return load()["Proposed"]


def confirm(numbers, drop=False):
    data = load()
    chosen = sorted(set(numbers), reverse=True)
    if not chosen or any(not 1 <= n <= len(data["Proposed"]) for n in chosen):
        raise GatelyError(f"there are {len(data['Proposed'])} proposed entries; give their numbers")
    moved = []
    for n in chosen:
        entry = data["Proposed"].pop(n - 1)
        moved.append(entry)
        if not drop:
            data[KINDS[entry.get("kind") or "like"]].append(entry)
    save(data)
    return moved


def remove(kind, number):
    data = load()
    section = data[KINDS[kind]]
    if not 1 <= number <= len(section):
        raise GatelyError(f"{KINDS[kind]} has {len(section)} entries")
    entry = section.pop(number - 1)
    save(data)
    return entry


def prompt_text(limit=5000):
    data = load()
    out = []
    if data["Likes"]:
        out += ["The owner likes (as principles):"] + [f"- {e['text']}" for e in data["Likes"]]
    if data["Dislikes"]:
        out += ["The owner dislikes (never do these):"] + [f"- {e['text']}" for e in data["Dislikes"]]
    if data["Inspirations"]:
        out += ["Inspirations the owner often draws on (look at them for references):"] + \
               [f"- {e['text']}" for e in data["Inspirations"]]
    if data["Proposed"]:
        out += ["Possibly also (inferred, not yet confirmed by the owner):"] + \
               [f"- {e.get('kind')}: {e['text']}" for e in data["Proposed"]]
    return "\n".join(out)[:limit]


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", _core(text).lower()) if w not in STOP and len(w) > 2}


def compare(choices):
    """Sort an assistant's design choices into: clashes with a dislike, matches a like, or new to the owner."""
    data = load()
    likes = [(e["text"], _words(e["text"])) for e in data["Likes"]]
    dislikes = [(e["text"], _words(e["text"])) for e in data["Dislikes"]]
    out = {"clash": [], "liked": [], "new": []}
    for choice in choices:
        words = _words(choice)
        hit = next((t for t, w in dislikes if len(words & w) >= 2 or (w and w <= words)), None)
        if hit:
            out["clash"].append((choice, hit))
            continue
        good = next((t for t, w in likes if len(words & w) >= 2 or (w and w <= words)), None)
        if good:
            out["liked"].append((choice, good))
        else:
            out["new"].append((choice, None))
    return out


# ------------------------------------------------------------------ presets, rule levels and verdicts
def settings_path():
    return home() / "taste-settings.json"


def presets():
    """The starting points shipped with gately, by file name: default (the taste gately starts from) and plain."""
    out = {}
    for path in sorted((DATA / "presets").glob("*.json")):
        out[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return out


def _verdict(text):
    return " ".join(str(text).split())[:300]


def settings():
    """The person's preset, a level for every design check rule, and verdicts: always complete and valid. A missing
    or broken file means gately's default, part by part."""
    from .designlint import LEVELS, RULES
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    all_presets = presets()
    chosen = raw.get("preset")
    name = chosen if isinstance(chosen, str) and chosen in all_presets else "default"
    base = all_presets[name]
    stored = raw.get("rules") if isinstance(raw.get("rules"), dict) else {}
    rules = {rule: stored[rule] if stored.get(rule) in LEVELS else base["rules"].get(rule, "warn") for rule in RULES}
    verdicts = raw.get("verdicts") if isinstance(raw.get("verdicts"), list) else base["verdicts"]
    verdicts = [_verdict(v) for v in verdicts if isinstance(v, str) and v.strip()]
    return {"preset": name, "rules": rules, "verdicts": verdicts, "edited": bool(raw.get("edited"))}


def _write(data):
    atomic_write(settings_path(), json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return settings()


def levels():
    return settings()["rules"]


def verdicts():
    return settings()["verdicts"]


def apply_preset(name):
    """Start the person's taste from a preset: its rules and verdicts replace theirs; its likes and inspirations are
    added to taste.md (the person's own entries stay)."""
    chosen = presets().get(name)
    if chosen is None:
        raise GatelyError(f"no preset named {name!r}; known: {', '.join(presets())}")
    for text in chosen.get("likes", []):
        add("like", text, source=f"preset {name}")
    for text in chosen.get("inspirations", []):
        add("inspiration", text, source=f"preset {name}")
    return _write({"preset": name, "rules": dict(chosen["rules"]), "verdicts": list(chosen["verdicts"]), "edited": False})


def set_level(rule, level):
    from .designlint import LEVELS, RULES
    if rule not in RULES:
        raise GatelyError(f"no design check rule named {rule!r}")
    if level not in LEVELS:
        raise GatelyError("a level is fail, warn or off")
    data = settings()
    data["rules"][rule] = level
    data["edited"] = True
    return _write(data)


def add_verdict(text):
    text = _verdict(text)
    if not text:
        raise GatelyError("write what reads as AI-made to you")
    data = settings()
    if text.lower() not in (v.lower() for v in data["verdicts"]):
        data["verdicts"].append(text)
        data["edited"] = True
    return _write(data)


def remove_verdict(index):
    data = settings()
    if not isinstance(index, int) or not 0 <= index < len(data["verdicts"]):
        raise GatelyError("no such verdict")
    data["verdicts"].pop(index)
    data["edited"] = True
    return _write(data)
