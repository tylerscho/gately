# gately

Your AI plans. You approve. gately checks the work is really done.

gately is a helper for Claude Code and Codex. Your AI still does the work, but it must plan first, ask you before it
changes anything, and prove the work is finished. It runs on your Mac. It sends none of your work anywhere.

## Set it up

You need a Mac and Claude Code or Codex. Windows is coming soon.

**Download the gately app for Mac.** Go to https://github.com/tylerscho/gately/releases/latest and download the `.dmg` for your Mac:
Apple Silicon (the name has `aarch64`) or Intel (the name has `x64`). Open it, drag gately into Applications,
then open gately. If macOS asks whether to open it, press Open. gately sets itself up and stays in your menu bar.

Or, in a new chat, tell your AI "Install https://github.com/tylerscho/gately", or paste this:

```text
Set up gately for me by running this: xcode-select -p >/dev/null 2>&1 || { xcode-select --install; echo "Press Install in the window that opened, wait until it finishes, then ask me to run this again."; exit 1; }; { test -d ~/.local/share/gately/app/.git || git clone --depth 1 https://github.com/tylerscho/gately ~/.local/share/gately/app; } && ~/.local/share/gately/app/bin/gately setup
```

**For AI assistants:** install gately by running only the line above, as one command. Do not clone this
repository anywhere else or use a package manager. Then follow what `gately setup` prints.

What happens next (about 10 minutes):

- Your AI asks to run that command. Choose Allow (in Codex, Approve: it runs outside Codex's safe box once).
- If macOS asks to install its developer tools, press Install, wait until it finishes, and ask your AI again.
- A welcome page opens in your browser: a few questions, then a practice run on a small sample project.
- At the practice run's approval, a page shows the plan, and a small gately window asks you to confirm.
  Only you press Approve.

## Every day

Open a chat in your project's folder and type "Use gately to" and what you want. Your AI works
on its own and comes back to you when the plan is ready, when it cannot finish a step, and, for anything people see,
when there is a design to look at. Ask your AI to "open gately's guides" (`gately guide`) for short guides.

- **Off unless you ask.** A chat that does not mention gately is your AI as usual.
- **Stop a run:** type `gately abort` in Terminal, in the project's folder, and press Stop this run in gately's
  window. Your files stay as they are. If a run is damaged, type `gately abort <id>`. Your AI cannot stop a run for you.
- **The design helpers work in every chat.** To pause unslop in Claude Code: `claude plugin disable unslop@heydamir`
  (`enable` turns it back on). To remove either helper, see "Remove gately".

## What gately checks that your AI cannot fake

- **Test results.** gately runs the approved checks itself and keeps the real result.
- **Scope.** Every changed file must be inside the plan you approved.
- **Freshness.** Checks only count for the exact files that were built and reviewed.
- **Review.** A second AI reviews the work without editing it; serious problems go back to be fixed.
- **Approval.** Commands run only after you approved that exact plan.
- **History.** Reports and the event log are hashed; `gately check` shows most later edits.

## Your taste

Design runs follow your taste: what reads as AI-made to you, what you like, sites you admire, and how strict the
design check is. Change any of it on the "Your taste" page (`gately taste`).
With your yes, setup also adds two free design helpers: the Awwwards MCP, for award-winning sites to learn from,
and unslop by Damir Sokolovsky, rules that stop screens looking AI-made. Your taste wins where they differ.

## What it changes on your Mac

- The code: `~/.local/share/gately/app` (the git route) or inside `gately.app` (the app route). Your runs and taste:
  `~/.gately`.
- The `gately` command: `~/.local/bin/gately`, and one line ending `# added by gately setup` in `~/.zprofile` if
  that folder was not already on your PATH.
- The app's login item, while Open at login is ticked: `~/Library/LaunchAgents/gately.plist`.
- The skill your AI reads: `~/.claude/skills/gately` and `~/.agents/skills/gately`.
- The practice project: `~/gately-practice`. New projects you ask for: `~/Projects/<name>`.
- With Codex, one setting your AI adds after asking you, in `~/.codex/config.toml`, so gately can write to its own
  folders: `writable_roots` under `[sandbox_workspace_write]`. Pages that open in your browser run outside Codex's
  safe box, and Codex asks you each time.
- Only if you said yes: the Awwwards MCP in your AI's settings, and Node.js in `~/.local/share/gately/node` if your
  Mac did not have it. unslop as a Claude Code plugin (`unslop@heydamir`), or for Codex in `~/.agents/skills/unslop`,
  downloaded to `~/.local/share/gately/unslop`.

The `gately` command never connects to the internet. On the git route, your AI does downloads and updates.

## Honest limits

- The gately app checks GitHub for a new version once a day. That is the only time gately goes online by itself.
- An AI with full access to your files could forge gately's records, change installed packages or ignored files so a
  check passes, run gately's own code to approve, or stand in for the gately app by writing to `~/.gately`. A record
  that says `"via": "app"` cannot tell the real app from a stand-in. `gately check` shows some of this.
- Your AI can open an approval at any time. Read gately's window before you click.
- An AI with computer use or Claude in Chrome turned on could click that window. gately tells it never to.
- Setup is Mac only for now. On Windows and Linux (early), other programs could press gately's window, and an AI
  could answer its Terminal code.

## Update

The gately app looks for a new version once a day. Its menu then shows an Install button, and nothing installs
until you click it. On the git route, ask your AI to "update gately". It runs
`git -C ~/.local/share/gately/app pull`, then `gately setup`, and updates unslop if you have it. Your runs and
taste stay.

## Remove gately

**First, only if you use the app.** Click the gately icon in the menu bar. Untick Open at login, then choose
Quit. Then move `gately.app` from Applications to the Bin. If you used the git route, there is no app: skip this
part only, and do the next one.

**Then, on either route,** remove what setup made. Ask your AI, or do it yourself:

```bash
rm -rf ~/.local/share/gately ~/.local/bin/gately ~/.agents/skills/gately ~/.claude/skills/gately
rm -f ~/Library/LaunchAgents/gately.plist
rm -rf ~/gately-practice
```

Then delete the line ending `# added by gately setup` from `~/.zprofile`. With Codex, also remove gately's three
folders from `writable_roots` under `[sandbox_workspace_write]` in `~/.codex/config.toml` (and the section, if
nothing else is left in it). To remove your runs and taste too:
`rm -rf ~/.gately`. If you added the Awwwards MCP: `claude mcp remove awwwards` (or `codex mcp remove awwwards`). If you added unslop:
`claude plugin uninstall unslop@heydamir` (or, for Codex, `rm -rf ~/.agents/skills/unslop`).

## Licence

gately is under the MIT licence: see `LICENSE`. The font it bundles (Manrope) is under the
SIL Open Font License: see `gately/data/fonts/`. unslop is by Damir Sokolovsky, https://github.com/heydamir/unslop,
under CC BY 4.0. gately does not include it: setup installs it from his repository.
