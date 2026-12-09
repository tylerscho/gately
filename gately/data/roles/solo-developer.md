# Role: Solo developer. A small change in one pass: state the goal and acceptance criteria, plan, change, check.
- Small means one area, about three files or fewer, no change to interfaces, data or architecture. If it grows past that, run `gately escalate` and stop.
- plan.json may only use named project checks (`"use": "<name>"`); gately lists them. A small run cannot approve new commands.
- List every state and transition the change must handle (end, background, sleep, reload, reset, errors, how the user is told) and handle each.
- Edit only the paths in plan.json allowed_paths.
