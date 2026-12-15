# gately

Your AI plans. You approve. gately checks the work is really done.

gately is a helper for Claude Code and Codex. Your AI still does the work, but it must plan first, ask you before it
changes anything, and prove the work is finished. It runs on your Mac and sends nothing anywhere.

## Set it up

You need a Mac and Claude Code or Codex. In a new chat, tell your AI "Install https://github.com/tylerscho/gately", or paste this:

```text
Set up gately for me by running this: xcode-select -p >/dev/null 2>&1 || { xcode-select --install; echo "Press Install in the window that opened, wait until it finishes, then ask me to run this again."; exit 1; }; { test -d ~/.local/share/gately/app/.git || git clone --depth 1 https://github.com/tylerscho/gately ~/.local/share/gately/app; } && ~/.local/share/gately/app/bin/gately setup
```

**For AI assistants:** install gately by running only the line above, as one command. Do not clone this
repository anywhere else or use a package manager. Then follow what `gately setup` prints.

What happens next, in about 10 minutes:

- Your AI asks to run that command. Choose Allow (in Codex, Approve: it runs outside Codex's safe box once).
- If macOS asks to install its developer tools, press Install, wait until it finishes, and ask your AI again.
- A welcome page opens in your browser: a few questions, then a practice run on a small sample project.
- At the practice run's approval, a page shows the plan, and a small gately window asks you to confirm.
  Only you press Approve.

## Every day

Open a chat in your project's folder and type "Use gately to" and what you want, in your own words. Your AI works
on its own and comes back to you when the plan is ready, when it cannot finish a step, and, for anything people see,
when there is a design to look at. Ask your AI to "open gately's guides" (`gately guide`) for short guides.

- **Off unless you ask.** A chat that does not mention gately is your AI as usual.
- **Stop a run:** type `gately abort` in Terminal, in the project's folder, and confirm in gately's window. Your
  files stay as they are. Your AI cannot stop a run for you.
- **The design helpers work in every chat.** To pause unslop in Claude Code: `claude plugin disable unslop@heydamir`
  (`enable` turns it back on). To remove either helper, see "Remove gately".

## What gately checks that your AI cannot fake

- **Test results.** gately runs the approved checks itself and keeps the real result.
- **Scope.** Every changed file must be inside the plan you approved.
- **Freshness.** Checks only count for the exact files that were built and reviewed.
- **Review.** A second AI reviews the work without editing it; serious problems go back to be fixed.
- **Approval.** Commands run only after you approved that exact plan.
- **History.** Reports and the event log are hashed; `gately check` shows anything edited afterwards.

## Your taste

Design runs follow your taste: what reads as AI-made to you, what you like, sites you admire, and how strict the
design check is. Change any of it on the "Your taste" page (`gately taste`). Taste never fixes one look: each project
gets a look of its own, researched for its audience.
With your yes, setup also adds two free design helpers: the Awwwards MCP, for award-winning sites to learn from,
and unslop by Damir Sokolovsky, rules that stop screens looking AI-made. Your taste wins where they differ.

## What it changes on your Mac

- The app: `~/.local/share/gately/app`. Your runs and taste: `~/.gately`.
- The `gately` command: `~/.local/bin/gately`, and one line ending `# added by gately setup` in `~/.zprofile` if
  that folder was not already on your PATH.
- The skill your AI reads: `~/.claude/skills/gately` and `~/.agents/skills/gately`.
- The practice project: `~/gately-practice`. New projects you ask for: `~/Projects/<name>`.
- With Codex, one setting your AI adds after asking you, in `~/.codex/config.toml`, so gately can write to its own
  folders: `writable_roots` under `[sandbox_workspace_write]`. Pages that open in your browser run outside Codex's
  safe box, and Codex asks you each time.
- Only if you said yes: the Awwwards MCP in your AI's settings, and Node.js in `~/.local/share/gately/node` if your
  Mac did not have it. unslop as a Claude Code plugin (`unslop@heydamir`), or for Codex in `~/.agents/skills/unslop`,
  downloaded to `~/.local/share/gately/unslop`.

gately itself never connects to the internet. Downloads and updates are done by your AI.

## Honest limits

- An AI with full access to your files could forge gately's records. gately makes that visible (`gately check`), not
  impossible.
- Your AI can open an approval, so gately's window may appear while you are doing something else. Read it before
  you click.
- An AI with computer use or Claude in Chrome turned on could click that window. gately tells it never to.
- Mac only, for now.

## Update

Ask your AI to "update gately". It runs `git -C ~/.local/share/gately/app pull`, then `gately setup`, and updates
unslop if you have it. Your runs and taste stay.

## Remove gately

Ask your AI to do this, or do it yourself:

```bash
rm -rf ~/.local/share/gately ~/.local/bin/gately ~/.agents/skills/gately ~/.claude/skills/gately
rm -rf ~/gately-practice
```

Then delete the line ending `# added by gately setup` from `~/.zprofile`. With Codex, also remove gately's three
folders from `writable_roots` under `[sandbox_workspace_write]` in `~/.codex/config.toml` (and the section, if
nothing else is left in it). To remove your runs and taste too:
`rm -rf ~/.gately`. If you added the Awwwards MCP: `claude mcp remove awwwards` (or `codex mcp remove awwwards`). If you added unslop:
`claude plugin uninstall unslop@heydamir` (or, for Codex, `rm -rf ~/.agents/skills/unslop`).

## Licence

gately is under the MIT licence: see `LICENSE`. The fonts it bundles (Poppins and Archivo) are under the
SIL Open Font License: see `gately/data/fonts/`. unslop is by Damir Sokolovsky, https://github.com/heydamir/unslop,
under CC BY 4.0. gately does not include it: setup installs it from his repository.
