"""What changed in the project since a run started, using git, plus content fingerprints.

git runs with hooks and fsmonitor off, no terminal prompts, no network protocols and a time limit. The user's own git
config still applies (for example a global ignore file), because it is theirs.
"""
import hashlib
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path, PurePosixPath

from . import GatelyError

GIT_TIMEOUT = 60
MAX_HASH_BYTES = 64 * 1024 * 1024


def _git_binary():
    return shutil.which("git") or shutil.which("git", path=os.defpath)


def git(root, *args, check=True):
    binary = _git_binary()
    if not binary:
        raise GatelyError("git is not installed")
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_ALLOW_PROTOCOL": "",
                "GIT_NO_LAZY_FETCH": "1", "LC_ALL": "C"})
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    try:
        result = subprocess.run(
            [binary, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
            cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise GatelyError(f"git {args[0]} took over {GIT_TIMEOUT} s (an iCloud-synced folder can do this)") from None
    if check and result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GatelyError(f"git {args[0]} failed: {message[-1] if message else result.returncode}")
    return result


def toplevel(cwd):
    if not _git_binary():
        return None
    result = git(cwd, "rev-parse", "--show-toplevel", check=False)
    if result.returncode:
        return None
    return Path(result.stdout.decode().strip()).resolve()


def common_dir(root):
    out = git(root, "rev-parse", "--git-common-dir").stdout.decode().strip()
    path = Path(out)
    return (path if path.is_absolute() else root / path).resolve()


def head(root):
    result = git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    return result.stdout.decode().strip() or None


def _split(raw):
    return [os.fsdecode(part) for part in raw.split(b"\0") if part]


def status_paths(root):
    """Paths git reports as changed or untracked (not ignored), both sides of a rename."""
    raw = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames").stdout
    paths = []
    for item in raw.split(b"\0"):
        if len(item) > 3:
            paths.append(os.fsdecode(item[3:]))
    return paths


def file_hash(root, name):
    path = Path(root) / name
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing"
    if stat.S_ISLNK(info.st_mode):
        return "link:" + hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if not stat.S_ISREG(info.st_mode):
        return "special"
    if info.st_size > MAX_HASH_BYTES:
        return f"large:{info.st_size}:{info.st_mtime_ns}"
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    mode = "x" if info.st_mode & stat.S_IXUSR else "f"
    return f"{mode}:{digest.hexdigest()}"


def baseline(root, is_git):
    if not is_git:
        return {"git": False}
    dirty = {name: file_hash(root, name) for name in status_paths(root)}
    return {"git": True, "head": head(root), "dirty": dirty}


def changed_since(root, base):
    """Paths whose content differs from the run's starting point. Commits made during the run count as changes;
    files that were already dirty at the start count only if they changed again."""
    if not base.get("git"):
        raise GatelyError("this project is not a git repository, so gately cannot see which files changed")
    names = set(status_paths(root))
    if base.get("head"):
        raw = git(root, "diff", "--name-only", "-z", "--no-renames", base["head"]).stdout
        names.update(_split(raw))
    names.update(base.get("dirty", {}))
    changed = set()
    for name in names:
        current = file_hash(root, name)
        if name in base.get("dirty", {}):
            if current != base["dirty"][name]:
                changed.add(name)
        elif current != "dir":
            changed.add(name)
    # A file dirty at the start and now restored to the committed version leaves git's lists but did change.
    return sorted(changed)


def fingerprint(root, paths):
    rows = [[name, file_hash(root, name)] for name in sorted(set(paths))]
    return hashlib.sha256(repr(rows).encode()).hexdigest(), dict(rows)


# Globs: "src/**" matches anything under src, "*" stays within one folder, "dir/" means everything under dir.
_GLOB_CACHE = {}


def glob_regex(pattern):
    if pattern in _GLOB_CACHE:
        return _GLOB_CACHE[pattern]
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += r"(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += r".*"
            i += 2
        elif pattern[i] == "*":
            out += r"[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += r"[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    compiled = re.compile(out + r"\Z")
    _GLOB_CACHE[pattern] = compiled
    return compiled


def valid_glob(pattern):
    if not isinstance(pattern, str) or not pattern or pattern.startswith("/") or "\\" in pattern:
        return False
    parts = PurePosixPath(pattern.rstrip("/")).parts
    return bool(parts) and not any(part in ("..", ".git") for part in parts)


def matches(path, patterns):
    return any(glob_regex(p).match(path) for p in patterns)
