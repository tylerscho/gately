# Rules for every step
- Follow the project's own instructions (AGENTS.md, CLAUDE.md) first; they win over these rules where they differ.
- Never run `gately approve`, `gately sendback`, `gately abort`, `gately checks add` or `gately lesson add`: they are for the owner, and they need a person anyway.
- Never edit anything under gately's state folder. Write only the files this step names.
- Do not put secrets, credentials or personal data in any report.
- If you cannot finish the step properly, run `gately fail <run> --reason "<what is blocking>"` rather than submitting something thin.
