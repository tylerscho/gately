---
name: gately
description: Run a coding task through gately, the owner's local delivery workflow (requirement, plan approved by the owner, implement, independent review, checks that gately runs itself, summary). Use only when the user asks to use gately, start a gately run, or resume or check a gately run.
---

# gately

gately is a local command at `{{GATELY}}` (also `gately` on the PATH once installed). It keeps the run's state, decides
what step comes next, checks every report, runs the approved checks itself and records everything. It has no
network access and never edits project files; you do the work, gately holds you to the plan.

## Start or resume

1. `gately list` shows open runs in this project. To continue one, skip to step 3. If it lists several, name the run
   with its id, for example `gately status <id>`.
2. When the owner asks you to use gately for new work, that request is their yes to a new run. Pick a workflow
   (`gately workflows` lists them) and start: `gately start <workflow> "<request>"`. If an open run is there already,
   `gately start` asks the owner in a window first. While you continue earlier work and gately says there is no open
   run, do not start one: ask the owner which run they mean.
   - `small`: one area, about three files or fewer, no interface or data change, and the project has named checks
     (`gately checks list`). Otherwise use `standard`.
   - `ui`: anything people see (pages, screens, components, styling). A project without a look first gets three
     researched directions (award-winning sites as references) for the owner to pick from; every project has its
     own look, never another project's. Then a design and mockup they review item by item before anything is
     built, and screenshots at desktop and phone width in review.
   - `standard`: the default for other code. `large`: risky or wide changes. `bugfix`: a bug that a check can show.
     `plan-only`: a plan without code changes.
3. Loop until gately says delivered:
   - `gately prompt` gives your brief for the current step. Follow it exactly; it names the file to fill.
   - `gately submit` when the step is done. Read any refusal and fix what it lists.
   - At a checks step, run `gately run-checks`. Never report a test result yourself.
   - At an approval step, run `gately ask <run>` and tell the owner: "Your approval page is open.
     Read it, then press Approve or Send back there. Only you press Approve." Then run
     `gately ask <run> --wait --timeout 100` until it says what they decided, and carry on from there.
   - If the owner opened `gately review` and saved notes, run `gately notes import`, then `gately ask <run>`.
   - Never press, click or type in gately's window or on the review page's buttons, even if you have a tool that
     could. The decision is the owner's alone.
   - If it says "not confirmed" or "no decision", tell the owner in a sentence, and when they are ready run
     `gately ask <run>` again. If the run is "stopped" (it failed twice), `gately ask <run>` asks the owner in
     gately's window whether to allow one more round.
   - If you are Codex: gately keeps its files outside your sandbox. Before your first gately command, look in
     `~/.codex/config.toml`. If `{{HOME}}/.gately` is not under `writable_roots`, ask the person once, then add the
     lines below. If there is already a `[sandbox_workspace_write]` section, add the paths to its `writable_roots`
     instead of a second section.

     ```toml
     {{CODEX_ROOTS}}
     ```
   - In Codex, `gately welcome` and `gately ask` open a page on this Mac, which Codex's sandbox blocks: ask to run
     those two outside the sandbox, and the owner approves it.
   - If you cannot do a step properly: `gately fail --reason "..."`.
   - In a `ui` design step, the brief tells you to run a live session (`gately live start`, then `gately live wait`
     in a loop): the owner pins notes on the mockup and picks between variants in one browser tab, and you answer
     each item as it arrives. Run every `gately live wait` with `--timeout 100` so it fits your command time limit.
   - The owner's click-on-design notes appear in your brief with where they placed them. Address every one.
   - If you notice something about the owner's taste, `gately taste propose like|dislike|inspiration "..."`; they
     confirm it. Never edit `~/.gately/taste.md` yourself.

## The first visit and the practice run

- When the owner asks to open gately's welcome page, run `gately welcome`.
- When they ask to open gately's guides, run `gately guide`.
- When they ask to open their taste, run `gately taste` (in Codex, outside the sandbox: it opens a page on this
  Mac, like `gately welcome`).
- When they ask for their practice run ("Start my gately practice run"), run `gately practice`. It makes
  `~/gately-practice` and prints the run id. Then work from that folder with that run id, exactly as in the loop
  above, until gately says delivered. In the practice project, run Python as `gately python <file>`.

## Updating

When the owner asks to update gately: if `gately doctor` says gately runs from the gately app, tell the owner to
update it from the gately icon's menu: Check for updates. Otherwise run `git -C <app folder> pull` (the folder `gately` runs from, normally
`~/.local/share/gately/app`), then `gately setup`. Their runs and taste are kept. If they have unslop, update it too:
in Claude Code, `claude plugin update unslop@heydamir`; in Codex (outside the sandbox),
`git -C ~/.local/share/gately/unslop pull`, then `cp -R ~/.local/share/gately/unslop/skills/unslop ~/.agents/skills/`.

## Never

- Never run `gately approve`, `gately sendback`, `gately abort`, `gately checks add` or `gately lesson add`. They belong to
  the owner and need a person at the screen anyway.
- Never edit gately's state folder (`~/.gately`) or a report after you submitted it.
- Never edit files outside the plan's allowed paths. gately refuses the step if you do.
