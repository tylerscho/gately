"""Where gately keeps its state, project identity, locking and the hash-chained event log.

Runs live under GATELY_HOME (default ~/.gately), never inside the project, so every worktree of a repository and both
assistants see the same runs, and removing a worktree loses nothing.
"""
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import GatelyError
from . import gitscope, system

LOCK_TIMEOUT = 1020.0  # longer than a window that waits for the owner (900 s, plus the app's grace)
LOCK_SAY = 1.0  # after this long, say why the command waits
RUN_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class Damaged(GatelyError):
    """A run whose files gately cannot read. Only `gately abort <id>` works on it."""


def damaged(run_id, why):
    return Damaged(f"run {run_id} is damaged: {why}. gately cannot use it. The owner can close it with "
                   f"`gately abort {run_id}`")


def read_state(path):
    """A run's state.json, or Damaged when it cannot be read or is not in gately's shape."""
    path = Path(path)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        raise damaged(path.parent.name, "its state.json cannot be read") from None
    if not (isinstance(state, dict) and isinstance(state.get("workflow"), dict)
            and isinstance(state["workflow"].get("steps"), list) and isinstance(state.get("steps"), dict)
            and type(state.get("index")) is int and isinstance(state.get("status"), str)):
        raise damaged(path.parent.name, "its state.json is not in gately's shape")
    return state


def missing(project, run_id):
    """No such run here: say which folder it works in when it is in another project."""
    where = ""
    for path in (home() / "projects").glob(f"*/runs/{run_id}/state.json"):
        try:
            where = f" It works in {read_state(path)['worktree']}: run gately from that folder."
        except (GatelyError, KeyError):
            continue
        break
    return GatelyError(f"no run {run_id} in this project ({project.root}).{where}")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def home():
    path = Path(os.environ.get("GATELY_HOME") or Path.home() / ".gately").expanduser()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:  # Windows: another gately process is reading the file right now
                if attempt == 19:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@contextmanager
def locked(directory, timeout=LOCK_TIMEOUT):
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / ".lock", "a+") as stream:
        started = time.monotonic()
        said = False
        while not system.try_lock(stream):
            waited = time.monotonic() - started
            if waited > timeout:
                raise GatelyError(f"another gately command has used this for {waited / 60:.0f} minutes and still has "
                                  "not finished. If no gately window or command is open, quit the stuck one (or "
                                  "restart the computer) and try again")
            if waited > LOCK_SAY and not said:
                said = True
                sys.stderr.write("gately: another gately command is using this right now (a window that waits for the "
                                 "owner, or a check). Waiting for it to finish...\n")
                sys.stderr.flush()
            time.sleep(0.2)
        try:
            yield
        finally:
            system.unlock(stream)


class Project:
    """The repository (or plain folder) a run belongs to."""

    def __init__(self, cwd=None):
        cwd = Path(cwd or os.getcwd()).resolve()
        top = gitscope.toplevel(cwd)
        if top:
            self.root = top
            self.is_git = True
            common = gitscope.common_dir(top)
            key = str(common)
        else:
            self.root = cwd
            self.is_git = False
            key = str(cwd)
        self.name = re.sub(r"[^A-Za-z0-9._-]+", "-", self.root.name if not self.is_git else
                           (Path(key).parent.name if Path(key).name == ".git" else Path(key).name)) or "project"
        self.id = f"{self.name}-{sha256(key)[:10]}"
        self.dir = home() / "projects" / self.id
        self.runs_dir = self.dir / "runs"

    def ensure(self):
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        meta = self.dir / "project.json"
        if not meta.exists():
            atomic_write(meta, json.dumps({"id": self.id, "name": self.name, "created_at": now()}, indent=2))

    def run_ids(self):
        if not self.runs_dir.exists():
            return []
        return sorted(p.name for p in self.runs_dir.iterdir() if (p / "state.json").is_file())

    def new_run_id(self, request):
        words = re.findall(r"[a-z0-9]+", request.lower())[:5]
        base = "-".join(words)[:40].strip("-") or "run"
        return f"{base}-{secrets.token_hex(2)}"


