"""Installing the skill for Codex (~/.agents/skills/gately) and Claude Code (~/.claude/skills/gately: a symlink, or a
copy on Windows), and a `gately` command in ~/.local/bin (a symlink, or on Windows `gately.cmd` plus a `gately` script
for Git Bash). gately replaces only what is its own: its skill folder, its launcher and its links, each time it
installs. Anything else already at those places is left alone and reported. Setup also puts ~/.local/bin on the PATH
(one line in the shell profile, or the Windows user PATH). Nothing else on the computer is touched."""
import json
import ntpath
import os
import shutil
import sys
from pathlib import Path

from . import GatelyError, app, system
from .store import home
from .workflows import DATA

REPO = Path(__file__).resolve().parent.parent
LAUNCHER_MARK = "gately launcher"
APP_MARK = ".gately-app"
APP_GONE = ("gately: the gately app is not where it was. Open the gately app once, and it sets up the gately command "
            "again. If you removed the app, download it again and open it once.")


def from_app():
    """The gately app's version, when this copy of gately sits inside the app (the app writes APP_MARK); else None."""
    try:
        return (REPO / APP_MARK).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def misplaced(executable):
    """True when the app runs from a place that will disappear: its disk image, or a macOS translocated copy."""
    return sys.platform == "darwin" and ("/AppTranslocation/" in executable or executable.startswith("/Volumes/"))


def command_path():
    """The gately command: ~/.local/bin/gately, or gately.cmd on Windows."""
    return Path.home() / ".local" / "bin" / ("gately.cmd" if sys.platform == "win32" else "gately")


def profile_file():
    """The shell file that puts ~/.local/bin on the PATH: ~/.zprofile on a Mac, ~/.profile on Linux, none on Windows."""
    if sys.platform == "win32":
        return None
    return Path.home() / (".zprofile" if sys.platform == "darwin" else ".profile")


def targets():
    user = Path.home()
    return {"skill": user / ".agents" / "skills" / "gately", "claude": user / ".claude" / "skills" / "gately",
            "bin": command_path()}


def skill_text():
    text = (DATA / "skill" / "SKILL.md").read_text(encoding="utf-8")
    own = sys.platform == "win32" or from_app() is not None
    command = command_path().as_posix() if own else str(REPO / "bin" / "gately")
    return text.replace("{{GATELY}}", command).replace("{{HOME}}", Path.home().as_posix()).replace(
        "{{CODEX_ROOTS}}", codex_roots().replace("\n", "\n     "))


def codex_roots():
    """The Codex setting that lets its sandbox write gately's folders."""
    home_dir = Path.home().as_posix()
    return ("[sandbox_workspace_write]\n"
            f'writable_roots = ["{home_dir}/.gately", "{home_dir}/.local/share/gately", "{home_dir}/gately-practice"]')


def _cmd_path(path):
    """A path as a .cmd file must write it: % doubled, and the home folder as %USERPROFILE%, because cmd.exe reads
    the file in the console's code page, so a name such as José would not survive."""
    text, home = str(path).replace("%", "%%"), str(Path.home()).replace("%", "%%")
    if text.lower().startswith(home.lower()):
        text = "%USERPROFILE%" + text[len(home):]
    return text


def _launcher(path, app=False):
    """A small file that runs gately with this Python: a .cmd for Windows, or a sh script for Git Bash and the app.
    With app=True it first checks that the app's Python is still there."""
    python, main = Path(sys.executable), REPO / "gately_main.py"
    if path.suffix == ".cmd":
        check = f'if not exist "{_cmd_path(python)}" (echo {APP_GONE} 1>&2 & exit /b 1)\n' if app else ""
        text = f'@echo off\nrem {LAUNCHER_MARK}\n{check}"{_cmd_path(python)}" -I -B "{_cmd_path(main)}" %*\n'
        newline = "\r\n"
    else:
        check = f'[ -x "{python.as_posix()}" ] || {{ echo "{APP_GONE}" >&2; exit 1; }}\n' if app else ""
        text = f'#!/bin/sh\n# {LAUNCHER_MARK}\n{check}exec "{python.as_posix()}" -I -B "{main.as_posix()}" "$@"\n'
        newline = "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as stream:
        stream.write(text)
    if path.suffix != ".cmd":
        path.chmod(0o755)


