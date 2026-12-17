"""Running approved check commands and keeping the evidence.

gately runs the command itself (argument list, no shell, from the project root, with a time limit) and records the
real exit code, the time taken and a hash of the output. The assistant never reports a result.

A check runs in a process group of its own, so gately can end everything it started. Its output is read as it comes
and only a bounded head and tail are kept, so a check that prints without end cannot fill the computer's memory.
"""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import system
from .store import atomic_write, now

HEAD = 128 * 1024  # bytes of output kept from the start
TAIL = 768 * 1024  # and from the end; the rest is counted and hashed, not kept
TAIL_LINES, LINE = 25, 400  # what state.json keeps: the last lines, each cut
RUNNING = "checks-running.json"


def approved_path(project):
    return project.dir / "checks.json"


def approved(project):
    path = approved_path(project)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_approved(project, data):
    atomic_write(approved_path(project), json.dumps(data, indent=2, sort_keys=True) + "\n")


class _Refused(Exception):
    pass


def _command(argv, caches):
    """What actually runs for an approved argv, or a reason it cannot run as approved."""
    argv = list(argv)
    if len(argv) >= 2 and argv[1] == "python" and Path(argv[0]).name.lower() in ("gately", "gately.cmd"):
        # gately's own Python, so a check needs no Python of the computer's own. -E -s: neither PYTHONPATH nor the
        # user's site folder can change it; compiled files come only from this check's own empty cache folder.
        return [sys.executable, "-E", "-s", "-X", f"pycache_prefix={caches}", *argv[2:]]
    if not system.WINDOWS or not argv:
        return argv
    if argv[0] != argv[0].rstrip(". "):
        return (f"refused: {argv[0]!r} ends in a dot or a space, which Windows drops, so gately cannot tell which "
                "program would run")
    found = system.find_program(argv[0])
    if found is None:  # never by bare name: Windows would look in the project folder first
        raise FileNotFoundError(argv[0])
    if found.lower().endswith((".cmd", ".bat")) and any(system.CMD_SPECIAL & set(arg) for arg in argv[1:]):
        return (f"refused: {argv[0]} is a .cmd program, and cmd.exe would read & | < > ^ % ! or quotes in its "
                "arguments again, so what ran would not be the command that was approved")
    return [found, *argv[1:]]


class Output:
    """A check's output in bounded memory: the first HEAD and last TAIL bytes, the size and a hash of all of it."""

    def __init__(self, data=b""):
        self.head, self.tail, self.size, self.digest = bytearray(), bytearray(), 0, hashlib.sha256()
        self.lock = threading.Lock()
        self.add(data)

    def add(self, chunk):
        with self.lock:
            self.digest.update(chunk)
            self.size += len(chunk)
            room = HEAD - len(self.head)
            if room > 0:
                self.head += chunk[:room]
                chunk = chunk[room:]
            self.tail += chunk
            del self.tail[:-TAIL]

    @property
    def cut(self):
        return self.size - len(self.head) - len(self.tail)

    def kept(self):
        with self.lock:
            if not self.cut:
                return bytes(self.head + self.tail)
            return (bytes(self.head) + f"\n[gately kept only the start and the end of this output: "
                    f"{self.cut:,} bytes in the middle are not kept]\n".encode() + bytes(self.tail))


def _run(command, cwd, env, timeout, started=None):
    """Run one check in its own process group, reading its output as it comes. Returns (exit code, or None when it
    ran out of time, Output). When the check ends, or runs out of time, anything it left running in its group ends."""
    out = Output()
    proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, **system.new_group())

    def read():
        for chunk in iter(lambda: proc.stdout.read1(65536), b""):
            out.add(chunk)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    code = None
    try:
        if started:
            started(proc.pid)
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    finally:
        if not system.WINDOWS or proc.poll() is None:  # Windows can end a tree only while its first process runs
            system.end_group(proc.pid)
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    reader.join(5)  # a process that left the group can keep the pipe open; what came so far is kept
    if not reader.is_alive():
        proc.stdout.close()
    return code, out


