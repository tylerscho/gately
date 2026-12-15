"""gately's two design helpers: the Awwwards MCP (design references) and unslop by Damir Sokolovsky (design rules).

gately never changes an AI's settings and never goes online: it reads the settings to see whether each helper is there,
tells the AI how to add it (the AI asks the person first), and shows the reference images a run saved.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

PACKAGE = "awwwards-mcp@1.23.0"
MCP = {"name": "awwwards", "command": "npx", "args": ["-y", PACKAGE], "env": {"AWWWARDS_MCP_PROFILE": "core"}}
NODE_HOME = "~/.local/share/gately/node"
NODE_PATH = "$HOME/.local/share/gately/node/bin"  # the MCP's npx and node look up `node` on this PATH
MAX_IMAGES = 12
UNSLOP_REPO = "https://github.com/heydamir/unslop"
UNSLOP_HOME = "~/.local/share/gately/unslop"


def node_ok(run=subprocess.run, find=shutil.which):
    """True when npx is there and Node.js is version 18 or later."""
    node, npx = find("node"), find("npx")
    if not node or not npx:
        return False
    try:
        out = run([node, "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    match = re.match(r"v(\d+)", (out or "").strip())
    return bool(match) and int(match.group(1)) >= 18


def configured(claude_json=None, codex_toml=None):
    """Whether each AI's own settings already name the Awwwards MCP. Reads only."""
    claude_json = Path(claude_json or Path.home() / ".claude.json")
    codex_toml = Path(codex_toml or Path.home() / ".codex" / "config.toml")
    try:
        servers = json.loads(claude_json.read_text(encoding="utf-8")).get("mcpServers") or {}
        claude = isinstance(servers, dict) and "awwwards" in servers
    except (OSError, ValueError, AttributeError):
        claude = False
    try:
        codex = bool(re.search(r"(?m)^\s*\[mcp_servers\.awwwards\]", codex_toml.read_text(encoding="utf-8")))
    except OSError:
        codex = False
    return {"claude": claude, "codex": codex}


def unslop_added(plugins_json=None, claude_skills=None, agents_skills=None, codex_skills=None):
    """Whether each AI already has the unslop skill: the Claude Code plugin or a copied skill folder. Reads only."""
    plugins_json = Path(plugins_json or Path.home() / ".claude" / "plugins" / "installed_plugins.json")
    claude_skills = Path(claude_skills or Path.home() / ".claude" / "skills")
    agents_skills = Path(agents_skills or Path.home() / ".agents" / "skills")
    # Codex's own skill installer (unslop's README suggests it) puts skills in $CODEX_HOME/skills
    codex_skills = Path(codex_skills or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "skills")
    try:
        plugins = json.loads(plugins_json.read_text(encoding="utf-8")).get("plugins")
        plugin = isinstance(plugins, dict) and "unslop@heydamir" in plugins
    except (OSError, ValueError, AttributeError):
        plugin = False
    return {"claude": plugin or (claude_skills / "unslop" / "SKILL.md").is_file(),
            "codex": any((folder / "unslop" / "SKILL.md").is_file() for folder in (agents_skills, codex_skills))}


AWWWARDS_ASK = "the Awwwards MCP, which lets me look at award-winning websites for ideas"
UNSLOP_ASK = "unslop by Damir Sokolovsky, design rules that stop screens looking AI-made"


def setup_steps(ai, node, awwwards=True, unslop=True):
    """What the AI does, only after the person says yes, to add the design helpers that are missing."""
    if not (awwwards or unslop):
        return ""
    if awwwards and unslop:
        ask = (f"gately can add two free design helpers to my settings, downloaded from the internet: {AWWWARDS_ASK}, "
               f"and {UNSLOP_ASK}. Shall I add both?")
    else:
        ask = (f"gately can add a free design helper to my settings, downloaded from the internet: "
               f"{AWWWARDS_ASK if awwwards else UNSLOP_ASK}. Shall I add it?")
    lines = [f'Design helpers (ask the person first): "{ask}" Only on a yes:']
    if awwwards:
        npx = "npx" if node else f"{NODE_HOME}/bin/npx"
        if not node:
            lines.append(f"- Node.js 18 or later is needed and missing. Install it for this user only, with no admin "
                         f"password: download the macOS tarball of the current Node.js LTS from nodejs.org into "
                         f"{NODE_HOME} (so {npx} exists), then use that npx below.")
        path_env = "" if node else f"PATH={NODE_PATH}:/usr/bin:/bin"
        if ai == "codex":
            extra = f" --env {path_env}" if path_env else ""
            lines.append(f"- Run (outside the sandbox; the person approves): codex mcp add awwwards --env "
                         f"AWWWARDS_MCP_PROFILE=core{extra} -- {npx} -y {PACKAGE}")
        else:
            extra = f" -e {path_env}" if path_env else ""
            lines.append(f"- Run: claude mcp add --scope user awwwards -e AWWWARDS_MCP_PROFILE=core{extra} -- "
                         f"{npx} -y {PACKAGE}")
    if unslop:
        if ai == "codex":
            lines.append(f"- Run (outside the sandbox; the person approves): git clone --depth 1 {UNSLOP_REPO} "
                         f"{UNSLOP_HOME} (or git -C {UNSLOP_HOME} pull if that folder is already there), then "
                         f"mkdir -p ~/.agents/skills && cp -R {UNSLOP_HOME}/skills/unslop ~/.agents/skills/")
        else:
            lines.append("- Run: claude plugin marketplace add heydamir/unslop, then "
                         "claude plugin install unslop@heydamir")
    lines.append("- Tell the person they work in new chats. If anything fails, carry on without it: design runs still "
                 "work without these helpers.")
    return "\n".join(lines)


def images(run):
    """Up to 12 reference images a run saved in its references/ folder, as (label, path inside the run's files)."""
    folder = Path(run.artifacts) / "references"
    if not folder.is_dir():
        return []
    found = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg") and p.is_file())
    return [(p.stem.replace("-", " ").replace("_", " "), f"references/{p.name}") for p in found[:MAX_IMAGES]]