def _ours(path):
    if path.is_symlink():
        return Path(os.readlink(path)).name == "gately"
    if path.is_dir():
        return (path / ".gately-skill").exists()
    try:
        return LAUNCHER_MARK in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def install(dry_run=False):
    t = targets()
    windows = sys.platform == "win32"
    in_app = from_app() is not None  # the command is a launcher file for the app's Python, rewritten every time
    steps = [
        (t["skill"], f"create {t['skill']} with SKILL.md and agents/openai.yaml (Codex finds it here)"),
        (t["claude"], f"{'copy the skill to' if windows else 'link'} {t['claude']}"
                      f"{'' if windows else ' -> ' + str(t['skill'])} (Claude Code finds it here)"),
        (t["bin"], f"write {t['bin']} (the gately command)" if windows or in_app else
                   f"link {t['bin']} -> {REPO / 'bin' / 'gately'} (the gately command)"),
    ]
    if windows:
        steps.append((t["bin"].with_name("gately"), f"write {t['bin'].with_name('gately')} (the gately command in Git Bash)"))
    lines = []
    for path, text in steps:
        if path.exists() or path.is_symlink():
            ours = _ours(path)
            lines.append(f"{'update' if ours else 'skip, something else is there'}: {path}")
            if not ours:
                continue
        else:
            lines.append(text)
        if dry_run:
            continue
        if path == t["skill"]:
            (path / "agents").mkdir(parents=True, exist_ok=True)
            (path / "SKILL.md").write_text(skill_text(), encoding="utf-8")
            shutil.copyfile(DATA / "skill" / "agents" / "openai.yaml", path / "agents" / "openai.yaml")
            (path / ".gately-skill").write_text("installed by gately\n")
        elif path == t["claude"]:
            if windows:
                shutil.copytree(t["skill"], path, dirs_exist_ok=True)  # Windows makes symlinks only in Developer Mode
            elif not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(t["skill"], path)
        elif windows or in_app:
            if path.is_symlink():
                path.unlink()  # writing through the old link would change the file it points to
            _launcher(path, app=in_app)
        else:
            if path.is_symlink() or path.exists():
                path.unlink()  # ours already: the app's launcher, a dangling link, or a link to another copy
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(REPO / "bin" / "gately", path)
    header = "Would do (dry run):" if dry_run else "Done:"
    return header + "\n- " + "\n- ".join(lines)


def doctor():
    version = from_app()
    notes = [f"gately runs from: the gately app, version {version} ({REPO})" if version else f"gately runs from: {REPO}"]
    if sys.version_info < (3, 9):
        notes.append(f"problem: Python {sys.version.split()[0]}; gately needs 3.9 or later")
    from . import gitscope
    if not gitscope.git_usable():
        notes.append("note: git was not found, so gately keeps its own list of changed files")
    try:
        home()
    except OSError as error:
        notes.append(f"problem: cannot write gately's state folder: {error}")
    if str(home()).startswith(str(Path.home() / "Documents")) or str(home()).startswith(str(Path.home() / "Desktop")):
        notes.append("warning: gately's state folder is inside an iCloud-synced folder")
    t = targets()
    notes.append(f"skill for Codex: {'installed' if (t['skill'] / 'SKILL.md').exists() else 'not installed (gately install)'}")
    notes.append(f"skill for Claude Code: {'installed' if t['claude'].exists() else 'not installed (gately install)'}")
    from . import references
    have = references.configured()
    added = [name for key, name in (("claude", "Claude Code"), ("codex", "Codex")) if have[key]]
    notes.append("design references (award-winning websites your AI can look at for ideas): " + (
        f"added to {' and '.join(added)}" if added else
        "not added; ask your AI to add gately's design references (gately setup shows how)"))
    uns = references.unslop_added()
    added = [name for key, name in (("claude", "Claude Code"), ("codex", "Codex")) if uns[key]]
    notes.append("design rules (unslop by Damir Sokolovsky): " + (f"added to {' and '.join(added)}" if added else
                 "not added; ask your AI to add gately's design helpers (gately setup shows how)"))
    notes.append(f"state folder: {home()}")
    return notes


