"""The brief an assistant gets for the current step: role, rules, handoff, lessons and the exact next commands.

It hands over only what the step needs (criteria, plan, changed files, why it came back) and points at the full
reports instead of pasting them.
"""
from . import artifacts, gitscope, identity, install, lessons, notes, profile, store, taste
from .workflows import DATA, TEMPLATES

BEGINNER = ("## The owner is new to this\nBefore you start this step, tell them in one or two plain sentences what it "
            "does and what they will be asked next. Use plain words, and explain plan, check and review the first time "
            "you use them.")


def _read(kind, name):
    return (DATA / kind / f"{name}.md").read_text(encoding="utf-8").strip()


def build(engine, run):
    state = run.state
    steps = state["workflow"]["steps"]
    index = state["index"]
    step = steps[index]
    rid = run.id
    out = [f"# gately run {rid}: step {index + 1} of {len(steps)}, '{step['id']}' ({step.get('title', '')})", "",
           f"Project: {state['project_name']} at {state['worktree']}",
           f"Request: {state['request']}", ""]
    if state["status"] != "active" or step["type"] != "agent":
        out.append(engine.next_action(state))
        return "\n".join(out)

    marker = store.home() / "helpers-offered"
    if install.from_app() and not marker.exists():
        helpers = install.helper_steps()
        if helpers:
            out += ["# Before this step: gately's design helpers", *helpers, "", "Then carry on with the step below.", ""]
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("offered\n", encoding="utf-8")

    role = _read("roles", step["role"])
    if "files" in state["baseline"]:  # no git here: there is no starting commit to diff against
        role = role.replace("the actual diff (`git diff` against the run's starting commit; gately's prompt lists the "
                            "changed files)", "every changed file in full (this project has no git, so there is no "
                            "diff; gately's prompt lists the changed files)")
    out += [role, ""]
    if step.get("instructions"):
        out += ["Project instructions for this step: " + step["instructions"], ""]
    out += [_read("rules", "core"), ""]
    if step.get("plan"):
        out += [_read("rules", "plan"), ""]
        if not engine._plan_gate_between(run, index):
            out += ["This run has no approval before its checks, so plan.json may only use named project checks.", ""]
        approved = engine._approved_checks()
        if approved:
            out.append("Named project checks you can use:")
            out += [f"- {k}: {' '.join(v['argv'])}" for k, v in sorted(approved.items())]
            out.append("")
    if step.get("review"):
        out += [_read("rules", "review"), ""]
    if "design" in step.get("guides", []):
        out += [_read("rules", "craft"), ""]
        look = identity.get(engine.project)
        if look and step["id"] != "direction":
            out += ["# This project's look (follow it exactly; it belongs to this project alone)", look.strip()[:6000], ""]
        else:
            out += [_read("rules", "identity"),
                    "This project has no look yet." + ("" if step["id"] == "direction" else " The art direction step proposes one.")]
            taken = identity.taken(engine.project)
            if taken:
                out += ["Looks the owner's other projects already use (do not repeat or echo them):"] + [f"- {x}" for x in taken]
            out.append("")
        choice = state.get("look_choice")
        if choice and step["id"] == "design":
            out.append("The owner's pick of look: " + ("; ".join(choice["picked"]) or "none picked outright"))
            if choice.get("notes"):
                out += ["What the owner said about the directions:"] + [f"- {n}" for n in choice["notes"]]
            out.append("")
        if state.get("needs_identity") and step.get("template") == "ui-design":
            out += [f"Also write {run.artifacts / 'identity.md'}: this project's look, from the picked direction and the "
                    "owner's notes, so every later screen follows it. Sections: " + ", ".join(f"'## {s}'" for s in identity.SECTIONS)
                    + ". Summary is one line naming the type, colours and the signature idea.", ""]
        project_design = engine.project.root / ".gately" / "design.md"
        if project_design.is_file():
            out += ["# This project's design notes", project_design.read_text(encoding="utf-8").strip()[:6000], ""]
        out += ["# Taste", "The owner's preferences decide what to avoid and the quality bar. This project's references "
                "and audience decide its look. Never reuse a font, colour or layout from another project because of "
                "these preferences; apply them inside this project's own look."]
        verdicts = taste.verdicts()
        if verdicts:
            out += ["Reads as AI-made to the owner, so avoid:"] + [f"- {v}" for v in verdicts]
        from .designlint import RULE_HELP
        levels = taste.levels()
        for level, heading in (("fail", "gately's design check fails these, so avoid them:"),
                               ("warn", "It warns about these:"), ("off", "Allowed by the owner's taste:")):
            names = [rule for rule, lv in levels.items() if lv == level]
            if names:
                out += [heading] + [f"- {rule}: {RULE_HELP.get(rule, '')}" for rule in names]
        if step["id"] in ("direction", "design"):
            out += ["", f"References: if you have the Awwwards MCP's tools (search_sites, get_site_details and the rest), "
                    "use them first to look at award winners for this project's audience. Save each image you take "
                    f"something from in {run.artifacts / 'references'}/ and credit it in the report's References "
                    "section. If the tools fail or are missing, research by reading sites and write \"references read, "
                    "not seen\"."]
        note = unslop_note(step["id"])
        if note:
            out += ["", note]
        owner = taste.prompt_text()
        if owner:
            out.append(owner)
        out.append("")

    record = state["steps"][step["id"]]
    out.append("## Handoff")
    if record.get("enter_reason"):
        out.append(f"This step came back: {record['enter_reason']}")
    if state.get("criteria"):
        out.append("Acceptance criteria:")
        out += [f"- {k}: {v}" for k, v in state["criteria"].items()]
    if state.get("states") and step["type"] == "agent" and step.get("template") not in ("requirement", "solo"):
        out.append("What happens when (every one must be handled" + (" and checked in the code" if step.get("review") else "") + "):")
        out += [f"- {x}" for x in state["states"]]
    failed = [c for c in (state.get("last_review_states") or []) if c["result"] == "fail"]
    if failed and step.get("implements") and record.get("enter_reason"):
        out.append("States the review found not handled:")
        out += [f"- {c['text']}" for c in failed]
    plan = state.get("plan")
    if plan and not step.get("plan"):
        out.append("Allowed paths (edits elsewhere are refused): " + ", ".join(plan["allowed_paths"]))
        out.append("Planned tasks: " + "; ".join(f"{t.get('id', '-')}: {t['outcome']}" for t in plan["tasks"]))
        out.append("Checks gately will run: " + "; ".join(c["id"] for c in plan["checks"]))
    if gitscope.tracks(state["baseline"]) and any(s.get("implements") for s in steps[:index + 1]):
        changed = gitscope.changed_since(engine.project.root, state["baseline"])
        base = state["baseline"].get("head")
        out.append(f"Files changed since the run began ({len(changed)}): " + (", ".join(changed[:40]) or "none") +
                   (" ..." if len(changed) > 40 else ""))
        if base:
            out.append(f"See the full change with: git diff {base} (plus any new untracked files above)")
    open_notes = notes.open_notes(run)
    if open_notes:
        out.append("The owner's review notes. Make every [change]. A [note] is a comment on something that stays: read it "
                   "and use it where it helps. Say in your report what you did with each:")
        out += [f"- {notes.describe(n)}" for n in open_notes]
    review = state.get("last_review")
    if review and step.get("implements") and record.get("enter_reason"):
        open_ = [f for f in review["findings"] if f["severity"] in ("blocker", "major")]
        if open_:
            out.append("Review findings to fix:")
            out += [f"- [{f['severity']}] {f['path']}:{f['line']} - {f['text']}" for f in open_]
    failed = [r for r in state["checks"][-12:] if r["status"] != "pass"]
    if failed and record.get("enter_reason"):
        out.append("Failed checks (last lines of output):")
        for r in failed[-4:]:
            out.append(f"- {r['id']} exit {r['exit']}: full log {run.dir / r['log']}")
            out += [f"    {line}" for line in r["tail"][-12:]]
    done = [(s["id"], state["steps"][s["id"]].get("report")) for s in steps[:index]
            if state["steps"][s["id"]].get("status") == "done" and state["steps"][s["id"]].get("report")]
    if done:
        out.append("Earlier reports (open one only if the handoff above is not enough):")
        out += [f"- {sid}: {run.artifacts / name}" for sid, name in done]
    out.append("")

    learned = lessons.gather(engine.project, state.get("area"))
    if learned:
        out += ["## Lessons (follow them)", learned, ""]

    report = run.artifacts / record["report"]
    out += ["## Write", f"Fill in {report} (the template is already there; replace every {{{{...}}}})."]
    if step.get("plan"):
        out.append(f"Write the plan to {artifacts.plan_path(run)}.")
    spec = TEMPLATES[step["template"]]
    for name in spec.get("requires_files", []):
        what = "this direction's page" if name.startswith("directions/") else "a mockup of the proposed design"
        out.append(f"Write {run.artifacts / name}: {what}, self-contained (inline CSS and script, fonts bundled or "
                   "embedded, nothing loaded from the internet), with the real content and its main states working. "
                   "The owner reviews it in the browser, item by item, before anything is built.")
    if "mockup.html" in spec.get("requires_files", []):
        out += ["", "## Live design with the owner",
                f"Once mockup.html is written, run `gately live start {rid}`: it opens the mockup on the owner's screen, "
                "where they pin notes and pick options. Then loop:",
                f"- `gately live wait {rid} --timeout 100`. If it says no feedback yet, run it again (up to 6 times, about "
                "10 minutes); if still nothing, the owner is away: finish the step as usual.",
                "- A note that WANTS 3 OPTIONS: copy mockup.html to live/round-N/a.html, b.html and c.html beside it "
                "(N = 1, 2, ...), each with the change made in a genuinely different way, then "
                f"`gately live publish {rid} --round N --variant a \"what is different\" --variant b \"...\" --variant c "
                "\"...\" --say \"one line\"`.",
                f"- Any other note: change mockup.html (the page reloads by itself), then `gately live say \"what you changed\" "
                f"{rid} --done <id>`.",
                f"- A PICK: apply that variant to mockup.html, then `gately live say \"applied\" {rid} --done <id>`.",
                "- A MESSAGE: answer it with `gately live say`.",
                "- DONE: update this report so its design choices match the final mockup, then submit.", ""]
    if spec.get("screenshots_section"):
        need = spec.get("screenshots_min", 0)
        out.append(f"Save screenshots as PNG in {run.artifacts / 'screenshots'}/ at desktop width (1280 px) and "
                   f"phone width (375 px), taken during this step, and list them under '## {spec['screenshots_section']}' "
                   f"as '- desktop: screenshots/<name>.png'." + (" At least two are required." if need >= 2 else ""))
    out += ["", "## Then",
            f"- `gately submit {rid}` when the step is done. gately checks the report"
            + (", the plan" if step.get("plan") else "")
            + (" and that every changed file is inside the plan" if step.get("implements") else "")
            + (" and that no file changed during the review" if step.get("review") else "") + ".",
            f"- `gately fail {rid} --reason \"...\"` if you cannot do it properly."]
    if step.get("optional"):
        out.append(f"- `gately skip {rid} --reason \"...\"` if there is nothing worth recording.")
    if state["workflow"]["name"] == "small" and index == 0:
        out.append(f"- `gately escalate {rid} --reason \"...\"` if the change is bigger than small.")
    if profile.beginner():
        out += ["", BEGINNER]
    return "\n".join(out)


UNSLOP_USE = {
    "direction": "shape each direction with its method: a character, a world, where the colour goes and one signature detail",
    "design": "plan the screens with its passes, in its order",
    "implement": "apply its passes in order to every screen you build: spacing, colour, icons, copy, type, layout, details, "
                 "visuals, motion",
    "review": "use only its list of AI-made signs to check every changed screen, and do not apply its fixes. Report each "
              "sign you find as a finding: [minor], or [major] only when it breaks this project's look or gately's "
              "design check fails it",
}


def unslop_note(step_id):
    """What a design step does with the unslop skill, if the AI has it. Empty for other steps."""
    use = UNSLOP_USE.get(step_id)
    if not use:
        return ""
    return ("unslop: if you have the unslop skill (unslop by Damir Sokolovsky), read its SKILL.md and use it here: "
            f"{use}. Do not stop to propose a direction or ask the owner: gately's look pick and plan approval are "
            "where they steer. The owner's taste and this project's look win where unslop differs. If you do not "
            "have it, carry on without it.")
