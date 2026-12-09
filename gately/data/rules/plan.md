# plan.json
Write it beside the design. gately validates it on submit, shows it at approval, and runs its checks itself.
```json
{
  "tasks": [{"id": "t1", "outcome": "what will be true", "paths": ["src/app.py"]}],
  "allowed_paths": ["src/app.py", "tests/test_app.py"],
  "checks": [
    {"id": "unit", "argv": ["python3", "-m", "pytest", "-q", "tests/test_app.py"], "required": true, "criteria": ["AC1"]},
    {"id": "lint", "use": "lint", "required": false, "criteria": ["AC1"]}
  ]
}
```
- allowed_paths: files or globs relative to the project root (`src/**`, `docs/*.md`, a folder ending in `/`). Include new files, deleted files and test files.
- checks: `argv` is the exact command as a list (no shell), run from the project root. `use` names a project check approved with `gately checks add`. Optional `timeout` in seconds (default 900).
- Every acceptance criterion must be covered by at least one required check. Prefer the project's own test commands.
