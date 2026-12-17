"""The few things that differ by system: file locks, whether a process is alive, starting and stopping a background
process, removing a folder, and opening a page. Locks and process checks are chosen once, at import, so tests that pretend to be another system do not
switch them."""
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

WINDOWS = os.name == "nt"
CMD_SPECIAL = set('&|<>^%!"\r\n')  # cmd.exe reads these again in the arguments of a .cmd or .bat program

if os.name == "nt":
    import ctypes
    import msvcrt

    def try_lock(stream):
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def unlock(stream):
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def _running(pid):
        # os.kill(pid, 0) would end the process on Windows, so ask the system instead.
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)

    def detached():
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}

    def new_group():
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}

    def end_group(pid):
        """End a process and every process it started (taskkill /T), at once."""
        taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
        subprocess.run([taskkill, "/F", "/T", "/PID", str(pid)], capture_output=True, **no_window())

    def no_window():
        # A process with no console (the approval or welcome server) would open a black window for each helper.
        return {"creationflags": subprocess.CREATE_NO_WINDOW}

    def _stop(pid, timeout):
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0001 | 0x00100000, False, pid)  # PROCESS_TERMINATE | SYNCHRONIZE
        if not handle:
            return
        try:
            kernel.TerminateProcess(handle, 1)
            # Wait on the process itself: its files are closed only once it is signalled, not when its exit code is set.
            kernel.WaitForSingleObject(handle, int(timeout * 1000))
        finally:
            kernel.CloseHandle(handle)
else:
    import errno
    import fcntl

    def try_lock(stream):
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EAGAIN, errno.EACCES):
                return False
            raise
        return True

    def unlock(stream):
        fcntl.flock(stream, fcntl.LOCK_UN)

    def _running(pid):
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def detached():
        return {"start_new_session": True}

    def no_window():
        return {}

    def new_group():
        return {"start_new_session": True}

    def end_group(pid):
        """End every process left in the process group a check started (its first process's id), at once."""
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass

    def _stop(pid, timeout):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:  # a child of this process stays "alive" as a zombie until it is collected
                os.waitpid(pid, os.WNOHANG)
            except OSError:
                pass
            if not alive(pid):
                return
            time.sleep(0.05)


def lock(stream):
    """Wait until the lock is taken."""
    while not try_lock(stream):
        time.sleep(0.05)


def alive(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    return _running(pid)


def find_program(name):
    """The full path of a program on PATH, or None. On Windows this also finds .cmd programs such as npm, and never
    looks in the current folder, which Windows searches first: a git.bat in a project would run instead of git."""
    if not WINDOWS:
        return shutil.which(name)
    if os.path.dirname(name):
        return name if os.path.isfile(name) else None
    exts = [""] if os.path.splitext(name)[1] else os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
    here = os.path.normcase(os.path.realpath(os.getcwd()))
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or os.path.normcase(os.path.realpath(folder)) == here:
            continue
        for ext in exts:
            candidate = os.path.join(folder, name + ext)
            if os.path.isfile(candidate):
                return candidate
    return None


def terminate(pid, timeout=5.0):
    """End a background process and wait until it is gone: on Windows its files stay in use until then."""
    if alive(pid):
        _stop(pid, timeout)


def remove_tree(path):
    """Remove a folder even when it holds read-only files, such as git's objects (Windows refuses those otherwise)."""
    top = os.path.abspath(path)

    def writable_then_retry(func, name, _):
        for target in (os.path.dirname(name), name):
            if os.path.commonpath([top, os.path.abspath(target)]) != top:
                continue  # never change the folder around it (for the practice, the home folder)
            try:
                os.chmod(target, stat.S_IRWXU)
            except OSError:
                pass
        func(name)
    shutil.rmtree(path, onerror=writable_then_retry)


def open_page(target):
    """Show a page or file to the person: `open` on a Mac, the default browser elsewhere."""
    if sys.platform == "darwin" and shutil.which("open"):
        subprocess.run(["open", target], check=False, capture_output=True)
        return
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return  # no screen: a text browser would take over the terminal; callers print the link
    if not target.startswith(("http://", "https://")):
        target = Path(target).resolve().as_uri()
    webbrowser.open(target)