class Run:
    def __init__(self, project, run_id):
        if not RUN_ID.fullmatch(run_id or "") or len(run_id) > 64:
            raise GatelyError(f"invalid run id {run_id!r}")
        self.project = project
        self.id = run_id
        self.dir = project.runs_dir / run_id
        self.state_path = self.dir / "state.json"
        self.events_path = self.dir / "events.jsonl"
        self.artifacts = self.dir / "artifacts"
        self.evidence = self.dir / "evidence"
        self.state = None
        self.pending = []

    def exists(self):
        return self.state_path.is_file()

    def create(self, state):
        if self.dir.exists():
            raise GatelyError(f"run {self.id} already exists")
        self.artifacts.mkdir(parents=True)
        self.evidence.mkdir(parents=True)
        os.chmod(self.dir, 0o700)
        self.state = state
        self.state["events_head"] = None

    def load(self, repair=False):
        """Read the state. Events logged by a command that was interrupted before it saved the state are not part
        of the run: with repair (under the run lock) they are cut from the log, otherwise they are ignored."""
        if not self.exists():
            raise missing(self.project, self.id)
        self.state = read_state(self.state_path)
        self.pending = []
        disk = self._disk_events()
        head = self.state.get("events_head")
        hashes = [e.get("hash") for e in disk]
        if (hashes[-1] if hashes else None) == head:
            self._committed = disk
            return self.state
        if head in hashes:
            keep = hashes.index(head) + 1
            self._committed = disk[:keep]
            if repair:
                atomic_write(self.events_path, "".join(canonical(e) + "\n" for e in disk[:keep]))
            return self.state
        raise damaged(self.id, "its state and its event log disagree (run `gately check` to see what changed)")

    def save(self):
        if self.pending:
            with open(self.events_path, "a", encoding="utf-8") as stream:
                for entry in self.pending:
                    stream.write(canonical(entry) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        atomic_write(self.state_path, json.dumps(self.state, indent=2, sort_keys=True) + "\n")
        self._committed = self._disk_events()
        self.pending = []

    # Event log: one JSON object per line, each carrying the hash of the line before it. Events are written when
    # the state is saved, so a command that fails part way leaves no trace.
    def event(self, action, **fields):
        events = self.events()
        previous = events[-1]["hash"] if events else None
        entry = {"seq": len(events) + 1, "at": now(), "action": action, "prev": previous, **fields}
        entry["hash"] = sha256(canonical({k: v for k, v in entry.items() if k != "hash"}))
        self.pending.append(entry)
        self.state["events_head"] = entry["hash"]
        return entry

    def _disk_events(self):
        if not self.events_path.exists():
            return []
        try:
            events = [json.loads(line) for line in self.events_path.read_text(encoding="utf-8").splitlines() if line]
        except (OSError, ValueError, RecursionError):
            raise damaged(self.id, "its events.jsonl cannot be read") from None
        if not all(isinstance(e, dict) for e in events):
            raise damaged(self.id, "its events.jsonl is not in gately's shape")
        return events

    def events(self):
        committed = getattr(self, "_committed", None)
        if committed is None:
            committed = self._disk_events()
        return committed + self.pending

    def chain_head(self):
        events = self.events()
        return events[-1]["hash"] if events else None

    def verify_chain(self):
        """Return a list of problems with the event log (empty when it is intact)."""
        problems = []
        previous = None
        for index, entry in enumerate(self.events(), start=1):
            body = {k: v for k, v in entry.items() if k != "hash"}
            if entry.get("seq") != index:
                problems.append(f"event {index} has sequence number {entry.get('seq')}")
            if entry.get("prev") != previous:
                problems.append(f"event {index} does not follow event {index - 1}")
            if sha256(canonical(body)) != entry.get("hash"):
                problems.append(f"event {index} ({entry.get('action')}) was edited after it was written")
            previous = entry.get("hash")
        if previous != (self.state or {}).get("events_head"):
            problems.append("the run state does not match the last event")
        return problems