def run_one(root, check_id, argv, timeout, log_path, run_dir=None):
    """Run an approved check. run_dir: the run's folder, where a note of the running check lets `gately abort` end it
    and lets the next command clean up after a gately that was killed."""
    started = time.monotonic()
    # Caches that a check reads from the project folder could make it pass, and the scope check skips them
    # (__pycache__, .pytest_cache with --lf, .mypy_cache, .ruff_cache). Each run gets empty ones of its own.
    caches = tempfile.mkdtemp(prefix="gately-check-")
    pytest_cache = shlex.quote(Path(caches, "pytest").as_posix())
    env = dict(os.environ, PYTHONPYCACHEPREFIX=caches, MYPY_CACHE_DIR=os.path.join(caches, "mypy"),
               RUFF_NO_CACHE="true",  # ruff's own config can override RUFF_CACHE_DIR
               PYTEST_ADDOPTS=f"{os.environ.get('PYTEST_ADDOPTS', '')} -o cache_dir={pytest_cache}".lstrip())
    try:
        command = _command(argv, caches)
        if isinstance(command, str):
            raise _Refused(command)
        note = (lambda pid: _note(run_dir, group=pid, caches=caches, until=time.time() + timeout + 60)) if run_dir else None
        code, output = _run(command, cwd=root, env=env, timeout=timeout, started=note)
        if code is None:
            output.add(f"\n[gately stopped it after {timeout} s]\n".encode())
            status = "timeout"
        else:
            status = "pass" if code == 0 else "fail"
    except _Refused as refused:
        code, output, status = 126, Output(f"{refused}\n".encode()), "fail"
    except FileNotFoundError:
        code, output, status = 127, Output(f"command not found: {argv[0]}\n".encode()), "fail"
    except PermissionError:
        code, output, status = 126, Output(f"permission denied: {argv[0]}\n".encode()), "fail"
    finally:
        shutil.rmtree(caches, ignore_errors=True)
    seconds = round(time.monotonic() - started, 2)
    kept = output.kept()
    Path(log_path).write_bytes(kept)
    tail = [line if len(line) <= LINE else line[:LINE] + " ..."
            for line in kept[-TAIL_LINES * LINE:].decode("utf-8", "replace").splitlines()[-TAIL_LINES:]]
    result = {"id": check_id, "argv": argv, "exit": code, "status": status, "seconds": seconds,
              "output_sha256": output.digest.hexdigest(), "log": str(log_path), "tail": tail, "at": now()}
    if output.cut:
        result.update(output_bytes=output.size, output_cut=output.cut)
    return result


# A note of the checks a gately command runs for a run: which gately, and the process group and cache folder of the
# check running now. abort ends that group; a later command ends it when the gately that started it was killed.
def _note(run_dir, **fields):
    path = Path(run_dir) / RUNNING
    data = _read(path)
    data.update(fields)
    atomic_write(path, json.dumps(data))


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def begin(run_dir, seconds):
    """Note that this gately runs the run's checks, for up to seconds. False when another gately runs them now."""
    data = _read(Path(run_dir) / RUNNING)
    if data and system.alive(data.get("gately")) and time.time() < data.get("until", 0):
        return False
    stop(run_dir)  # left by a gately that was killed
    atomic_write(Path(run_dir) / RUNNING, json.dumps({"gately": os.getpid(), "until": time.time() + seconds}))
    return True


def running(run_dir):
    """True while this gately's note is still there: abort removes it to stop the checks that are left."""
    return _read(Path(run_dir) / RUNNING).get("gately") == os.getpid()


def finish(run_dir):
    if running(run_dir):
        (Path(run_dir) / RUNNING).unlink(missing_ok=True)


def stop(run_dir, any_gately=False):
    """End the check left running by a gately that is gone (or, with any_gately, by any gately) and remove its cache
    folder. True when there was one."""
    path = Path(run_dir) / RUNNING
    data = _read(path)
    if not data or (not any_gately and system.alive(data.get("gately")) and time.time() < data.get("until", 0)):
        return False
    group, caches = data.get("group"), data.get("caches")
    # shortcut: a process id is trusted only until the check's own time is up; after that the system may reuse it.
    if isinstance(group, int) and not isinstance(group, bool) and time.time() < data.get("until", 0):
        system.end_group(group)
    if isinstance(caches, str) and Path(caches).name.startswith("gately-check-") and \
            Path(caches).parent.resolve() == Path(tempfile.gettempdir()).resolve():
        shutil.rmtree(caches, ignore_errors=True)
    path.unlink(missing_ok=True)
    return True
