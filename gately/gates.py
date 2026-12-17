"""Asking a person. On macOS: a dialog on the screen (an agent's shell command cannot click it). On Windows and Linux
with a screen: a small window (tkdialog.py); there, other programs the person runs could press its buttons (an
accepted, documented limit; the skill tells the AI never to press anything in gately's window). Otherwise: a code
typed at the controlling terminal (/dev/tty), which an agent's tool call usually does not have; an AI that starts
gately inside a terminal of its own making could answer it (documented in the README's honest limits). Each approval
records which of these was used.

There is deliberately no environment variable or flag that weakens this. Tests pass their own confirmer.
"""
import importlib.util
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from . import GatelyError, system
from . import app as desktop  # not `app`: method() has a parameter of that name

DIALOG_LIMIT = 1800
DIALOG_SECONDS = 900
WINDOW = Path(__file__).with_name("tkdialog.py")
OSASCRIPT = "/usr/bin/osascript"  # never one found on PATH: a program earlier on PATH could answer for the person
TTY = "/dev/tty"
last_way = ""  # how the latest confirm was really answered
BUTTONS = {"two": None, "three": {"Cancel", "Send back", "Approve"}, "field": {"Cancel", "Send back"}}
# The only settings the window takes from the caller. Anything else could load code into it (Tcl/Tk libraries,
# LD_PRELOAD, X locale modules), and its home is an empty folder, because Tk reads Tcl from ~/.Xdefaults.
WINDOW_ENV = {"DISPLAY", "XAUTHORITY", "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES",
              "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
NO_WINDOW = ("this needs Python's Tcl/Tk to show the approval window, and this Python has none. Install Python from "
             "python.org with \"tcl/tk and IDLE\" ticked, then run gately setup again")
_DIALOG = """on run argv
set theText to item 1 of argv
set theTitle to item 2 of argv
set theMode to item 3 of argv
if theMode is "field" then
  set r to display dialog theText with title theTitle default answer "" buttons {"Cancel", "Send back"} default button "Send back" cancel button "Cancel" giving up after %d
  return (button returned of r) & linefeed & (gave up of r as text) & linefeed & (text returned of r)
else if theMode is "three" then
  set r to display dialog theText with title theTitle buttons {"Cancel", "Send back", "Approve"} default button "Cancel" cancel button "Cancel" giving up after %d
  return (button returned of r) & linefeed & (gave up of r as text) & linefeed
else
  set theLabel to item 4 of argv
  set r to display dialog theText with title theTitle buttons {"Cancel", theLabel} default button theLabel cancel button "Cancel" giving up after %d
  return (button returned of r) & linefeed & (gave up of r as text) & linefeed
end if
end run""" % (DIALOG_SECONDS, DIALOG_SECONDS, DIALOG_SECONDS)


def confirm(title, text, allow_sendback=False, confirmer=None, ask_reason=False, confirm_label="Approve"):
    """Return ("approve", ""), ("sendback", reason) or ("cancel", "").
    allow_sendback shows Send back; ask_reason shows only a text box and Send back (to ask why)."""
    global last_way
    if confirmer is not None:
        last_way = "test"
        sys.stderr.write(f"\n{title}\n{text}\n\n")
        return confirmer(title, text, allow_sendback)
    if not (allow_sendback or ask_reason) and len(text) <= DIALOG_LIMIT:
        answer = _app(title, text, confirm_label)
        if answer is not None:
            last_way = "app"
            return answer
    way = method(app=False)
    last_way = way
    if way == "applescript":
        return _dialog(title, text, allow_sendback, ask_reason, confirm_label)
    if way == "none":
        raise GatelyError(NO_WINDOW)
    if way == "window":
        try:
            return _window(title, text, allow_sendback, ask_reason, confirm_label)
        except GatelyError:
            if sys.platform == "win32":  # Windows has no terminal code to fall back to (no /dev/tty)
                raise GatelyError(NO_WINDOW) from None
            sys.stderr.write("gately: the approval window did not open, so this terminal asks instead.\n")
            last_way = "terminal"
    return _tty(title, text, allow_sendback or ask_reason)


def method(confirmer=None, app=True):
    """How confirm asks: "test" (a test's stand-in), "app" (the desktop app, when it runs), "applescript", "window",
    "terminal", or "none" (Windows without Tcl/Tk: it has no terminal code, so it cannot ask)."""
    if confirmer is not None:
        return "test"
    if app and desktop.running():
        return "app"
    if sys.platform == "darwin" and os.path.exists(OSASCRIPT):
        return "applescript"
    # Tk needs X (XWayland sets DISPLAY); the tkinter package is there even when Tk itself is not, so look for _tkinter.
    screen = sys.platform == "win32" or (sys.platform.startswith("linux") and os.environ.get("DISPLAY"))
    if screen and importlib.util.find_spec("_tkinter"):
        return "window"
    return "none" if sys.platform == "win32" else "terminal"


def window_available():
    """True when a person can answer in a window on this screen (not only in a Terminal)."""
    return method() in ("app", "applescript", "window")


def _shown(text):
    return text if len(text) <= DIALOG_LIMIT else text[:DIALOG_LIMIT] + "\n... (the rest is in the terminal output)"


def _answer(button, gave_up, reason, confirm_label):
    if gave_up:
        return ("cancel", "")
    if button in ("Approve", confirm_label):
        return ("approve", "")
    if button == "Send back":
        return ("sendback", (reason or "").strip() or "sent back by the owner")
    return ("cancel", "")


def _window(title, text, allow_sendback, ask_reason=False, confirm_label="Approve"):
    mode = "field" if ask_reason else ("three" if allow_sendback else "two")
    # The whole text: the window scrolls, so nothing at the end of a long command is hidden.
    ask = json.dumps({"title": f"gately: {title}", "text": text, "mode": mode, "label": confirm_label,
                      "seconds": DIALOG_SECONDS})
    env = {k: v for k, v in os.environ.items() if k.upper() in WINDOW_ENV}
    if not system.WINDOWS:
        env.setdefault("XAUTHORITY", str(Path.home() / ".Xauthority"))  # X finds it in the real home by default
    try:
        with tempfile.TemporaryDirectory(prefix="gately-window-") as home:
            env.update(HOME=home, USERPROFILE=home)
            # the text goes in on stdin, never as an argument
            result = subprocess.run([sys.executable, "-I", "-B", str(WINDOW)], input=ask, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=DIALOG_SECONDS + 60,
                                    env=env, **system.no_window())
    except subprocess.TimeoutExpired:
        return ("cancel", "")
    if result.returncode != 0:
        raise GatelyError("could not show the approval window (no screen?). Approvals need a person; "
                          f"the window said: {(result.stderr or '').strip()[:200]}")
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    buttons = BUTTONS[mode] or {"Cancel", confirm_label}
    # Exactly the window's own answer, byte for byte as it prints it: anything else (another program writing into
    # the pipe, even a repeated key that JSON would quietly accept) is a Cancel.
    checked = _checked(data, buttons, confirm_label) if result.stdout == json.dumps(data) else None
    if checked is None:
        sys.stderr.write("gately: the approval window's answer was not its own, so it counts as Cancel.\n")
        return ("cancel", "")
    return checked


def _checked(data, buttons, confirm_label):
    """The answer for a window's or the app's reply, or None when it is not exactly the shape they send."""
    if not (isinstance(data, dict) and set(data) == {"button", "gave_up", "text"}
            and type(data["button"]) is str and data["button"] in buttons
            and type(data["gave_up"]) is bool and type(data["text"]) is str):
        return None
    return _answer(data["button"], data["gave_up"], data["text"], confirm_label)


def _app(title, text, confirm_label):
    """Ask the desktop app. None means it is not there to ask, so the next window asks."""
    data = desktop.confirm(f"gately: {title}", text, confirm_label, DIALOG_SECONDS)
    if data is None:
        return None
    answer = _checked(data, {"Cancel", confirm_label}, confirm_label)
    if answer is None:
        sys.stderr.write("gately: the app's answer was not its own, so it counts as Cancel.\n")
        return ("cancel", "")
    return answer


def _dialog(title, text, allow_sendback, ask_reason=False, confirm_label="Approve"):
    shown = _shown(text)
    try:
        mode = "field" if ask_reason else ("three" if allow_sendback else "two")
        result = subprocess.run([OSASCRIPT, "-e", _DIALOG, shown, f"gately: {title}", mode, confirm_label],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=DIALOG_SECONDS + 60)
    except subprocess.TimeoutExpired:
        return ("cancel", "")
    except OSError as error:  # osascript could not start: say so, as when it fails
        raise GatelyError(f"could not show the approval dialog ({error.__class__.__name__}). Approvals need a person") from None
    if result.returncode:
        if "-128" in result.stderr:
            return ("cancel", "")
        raise GatelyError("could not show the approval dialog (no screen session?). Approvals need a person; "
                        f"osascript said: {result.stderr.strip()[:200]}")
    button, gave_up, *rest = (result.stdout.rstrip("\n").split("\n") + ["", ""])[:3]
    return _answer(button, gave_up.strip() == "true", rest[0] if rest else "", confirm_label)


def _tty(title, text, allow_sendback):
    try:  # as getpass does: open("/dev/tty", "r+") fails on a real terminal, which cannot seek
        tty = io.TextIOWrapper(io.FileIO(os.open(TTY, os.O_RDWR | getattr(os, "O_NOCTTY", 0)), "w+"), encoding="utf-8",
                               errors="replace")
    except OSError:
        raise GatelyError("this needs a person: run it yourself in a terminal window") from None
    with tty:
        code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
        tty.write(f"\n{title}\n{text}\n\nType {code} to approve")
        tty.write(", or 'back: <reason>' to send it back" if allow_sendback else "")
        tty.write(". Anything else cancels.\n> ")
        tty.flush()
        answer = tty.readline().strip()
    if answer == code:
        return ("approve", "")
    if allow_sendback and answer.lower().startswith("back:"):
        return ("sendback", answer[5:].strip() or "sent back by the owner")
    return ("cancel", "")
