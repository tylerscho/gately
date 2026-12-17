# Make gately yours

gately works well without any settings. If you like to tinker, everything here can be changed. Ask your AI to make
the change. The commands below are for the Terminal, if you like to run them yourself.

## Your taste

Run `gately taste` to open the "Your taste" page.

- **Where you started:** gately's default, or a plain start. Starting again from another one replaces your rules and
  your "reads as AI-made" list, and keeps your likes, dislikes and sites.
- **Reads as AI-made to me:** looks your AI should avoid.
- **What I like, what I never want, sites I admire:** principles, not a fixed look.
- **How strict the design check is:** each rule can fail the work, only warn, or be off.

## Workflows

A workflow is the list of steps a run goes through. gately has several built in. To add your own, put a JSON file in
`.gately/workflows/` in a project (that project only) or in `~/.gately/workflows/` (every project). A workflow can
order steps but can never name a command.

## Lessons

A lesson is a rule every future brief includes, such as "Run the tests before review". Add one with
`gately lesson add "your rule" --area App`.

## Named checks

A named check is a command you approve once, so small runs can use it: `gately checks add tests -- npm test`.
gately only ever runs commands you approved.
