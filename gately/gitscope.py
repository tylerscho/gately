"""What changed in the project since a run started, using git (or, without git, gately's own snapshot of the files),
plus content fingerprints.

git runs with hooks and fsmonitor off, no terminal prompts, no network protocols and a time limit. The user's own git
config still applies (for example a global ignore file), because it is theirs.
"""
import fnmatch
import functools
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath

from . import GatelyError, system

GIT_TIMEOUT = 60
MAX_HASH_BYTES = 64 * 1024 * 1024
# At any depth: installed packages, or caches that the checks gately runs never read (checks.py).
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
             ".tox", ".nox"}
TOP_SKIP_DIRS = {".next", ".svelte-kit", ".cache", "dist", "build"}  # only at the top: src/build/ can be source
SKIP_FILES = {".DS_Store", "Thumbs.db"}
MAX_SNAPSHOT_FILES = 20000


def _git_binary():
    if system.WINDOWS:  # never a git.bat in the project folder
        return system.find_program("git")
    return shutil.which("git") or shutil.which("git", path=os.defpath)


@functools.lru_cache(maxsize=None)
def git_usable():
    """True when git can run. On a Mac without Apple's developer tools, /usr/bin/git is a stand-in that opens Apple's
    install window, so it is never run unless xcode-select finds the tools; then `git --version` must work too (with
    Xcode's licence not yet accepted, git only prints an error)."""
    binary = _git_binary()
    if not binary:
        return False
    if sys.platform == "darwin" and (binary == "/usr/bin/git" or os.path.realpath(binary) == "/usr/bin/git"):
        try:
            result = subprocess.run(["/usr/bin/xcode-select", "-p"], stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, timeout=10)
            folder = (result.stdout or "").strip()
            if not (result.returncode == 0 and folder and os.path.isdir(folder)):
                return False
            return subprocess.run(["/usr/bin/git", "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    return True


def git(root, *args, check=True):
    if not git_usable():
        raise GatelyError("git is not installed")
    binary = _git_binary()
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_ALLOW_PROTOCOL": "",
                "GIT_NO_LAZY_FETCH": "1", "LC_ALL": "C"})
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    try:
        result = subprocess.run(
            [binary, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
            cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT, **system.no_window())
    except subprocess.TimeoutExpired:
        raise GatelyError(f"git {args[0]} took over {GIT_TIMEOUT} s (an iCloud-synced folder can do this)") from None
    if check and result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GatelyError(f"git {args[0]} failed: {message[-1] if message else result.returncode}")
    return result


def toplevel(cwd):
    if not git_usable():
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
    try:
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:  # locked (Windows) or no read permission: still listed, so adding or removing it is seen
        return "unreadable"
    mode = "x" if info.st_mode & stat.S_IXUSR else "f"
    return f"{mode}:{digest.hexdigest()}"


def _ignore_rules(root):
    """The project's top-level .gitignore, simply read: no "!" lines, no nested .gitignore files."""
    try:
        lines = (Path(root) / ".gitignore").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rules = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith(("#", "!")):
            continue
        pattern = line.rstrip("/")
        if pattern:
            rules.append((pattern.lstrip("/"), "/" in pattern, line.endswith("/")))
    return rules


def _ignored(path, name, is_dir, rules):
    return any(fnmatch.fnmatchcase(path if anchored else name, pattern)
               for pattern, anchored, folder_only in rules if is_dir or not folder_only)


def snapshot(root, known=None):
    """Every file of a project without git: {path: [size, mtime_ns, hash]}, with "/" in paths as git writes them.
    A file whose size and time match `known` keeps its known hash instead of being read again."""
    root, known = Path(root), known or {}
    home = Path.home().resolve()
    if root.resolve() in (home, *home.parents):  # walking it would read Desktop and Documents, which a Mac asks about
        raise GatelyError("this is your home folder (or a folder that holds it) and it has no git, so gately will not "
                          "read all of it; open the project's own folder instead")
    rules = _ignore_rules(root)
    stats = {}  # counted before any file is read, so a huge folder is refused at once (and online-only files stay put)
    for folder, dirs, names in os.walk(root):  # symlinked folders are not followed
        here = Path(folder).relative_to(root)
        skip = SKIP_DIRS | (TOP_SKIP_DIRS if here == Path(".") else set())
        dirs[:] = sorted(d for d in dirs if d not in skip and not _ignored((here / d).as_posix(), d, True, rules))
        linked = [d for d in dirs if os.path.islink(os.path.join(folder, d))]  # listed as entries, never followed
        dirs[:] = [d for d in dirs if d not in linked]
        for name in sorted(names + linked):
            path = (here / name).as_posix()
            # The top .gitignore is always tracked: a new one could otherwise hide itself and the files it names.
            if name in SKIP_FILES or (path != ".gitignore" and _ignored(path, name, False, rules)):
                continue
            if len(stats) >= MAX_SNAPSHOT_FILES:
                raise GatelyError(f"this folder has more than {MAX_SNAPSHOT_FILES} files and no git, so gately cannot "
                                  "keep track of it; open the project's own, smaller folder instead")
            try:
                stats[path] = (root / path).lstat()
            except OSError:
                continue
    files = {}
    for path, info in stats.items():
        # A known hash is reused only when nothing about the file moved. ctime and inode catch an edit whose old
        # time was put back; Windows has no such ctime, so small files there are always read again.
        key = [info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino]
        seen = known.get(path)
        same = (seen and len(seen) == 5 and [seen[0], seen[1], *seen[3:]] == key
                and not (system.WINDOWS and info.st_size <= 1 << 20))
        files[path] = [key[0], key[1], seen[2] if same else file_hash(root, path), *key[2:]]
    return files


def tracks(base):
    """True when a run's starting point can tell which files changed (git, or gately's own snapshot)."""
    return bool(base.get("git") or "files" in base)


def baseline(root, is_git, track=True):
    """Where a run starts. Without git, the files are read only when the run will change some (`track`)."""
    if not is_git:
        return {"git": False, "files": snapshot(root)} if track else {"git": False}
    dirty = {name: file_hash(root, name) for name in status_paths(root)}
    return {"git": True, "head": head(root), "dirty": dirty}


def changed_since(root, base):
    """Paths whose content differs from the run's starting point. Commits made during the run count as changes;
    files that were already dirty at the start count only if they changed again."""
    if "files" in base:
        before = base["files"]
        after = snapshot(root, before)
        return sorted(p for p in set(before) | set(after)
                      if (before.get(p) or [None] * 3)[2] != (after.get(p) or [None] * 3)[2])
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


def _glob_tokens(pattern):
    if pattern.endswith("/"):
        pattern += "**"
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            if out[-1:] != ["**/"]:  # "**/**/" means the same as "**/"
                out.append("**/")
            i += 3
        elif pattern.startswith("**", i):
            out.append("**")
            i += 2
        elif pattern[i] in "*?":
            out.append(pattern[i])
            i += 1
        else:
            out.append(pattern[i])
            i += 1
    return out


def glob_regex(pattern):
    if pattern in _GLOB_CACHE:
        return _GLOB_CACHE[pattern]
    parts = {"**/": r"(?:.*/)?", "**": r".*", "*": r"[^/]*", "?": r"[^/]"}
    tokens = _glob_tokens(pattern)
    out = "".join(parts.get(t) or re.escape(t) for t in tokens)
    # DOTALL: a file name may hold a newline. A pattern with several wildcards is matched by _glob_match instead, as
    # the regex engine can take exponential time on it.
    compiled = re.compile(out + r"\Z", re.S) if sum(t in parts for t in tokens) <= 2 else tokens
    _GLOB_CACHE[pattern] = compiled
    return compiled


def _glob_match(tokens, path):
    """Whether the glob's tokens match the whole path, in time proportional to their lengths multiplied."""
    n = len(path)
    after = [False] * n + [True]  # after[j]: the tokens after this one match path[j:]
    for token in reversed(tokens):
        here = [False] * (n + 1)
        if token in ("*", "**"):
            here[n] = after[n]
            for j in range(n - 1, -1, -1):
                here[j] = after[j] or (here[j + 1] and (token == "**" or path[j] != "/"))
        elif token == "**/":  # nothing, or anything that ends with a slash
            inner = False  # inner: path[j:] starts with something that ends in "/" and then the rest matches
            here[n] = after[n]
            for j in range(n - 1, -1, -1):
                inner = (path[j] == "/" and after[j + 1]) or inner
                here[j] = after[j] or inner
        else:
            for j in range(n):
                here[j] = after[j + 1] and (path[j] != "/" if token == "?" else path[j] == token)
        after = here
    return after[0]


def valid_glob(pattern):
    if not isinstance(pattern, str) or not pattern or pattern.startswith("/") or "\\" in pattern:
        return False
    parts = PurePosixPath(pattern.rstrip("/")).parts
    return bool(parts) and not any(part in ("..", ".git") for part in parts)


def matches(path, patterns):
    for pattern in patterns:
        rule = glob_regex(pattern)
        if (_glob_match(rule, path) if isinstance(rule, list) else rule.match(path)):
            return True
    return False
