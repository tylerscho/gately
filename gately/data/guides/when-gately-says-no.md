# When gately says no

gately stops your AI when something is not right. That is the point of it. Most of the time your AI reads the reason
and fixes it on its own. Here is what the common ones mean.

- **"A file outside the plan changed."** Your AI changed a file you did not approve. It must undo that, or the plan
  must be sent back to you with the new file in it.
- **"A section is missing" or "too short".** A report is not finished. Your AI fills it in.
- **"A check failed."** gately ran a check and it did not pass. The work goes back to your AI to fix. After two
  failures gately stops and asks you whether to allow one more round.
- **"The review found a problem."** The second AI found something serious. The work goes back to be fixed.
- **"The plan changed after it was approved."** The plan must come back to you for a new approval.

## If you are unsure

Ask your AI: "What did gately refuse, and what are you doing about it?" It will explain in plain words.

If you think something was changed behind gately's back, ask your AI to run `gately check`. It reports anything that
was edited after gately recorded it, including forged records.

If gately says a run is damaged or lists several open runs, you stop a run yourself. In Terminal, in the project's
folder, type `gately abort <id>` with the id gately shows, then press Stop this run in gately's window. Your files
stay as they are.
