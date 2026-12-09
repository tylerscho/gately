"""Design references from the Awwwards MCP.

gately never changes an AI's settings and never goes online: it reads the settings to see whether the MCP is there,
tells the AI how to add it (the AI asks the person first), and shows the reference images a run saved.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

PACKAGE = "awwwards-mcp@1.23.0"
MCP = {"name": "awwwards", "command": "npx", "args": ["-y", PACKAGE], "env": {"AWWWARDS_MCP_PROFILE": "core"}}
NODE_HOME = "~/.local/share/gately/node"
NODE_PATH = "$HOME/.local/share/gately/node/bin"  # the MCP's npx and node look up `node` on this PATH
MAX_IMAGES = 12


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


def setup_steps(ai, node):
    """What the AI does, only after the person says yes, to add the Awwwards MCP to its own settings."""
    npx = "npx" if node else f"{NODE_HOME}/bin/npx"
    lines = ['Design references (ask the person first): "gately can let me look at award-winning websites for design '
             'ideas. It adds a free tool called the Awwwards MCP to my settings. Shall I add it?" Only on a yes:']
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
    lines.append("- Tell the person it works in new chats. If anything fails, carry on without it: design runs still "
                 "work, they just research by reading sites.")
    return "\n".join(lines)


def images(run):
    """Up to 12 reference images a run saved in its references/ folder, as (label, path inside the run's files)."""
    folder = Path(run.artifacts) / "references"
    if not folder.is_dir():
        return []
    found = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg") and p.is_file())
    return [(p.stem.replace("-", " ").replace("_", " "), f"references/{p.name}") for p in found[:MAX_IMAGES]]
