"""Asking a person. On macOS: a dialog on the screen (an agent's shell command cannot click it). Elsewhere: a code
typed at the controlling terminal (/dev/tty), which an agent's tool call does not have.

There is deliberately no environment variable or flag that weakens this. Tests pass their own confirmer.
"""
import secrets
import shutil
import subprocess
import sys

from . import GatelyError

DIALOG_LIMIT = 1800
DIALOG_SECONDS = 900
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
    if confirmer is not None:
        sys.stderr.write(f"\n{title}\n{text}\n\n")
        return confirmer(title, text, allow_sendback)
    if sys.platform == "darwin" and shutil.which("osascript"):
        return _dialog(title, text, allow_sendback, ask_reason, confirm_label)
    return _tty(title, text, allow_sendback or ask_reason)


def _dialog(title, text, allow_sendback, ask_reason=False, confirm_label="Approve"):
    shown = text if len(text) <= DIALOG_LIMIT else text[:DIALOG_LIMIT] + "\n... (the rest is in the terminal output)"
    try:
        mode = "field" if ask_reason else ("three" if allow_sendback else "two")
        result = subprocess.run(["osascript", "-e", _DIALOG, shown, f"gately: {title}", mode, confirm_label],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=DIALOG_SECONDS + 60)
    except subprocess.TimeoutExpired:
        return ("cancel", "")
    if result.returncode:
        if "-128" in result.stderr:
            return ("cancel", "")
        raise GatelyError("could not show the approval dialog (no screen session?). Approvals need a person; "
                        f"osascript said: {result.stderr.strip()[:200]}")
    button, gave_up, *rest = (result.stdout.rstrip("\n").split("\n") + ["", ""])[:3]
    if gave_up.strip() == "true":
        return ("cancel", "")
    if button in ("Approve", confirm_label):
        return ("approve", "")
    if button == "Send back":
        reason = (rest[0] if rest else "").strip()
        return ("sendback", reason or "sent back by the owner")
    return ("cancel", "")


def _tty(title, text, allow_sendback):
    try:
        tty = open("/dev/tty", "r+")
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