PATH_LINE = 'export PATH="$HOME/.local/bin:$PATH"  # added by gately setup'


def _add_path_line(profile, path_env):
    """Make the gately command findable in new Terminal windows; returns a line to tell the person, or ''."""
    local_bin = str(Path.home() / ".local" / "bin")
    if local_bin in (path_env or "").split(os.pathsep):
        return ""
    text = profile.read_text(encoding="utf-8") if profile.is_file() else ""
    if "added by gately setup" in text:
        return ""
    with open(profile, "a", encoding="utf-8") as stream:
        stream.write(("" if not text or text.endswith("\n") else "\n") + PATH_LINE + "\n")
    return f"Added one line to {profile} so new Terminal windows find the gately command."


def add_to_windows_path(folder, current):
    """The user PATH with folder added at the end, or None when it is already there (case, a trailing \\ and
    %VARIABLES% ignored)."""
    parts = [part for part in (current or "").split(";") if part]
    same = folder.rstrip("\\/").lower()
    if any(ntpath.expandvars(part).rstrip("\\/").lower() == same for part in parts):
        return None
    return ";".join(parts + [folder])


def _check_path_value(value):
    if not isinstance(value, str):  # a list or bytes: not something gately should rewrite
        raise OSError("your PATH setting is not plain text")
    return value


def _windows_user_path(folder):
    """Add folder to the user's PATH in the Windows registry and tell open programs. Windows only."""
    import ctypes
    import winreg
    access = winreg.KEY_READ | winreg.KEY_WRITE
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, access) as key:
        try:
            current, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, kind = "", winreg.REG_EXPAND_SZ
        new = add_to_windows_path(folder, _check_path_value(current))
        if new is None:
            return
        winreg.SetValueEx(key, "Path", 0, kind if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else winreg.REG_EXPAND_SZ,
                          new)
    # WM_SETTINGCHANGE to every window, so new Terminal windows see the change without signing out.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)


def _add_windows_path(path_env, user_path):
    folder = str(command_path().parent)
    if add_to_windows_path(folder, path_env) is None:
        return ""
    try:
        user_path(folder)
    except OSError as error:
        return f"Could not add {folder} to your PATH ({error}); use the full command {command_path()} instead."
    return f"Added {folder} to your PATH. New Terminal windows find the gately command."


def helper_steps():
    """The design helpers offer, one "If you are Claude Code:" or "If you are Codex:" block per AI that lacks them."""
    from . import profile, references
    have, uns = references.configured(), references.unslop_added()
    names = {"claude": "Claude Code", "codex": "Codex"}
    missing = [ai for ai in (profile.detect_ai() or ["claude"]) if not (have.get(ai) and uns.get(ai))]
    lines = []
    if missing:
        node = references.node_ok()
        for ai in missing:
            lines += ["", f"If you are {names[ai]}:",
                      references.setup_steps(ai, node, awwwards=not have.get(ai), unslop=not uns.get(ai))]
    return lines


