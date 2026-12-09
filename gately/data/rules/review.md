# Review format
Under `## Findings`, one line per finding: `- [major] src/app.py:42 - the total ignores refunds; subtract them before rounding`.
Severities: blocker, major (must fix before shipping), minor, note. Write `- none` when there are none.
Under `## Verdict`, start with `pass` or `fail`. Any blocker or major finding fails the review whatever the verdict says.
