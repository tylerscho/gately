"""Running approved check commands and keeping the evidence.

gately runs the command itself (argument list, no shell, from the project root, with a time limit) and records the
real exit code, the time taken and a hash of the output. The assistant never reports a result.
"""
import hashlib
import json
import subprocess
import time
from pathlib import Path

from .store import atomic_write, now

MAX_LOG = 2 * 1024 * 1024


def approved_path(project):
    return project.dir / "checks.json"


def approved(project):
    path = approved_path(project)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_approved(project, data):
    atomic_write(approved_path(project), json.dumps(data, indent=2, sort_keys=True) + "\n")


def run_one(root, check_id, argv, timeout, log_path):
    started = time.monotonic()
    try:
        proc = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
        code, output, status = proc.returncode, proc.stdout or b"", "pass" if proc.returncode == 0 else "fail"
    except FileNotFoundError:
        code, output, status = 127, f"command not found: {argv[0]}\n".encode(), "fail"
    except PermissionError:
        code, output, status = 126, f"permission denied: {argv[0]}\n".encode(), "fail"
    except subprocess.TimeoutExpired as error:
        code, output, status = None, (error.output or b"") + f"\n[gately stopped it after {timeout} s]\n".encode(), "timeout"
    seconds = round(time.monotonic() - started, 2)
    kept = output[-MAX_LOG:]
    Path(log_path).write_bytes(kept)
    tail = kept.decode("utf-8", "replace").splitlines()[-25:]
    return {"id": check_id, "argv": argv, "exit": code, "status": status, "seconds": seconds,
            "output_sha256": hashlib.sha256(output).hexdigest(), "log": str(log_path), "tail": tail, "at": now()}
