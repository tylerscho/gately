"""Installing the skill for Codex (~/.agents/skills/gately) and Claude Code (a symlink in ~/.claude/skills), and a
`gately` command in ~/.local/bin. Nothing else on the Mac is touched, and nothing that exists is overwritten."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import GatelyError
from .store import home
from .workflows import DATA

REPO = Path(__file__).resolve().parent.parent


def targets():
    user = Path.home()
    return {"skill": user / ".agents" / "skills" / "gately", "claude": user / ".claude" / "skills" / "gately",
            "bin": user / ".local" / "bin" / "gately"}


def skill_text():
    text = (DATA / "skill" / "SKILL.md").read_text(encoding="utf-8")
    return text.replace("{{GATELY}}", str(REPO / "bin" / "gately"))


def install(dry_run=False):
    t = targets()
    steps = [
        (t["skill"], f"create {t['skill']} with SKILL.md and agents/openai.yaml (Codex finds it here)"),
        (t["claude"], f"link {t['claude']} -> {t['skill']} (Claude Code finds it here)"),
        (t["bin"], f"link {t['bin']} -> {REPO / 'bin' / 'gately'} (the gately command)"),
    ]
    lines = []
    for path, text in steps:
        if path.exists() or path.is_symlink():
            ours = path.is_symlink() and Path(os.readlink(path)).name in ("gately",) or (path / ".gately-skill").exists()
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
        elif not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            source = t["skill"] if path == t["claude"] else REPO / "bin" / "gately"
            os.symlink(source, path)
    header = "Would do (dry run):" if dry_run else "Done:"
    return header + "\n- " + "\n- ".join(lines)


def doctor():
    notes = []
    if sys.version_info < (3, 9):
        notes.append(f"problem: Python {sys.version.split()[0]}; gately needs 3.9 or later")
    if not shutil.which("git"):
        notes.append("problem: git is not installed")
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
    notes.append("design references (Awwwards MCP): " + (f"added to {' and '.join(added)}" if added else
                 "not added; ask your AI to add gately's design references (gately setup shows how)"))
    uns = references.unslop_added()
    added = [name for key, name in (("claude", "Claude Code"), ("codex", "Codex")) if uns[key]]
    notes.append("design rules (unslop by Damir Sokolovsky): " + (f"added to {' and '.join(added)}" if added else
                 "not added; ask your AI to add gately's design helpers (gately setup shows how)"))
    notes.append(f"state folder: {home()}")
    return notes


PATH_LINE = 'export PATH="$HOME/.local/bin:$PATH"  # added by gately setup'
GIT_MISSING = ("macOS is asking to install its developer tools in a small window. Press Install and wait until it "
               "finishes, about 5 minutes. Then ask your AI to run gately setup again.")


def git_works(binary=None, timeout=20):
    """True when git really runs. On a Mac without developer tools, /usr/bin/git is only a stub that fails."""
    try:
        result = subprocess.run([binary or shutil.which("git") or "git", "--version"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _add_path_line(zprofile, path_env):
    """Make the gately command findable in new Terminal windows; returns a line to tell the person, or ''."""
    local_bin = str(Path.home() / ".local" / "bin")
    if local_bin in (path_env or "").split(os.pathsep):
        return ""
    text = zprofile.read_text(encoding="utf-8") if zprofile.is_file() else ""
    if "added by gately setup" in text:
        return ""
    with open(zprofile, "a", encoding="utf-8") as stream:
        stream.write(("" if not text or text.endswith("\n") else "\n") + PATH_LINE + "\n")
    return f"Added one line to {zprofile} so new Terminal windows find the gately command."


def setup(check_git=git_works, start_welcome=None, open_url=None, zprofile=None, path_env=None):
    """Everything a new person's AI runs once: install, check the Mac, open the first visit, say what comes next."""
    if sys.version_info < (3, 9):
        return f"gately needs Python 3.9 or later; this Mac has {sys.version.split()[0]}. Ask your AI to install a newer one."
    if not check_git():
        return GIT_MISSING
    from . import live
    installed = install()
    told = _add_path_line(Path(zprofile or Path.home() / ".zprofile"), os.environ.get("PATH", "") if path_env is None else path_env)
    try:
        link = live.welcome_url((start_welcome or live.start_welcome)())
    except GatelyError as error:
        link = None
        opened = (f"The welcome page did not open ({error}). Run `{targets()['bin']} welcome` to open it"
                  " (in Codex, outside the sandbox).")
    else:
        opened = f"Your welcome page is open: {link}"
        if open_url is None:
            if sys.platform == "darwin" and shutil.which("open"):
                subprocess.run(["open", link], check=False, capture_output=True)
        else:
            open_url(link)
    g = str(targets()["bin"])
    home_dir = str(Path.home())
    lines = [installed, told, "",
             f"gately is set up. {opened}",
             "For the AI in this chat (new chats load gately's skill; this one has not yet):",
             "- Tell the person the welcome page is open in their browser and to answer its questions there.",
             f"- When they ask for their practice run, run `{g} practice`, then repeat `{g} prompt <run>`, do the step, "
             f"`{g} submit <run>`, until gately says delivered. At checks, run `{g} run-checks <run>`. Run gately's "
             "commands from the practice folder.",
             f"- At an approval, run `{g} ask <run>`, tell them the page is open and only they press Approve, then run "
             f"`{g} ask <run> --wait --timeout 100` until they have decided. Never press anything in gately's window "
             "or on the review page.",
             "- If you are Codex: your sandbox blocks gately's own folders. Ask the person once, then add this to "
             "~/.codex/config.toml (if it already has a [sandbox_workspace_write] section, add these paths to its "
             "writable_roots instead of a second section, which would stop Codex starting):",
             "  [sandbox_workspace_write]",
             f'  writable_roots = ["{home_dir}/.gately", "{home_dir}/.local/share/gately", "{home_dir}/gately-practice"]',
             f"  and run `{g} welcome` and `{g} ask` outside the sandbox (they open a page on this Mac); the person "
             "approves that."]
    from . import profile, references
    have, uns = references.configured(), references.unslop_added()
    names = {"claude": "Claude Code", "codex": "Codex"}
    missing = [ai for ai in (profile.detect_ai() or ["claude"]) if not (have.get(ai) and uns.get(ai))]
    if missing:
        node = references.node_ok()
        for ai in missing:
            lines += ["", f"If you are {names[ai]}:",
                      references.setup_steps(ai, node, awwwards=not have.get(ai), unslop=not uns.get(ai))]
    return "\n".join(line for line in lines if line is not None).replace("\n\n\n", "\n\n").strip()