def setup(start_welcome=None, open_url=None, profile=None, path_env=None, user_path=None):
    """Everything a new person's AI runs once: install, check the Mac, open the first visit, say what comes next."""
    if sys.version_info < (3, 9):
        return f"gately needs Python 3.9 or later; this Mac has {sys.version.split()[0]}. Ask your AI to install a newer one."
    from . import live
    installed = install()
    path_env = os.environ.get("PATH", "") if path_env is None else path_env
    if sys.platform == "win32":
        told = _add_windows_path(path_env, user_path or _windows_user_path)
    else:
        told = _add_path_line(Path(profile or profile_file()), path_env)
    try:
        link = live.welcome_url((start_welcome or live.start_welcome)())
    except GatelyError as error:
        link = None
        opened = (f"The welcome page did not open ({error}). Run `{targets()['bin']} welcome` to open it"
                  " (in Codex, outside the sandbox).")
    else:
        opened = f"Your welcome page is open: {link}"
        (open_url or system.open_page)(link)
    g = targets()["bin"].as_posix()  # / works in PowerShell, cmd and Git Bash, and in Codex's TOML
    roots = codex_roots().replace("\n", "\n  ")
    lines = [installed, told, "",
             f"gately is set up. {opened}",
             "For the AI in this chat (new chats load gately's skill; this one has not yet):",
             "- Tell the person the welcome page is open in their browser and to answer its questions there.",
             f"- When they ask for their practice run, run `{g} practice`, then repeat `{g} prompt <run>`, do the step, "
             f"`{g} submit <run>`, until gately says delivered. At checks, run `{g} run-checks <run>`. Run gately's "
             f"commands from the practice folder. In the practice project, run Python as `{g} python <file>`.",
             f"- At an approval, run `{g} ask <run>`, tell them the page is open and only they press Approve, then run "
             f"`{g} ask <run> --wait --timeout 100` until they have decided. Never press anything in gately's window "
             "or on the review page.",
             "- If you are Codex: your sandbox blocks gately's own folders. Ask the person once, then add this to "
             "~/.codex/config.toml (if it already has a [sandbox_workspace_write] section, add these paths to its "
             "writable_roots instead of a second section, which would stop Codex starting):",
             f"  {roots}",
             f"  and run `{g} welcome` and `{g} ask` outside the sandbox (they open a page on this Mac); the person "
             "approves that."]
    lines += helper_steps()
    return "\n".join(line for line in lines if line is not None).replace("\n\n\n", "\n\n").strip()



def _bad_request(request):
    """The app's request as a dict, or None when it is not JSON with a port and a token."""
    try:
        data = json.loads(request)
    except ValueError:
        return None
    port, token = (data.get("port"), data.get("token")) if isinstance(data, dict) else (None, None)
    if not (isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535):
        return None
    return data if isinstance(token, str) and app.TOKEN.match(token) else None


def setup_app(request, start_welcome=None, profile=None, path_env=None, user_path=None):
    """Setup, run by the gately app at each start. `request` is the app's {"port", "token"} as JSON."""
    result = {"first": False, "welcome": None, "problem": None}
    if from_app() is None:
        result["problem"] = "gately setup --app is only for the gately app"
        return result
    data = _bad_request(request)
    if data is None:
        result["problem"] = "the gately app sent a bad request; open it again"
        return result
    if misplaced(sys.executable):
        result["problem"] = ("Move gately into your Applications folder first. Drag it there from the window that "
                             "opened, then open it from Applications.")
        return result
    from . import live
    result["first"] = not (home() / app.FILE).exists()
    install()
    path_env = os.environ.get("PATH", "") if path_env is None else path_env
    if sys.platform == "win32":
        _add_windows_path(path_env, user_path or _windows_user_path)
    else:
        _add_path_line(Path(profile or profile_file()), path_env)
    info = {"pid": os.getppid(), "port": data["port"], "token": data["token"], "version": from_app(),
            "python": sys.executable, "gately": str(REPO)}
    target = home() / app.FILE
    temp = target.with_name(app.FILE + ".tmp")
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as stream:
        json.dump(info, stream)
    os.replace(temp, target)
    if result["first"]:
        try:
            result["welcome"] = live.welcome_url((start_welcome or live.start_welcome)())
        except GatelyError:
            pass
    return result
