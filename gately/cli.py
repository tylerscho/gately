"""gately command line."""
import argparse
import difflib
import json
import subprocess
import sys
import threading
from pathlib import Path

from . import VERSION, GatelyError, app, dashboard, install, lessons, notes, prompts, system, taste, workflows
from .engine import Engine
from .store import Project, home


def _engine_for(run_id):
    """Find a run by id in any project, so the owner can approve from any folder."""
    if run_id:
        if Project().runs_dir.joinpath(run_id, "state.json").is_file():
            return Engine()
        for state_path in (home() / "projects").glob(f"*/runs/{run_id}/state.json"):
            try:
                worktree = Path(json.loads(state_path.read_text(encoding="utf-8"))["worktree"])
            except (OSError, ValueError, KeyError, TypeError):
                continue  # damaged: it can be closed from its own project's folder
            if worktree.is_dir():
                return Engine(worktree)
    return Engine()


def _status_text(engine, state):
    steps = state["workflow"]["steps"]
    i = state["index"]
    line = []
    for n, s in enumerate(steps):
        st = state["steps"][s["id"]]["status"]
        line.append(f"{s['id']} {st}" if st != "pending" else s["id"])
    out = [f"Run {state['id']} ({state['workflow']['name']}) in {state['project_name']}: {state['status']}",
           f"Request: {state['request']}"]
    if state["status"] not in ("delivered", "aborted") and 0 <= i < len(steps):
        s = steps[i]
        out.append(f"Step {i + 1} of {len(steps)}: {s['id']} ({s['type']}{', ' + s['role'] if s.get('role') else ''})")
    out.append("Steps: " + " · ".join(line))
    if state.get("candidate"):
        out.append(f"Change: {len(state['candidate']['paths'])} file(s)")
    if state.get("checks"):
        last = {}
        for r in state["checks"]:
            last[r["id"]] = r
        out.append("Checks: " + ", ".join(f"{k} {v['status']}" for k, v in last.items()))
    out.append("Next: " + engine.next_action(state))
    return "\n".join(out)


def build_parser():
    p = argparse.ArgumentParser(prog="gately", description="Local, offline delivery workflow for coding assistants.")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="<command>")
    s = sub.add_parser("start", help="start a run")
    s.add_argument("workflow")
    s.add_argument("request")
    s.add_argument("--area", help="lesson section to load, for example App or Website")
    for name, text in (("prompt", "brief for the current step"), ("submit", "finish the current step"),
                       ("run-checks", "run the current step's checks"), ("approve", "owner: approve (a dialog asks)"),
                       ("abort", "owner: stop the run"), ("check", "verify the run's evidence"),
                       ("status", "where a run stands")):
        c = sub.add_parser(name, help=text)
        c.add_argument("run", nargs="?")
        if name == "submit":
            c.add_argument("--reviewer", help="who reviewed (recorded as reported)")
        if name == "status":
            c.add_argument("--json", action="store_true")
    for name, text in (("fail", "assistant: the current step is blocked"), ("skip", "assistant: skip an optional step"),
                       ("escalate", "assistant: turn a small run into a standard one")):
        c = sub.add_parser(name, help=text)
        c.add_argument("run", nargs="?")
        c.add_argument("--reason", required=True)
    c = sub.add_parser("sendback", help="owner: send a run back to a step")
    c.add_argument("run", nargs="?", help="the run's id (when the project has one open run, it can be left out)")
    c.add_argument("step")
    c.add_argument("--reason", required=True)
    c = sub.add_parser("fork", help="owner: carry a picked-look run on in another clone with a different look")
    c.add_argument("run")
    c.add_argument("--pick", required=True, help="the direction letter, for example B")
    c.add_argument("--into", required=True, help="another clone of this project (git clone)")
    c = sub.add_parser("list", help="runs in this project")
    c.add_argument("--all", action="store_true", help="every project")
    sub.add_parser("workflows", help="list workflows")
    c = sub.add_parser("checks", help="named project checks")
    cs = c.add_subparsers(dest="action", required=True)
    cs.add_parser("list")
    a = cs.add_parser("add", help="owner: approve a command, e.g. gately checks add unit -- npm test")
    a.add_argument("id")
    a.add_argument("argv", nargs=argparse.REMAINDER)
    r = cs.add_parser("remove")
    r.add_argument("id")
    c = sub.add_parser("lesson", help="lessons every prompt includes")
    ls = c.add_subparsers(dest="action", required=True)
    ls.add_parser("list")
    a = ls.add_parser("add", help="owner: add a lesson")
    a.add_argument("text")
    a.add_argument("--area", default="General")
    a.add_argument("--everywhere", action="store_true", help="for all projects")
    r = ls.add_parser("remove")
    r.add_argument("number", type=int)
    r.add_argument("--area", default="General")
    r.add_argument("--everywhere", action="store_true")
    c = sub.add_parser("feedback", help="note a correction (kept raw, not loaded into prompts)")
    c.add_argument("text")
    c.add_argument("--area")
    c.add_argument("--run")
    c = sub.add_parser("ui", help="open gately's page: what is running, what gately caught, your taste")
    c.add_argument("--no-open", action="store_true")
    c = sub.add_parser("dashboard", help="write gately's page (same as ui --no-open)")
    c.add_argument("--open", action="store_true")
    c = sub.add_parser("live", help="live design with the owner in one browser tab (this Mac only)")
    lv = c.add_subparsers(dest="action", required=True)
    a = lv.add_parser("start", help="start the live page and open it for the owner")
    a.add_argument("run", nargs="?")
    a = lv.add_parser("wait", help="wait for the owner's notes, picks or done")
    a.add_argument("run", nargs="?")
    a.add_argument("--timeout", type=int, default=300)
    a = lv.add_parser("publish", help="show variants: gately live publish --round 1 --variant a 'label' --variant b ...")
    a.add_argument("run", nargs="?")
    a.add_argument("--round", type=int, required=True)
    a.add_argument("--variant", nargs=2, action="append", metavar=("KEY", "LABEL"), required=True)
    a.add_argument("--say")
    a = lv.add_parser("say", help="post a message on the live page")
    a.add_argument("text")
    a.add_argument("run", nargs="?")
    a.add_argument("--done", nargs="*", default=[])
    a = lv.add_parser("stop")
    a.add_argument("run", nargs="?")
    a = lv.add_parser("_serve")
    a.add_argument("--run-dir", required=True)
    a.add_argument("--token", required=True)
    a = lv.add_parser("_welcome")
    a.add_argument("--token", required=True)
    sub.add_parser("practice", help="make the practice project and start the practice run")
    sub.add_parser("guide", help="open gately's short guides")
    c = sub.add_parser("ask", help="assistant: open the approval for the owner in the browser (the owner decides)")
    c.add_argument("run", nargs="?")
    c.add_argument("--wait", action="store_true", help="wait for the owner's decision")
    c.add_argument("--timeout", type=int, default=100)
    c = sub.add_parser("_ask", help=argparse.SUPPRESS)
    c.add_argument("--run", required=True)
    c = sub.add_parser("welcome", help="open the first visit: a few questions, a practice run, then your own project")
    c.add_argument("action", nargs="?", choices=("stop",))
    c = sub.add_parser("review", help="open the click-to-comment page for a run's design")
    c.add_argument("run", nargs="?")
    c = sub.add_parser("notes", help="review notes clicked onto a design")
    ns = c.add_subparsers(dest="action", required=True)
    a = ns.add_parser("list")
    a.add_argument("run", nargs="?")
    a = ns.add_parser("import", help="read notes saved from the review page (Downloads)")
    a.add_argument("run", nargs="?")
    a.add_argument("--file")
    c = sub.add_parser("taste", help="your design taste: opens the Your taste page (or list, add, propose, remove)")
    ts = c.add_subparsers(dest="action")
    ts.add_parser("list")
    a = ts.add_parser("add", help="owner: add a like, dislike or inspiration")
    a.add_argument("kind", choices=("like", "dislike", "inspiration"))
    a.add_argument("text")
    a.add_argument("--ref", help="a link or file it came from")
    a = ts.add_parser("propose", help="assistant: suggest an entry for the owner to confirm")
    a.add_argument("kind", choices=("like", "dislike", "inspiration"))
    a.add_argument("text")
    a.add_argument("--run")
    for name in ("confirm", "drop"):
        a = ts.add_parser(name, help=f"owner: {name} proposed entries by number")
        a.add_argument("numbers", nargs="+", type=int)
    a = ts.add_parser("remove", help="owner: remove a confirmed entry")
    a.add_argument("kind", choices=("like", "dislike", "inspiration"))
    a.add_argument("number", type=int)
    sub.add_parser("doctor", help="check the setup")
    c = sub.add_parser("setup", help="set gately up on this Mac and open the welcome page (run by your AI)")
    c.add_argument("--app", action="store_true", help="used by the gately app")
    c = sub.add_parser("app", help=argparse.SUPPRESS)
    a = c.add_subparsers(dest="action", required=True)
    a.add_parser("watch")
    a.add_parser("page").add_argument("name")
    c = sub.add_parser("install", help="install the skill for Codex and Claude Code")
    c.add_argument("--dry-run", action="store_true")
    sub.add_parser("version", help="show gately's version")
    sub.add_parser("python", help="run Python with gately's own Python, for example: gately python build.py")
    sub._choices_actions[:] = [a for a in sub._choices_actions if a.help != argparse.SUPPRESS]  # Python 3.9 lists them
    return p


COMMANDS = {action: None for action in build_parser()._subparsers._group_actions[0].choices}


def _live(engine, args):
    from . import live
    if args.action == "_serve":
        live.serve(args.run_dir, args.token)
        return 0
    if args.action == "start":
        run_, link = engine.live_start(args.run)
        print(f"Live design is open for the owner: {link}\n"
              f"Now loop: `gately live wait {run_.id}` -> act on each item -> repeat, until the owner marks it DONE.")
        return 0
    if args.action == "wait":
        items = engine.live_wait(args.run, args.timeout)
        if not items:
            print("no feedback yet; run `gately live wait` again (the owner may still be looking)")
            return 3
        print("\n".join(live.describe(i) for i in items))
        print("Next: for a note that WANTS 3 OPTIONS, write live/round-N/a.html, b.html, c.html (the mockup with the change "
              "made three different ways) and `gately live publish`; otherwise edit mockup.html and `gately live say "
              "'what you changed' --done <id>`. For a PICK, apply it to mockup.html and say so. For DONE, finish the step.")
        return 0
    if args.action == "publish":
        variants = engine.live_publish(args.run, args.round, [(k, v) for k, v in args.variant], args.say)
        print(f"published round {args.round}: " + ", ".join(v["key"] for v in variants))
        return 0
    if args.action == "say":
        engine.live_say(args.run, args.text, args.done)
        print("posted")
        return 0
    print("stopped" if engine.live_stop(args.run) else "no live session was running")
    return 0


def _welcome(args):
    from . import live
    if args.action == "stop":
        print("stopped" if live.stop_welcome() else "the welcome page was not running")
        return 0
    link = live.welcome_url(live.start_welcome())
    system.open_page(link)
    print(f"The welcome page is open: {link}")
    return 0


def _taste(args):
    if args.action is None:
        from . import live
        link = live.welcome_url(live.start_welcome()) + "taste"
        system.open_page(link)
        print(f"Your taste is open: {link}")
        return 0
    engine = Engine()
    if args.action == "list":
        data = taste.load()
        for name in taste.SECTIONS:
            print(f"{name}:")
            for n, e in enumerate(data[name], 1):
                print(f"  {n}. {(e.get('kind') + ': ') if name == 'Proposed' and e.get('kind') else ''}{e['text']}")
        print(f"(file: {taste.path()})")
        return 0
    if args.action == "propose":
        added = taste.add(args.kind, args.text, source=f"proposed{' in run ' + args.run if args.run else ''}", proposed=True)
        print("proposed; the owner confirms it with `gately taste confirm <n>`" if added else "already known")
        return 0
    if args.action == "add":
        answer, _ = engine._ask(f"Add this {args.kind} to your design taste?", args.text + (f"\nRef: {args.ref}" if args.ref else ""),
                                confirm_label="Add to my taste")
        if answer != "approve":
            print("not added")
            return 0
        print("added" if taste.add(args.kind, args.text, ref=args.ref) else "already known")
        return 0
    if args.action in ("confirm", "drop"):
        pending = taste.proposed()
        chosen = [pending[n - 1]["text"] for n in args.numbers if 1 <= n <= len(pending)]
        answer, _ = engine._ask(f"{'Confirm' if args.action == 'confirm' else 'Drop'} these taste entries?",
                                "\n".join(f"- {c}" for c in chosen) or "(none)",
                                confirm_label="Keep them" if args.action == "confirm" else "Drop them")
        if answer != "approve":
            print("nothing changed")
            return 0
        moved = taste.confirm(args.numbers, drop=args.action == "drop")
        print(f"{len(moved)} entr{'y' if len(moved) == 1 else 'ies'} {'confirmed' if args.action == 'confirm' else 'dropped'}")
        return 0
    answer, _ = engine._ask("Remove this taste entry?", f"{args.kind} number {args.number}", confirm_label="Remove")
    if answer == "approve":
        print("removed: " + taste.remove(args.kind, args.number)["text"])
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # a Windows pipe writes cp1252, and -I ignores PYTHONIOENCODING
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["python"]:  # before argparse, so options such as -c reach Python unchanged
        return subprocess.run([sys.executable, "-X", f"pycache_prefix={home() / 'pycache'}", *argv[1:]]).returncode
    parser = build_parser()
    if argv and not argv[0].startswith("-") and argv[0] not in COMMANDS:
        close = difflib.get_close_matches(argv[0], [c for c in COMMANDS if not c.startswith("_") and c != "app"], n=1)
        print(f"gately: there is no command {argv[0]!r}." + (f" Did you mean gately {close[0]}?" if close else "") +
              " Type gately --help to see the commands.", file=sys.stderr)
        return 2
    args = parser.parse_args(argv)
    try:
        return run(args)
    except GatelyError as error:
        print(f"gately: {error}", file=sys.stderr)
        return 1


def run(args):
    cmd = args.cmd
    if cmd == "version":
        print(f"gately {VERSION}")
        return 0
    if cmd == "doctor":
        problems = install.doctor()
        print("\n".join(problems) if problems else "gately looks fine")
        return 1 if any(p.startswith("problem") for p in problems) else 0
    if cmd == "app" and args.action == "page":
        print(json.dumps({"url": app.page(args.name)}))
        return 0
    if cmd == "app":
        stop = threading.Event()  # the app starts this with a pipe; its end means the app is gone
        threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()
        app.watch(stop=stop)
        return 0
    if cmd == "setup" and args.app:
        print(json.dumps(install.setup_app(sys.stdin.read())))
        return 0
    if cmd == "setup":
        print(install.setup())
        return 0
    if cmd == "install":
        print(install.install(dry_run=args.dry_run))
        return 0
    if cmd in ("dashboard", "ui"):
        path = dashboard.write()
        print(path)
        wants = args.open if cmd == "dashboard" else not args.no_open
        if wants:
            system.open_page(str(path))
        return 0
    if cmd == "taste":
        return _taste(args)
    if cmd == "welcome":
        return _welcome(args)
    if cmd == "guide":
        from . import guides
        path = guides.write()
        print(path)
        system.open_page(str(path))
        return 0
    if cmd == "practice":
        from . import practice
        _, text = practice.start()
        print(text)
        return 0
    if cmd == "live" and args.action == "_welcome":
        from . import live
        live.serve_welcome(args.token)
        return 0
    if cmd in ("approve", "abort", "sendback"):
        engine = _engine_for(args.run)
    else:
        engine = Engine()
    if cmd == "ask":
        if args.wait:
            outcome, text = engine.ask_wait(args.run, args.timeout)
            print(f"{outcome}: {text}" if text else outcome)
            return 3 if outcome == "waiting" else 0
        _, text = engine.ask(args.run)
        print(text)
        return 0
    if cmd == "_ask":
        engine._ask_child(args.run)
        return 0
    if cmd == "start":
        run_ = engine.start(args.workflow, args.request, args.area)
        print(f"Started run {run_.id}.\n" + _status_text(engine, run_.state))
        return 0
    if cmd == "prompt":
        status = engine.status(args.run)
        print(prompts.build(engine, status))
        return 0
    if cmd == "status":
        status = engine.status(args.run)
        print(json.dumps(status.state, indent=2) if args.json else _status_text(engine, status.state))
        return 0
    if cmd == "list":
        rows = []
        if args.all:
            damaged = []
            rows = dashboard.collect(damaged)
            rows += [{"id": rid, "status": "damaged", "workflow": {"name": "-"}, "project_name": project,
                      "request": f"gately cannot read this run; the owner can close it: gately abort {rid}"}
                     for project, rid in damaged]
        else:
            rows = engine.runs()
        for s in rows:
            print(f"{s['id']:<40} {s['status']:<10} {s['workflow']['name']:<10} {s['project_name']:<16} {s['request'][:60]}")
        if not rows:
            print("no runs")
        return 0
    if cmd == "workflows":
        for name, (origin, path) in sorted(workflows.sources(engine.project.root).items()):
            wf = workflows.load(name, engine.project.root)
            print(f"{name} ({origin}): {wf['description']}\n  " + " > ".join(s["id"] for s in wf["steps"]))
        return 0
    if cmd == "check":
        run_, problems = engine.check(args.run)
        print(f"Run {run_.id}: " + ("no problems found" if not problems else "problems:\n- " + "\n- ".join(problems)))
        return 1 if problems else 0
    if cmd == "checks":
        if args.action == "list":
            data = engine._approved_checks()
            print("\n".join(f"{k}: {' '.join(v['argv'])} (approved {v['approved_at'][:10]})" for k, v in sorted(data.items()))
                  or "no named checks; the owner adds one with: gately checks add <name> -- <command>")
        elif args.action == "add":
            argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
            print(engine.add_check(args.id, argv))
        else:
            print(engine.remove_check(args.id))
        return 0
    if cmd == "lesson":
        if args.action == "list":
            print(lessons.gather(engine.project, None) or "no lessons yet")
            for label, path in lessons.files(engine.project):
                print(f"({label}: {path}{'' if path.is_file() else ', none'})")
        elif args.action == "add":
            print(engine.add_lesson(args.text, args.area, args.everywhere))
        else:
            answer, _ = engine._ask("Remove this lesson?", f"Lesson {args.number} in {args.area}", confirm_label="Remove")
            if answer == "approve":
                print("removed: " + lessons.remove(engine.project, args.number, args.area, args.everywhere))
            else:
                print("not removed")
        return 0
    if cmd == "live":
        return _live(engine, args)
    if cmd == "review":
        print(engine.review(args.run))
        return 0
    if cmd == "notes":
        if args.action == "list":
            status = engine.status(args.run)
            found = notes.open_notes(status)
            print("\n".join(f"{i}. {notes.describe(n)}" for i, n in enumerate(found, 1)) or "no open notes")
        else:
            run_, imported, learned = engine.import_notes(args.run, args.file)
            print(f"read {len(imported)} note(s) into run {run_.id}" + (f"; {len(learned)} added to your taste" if learned else ""))
        return 0
    if cmd == "feedback":
        engine.project.ensure()
        print(f"noted in {lessons.feedback(engine.project, args.text, args.area, args.run)}")
        return 0
    if cmd == "run-checks":
        run_, results, outcome = engine.run_checks(args.run)
        for r in results:
            cut = f"(only the start and the end of its output were kept: {r['output_bytes']:,} bytes)" if r.get("output_cut") else ""
            print(f"{r['id']}: {r['status']} (exit {r['exit']}, {r['seconds']} s) {r.get('note', '')} {cut}".rstrip())
        print(f"{outcome}\n" + _status_text(engine, run_.state).split("\n")[-1])
        return 0 if all(r["status"] == "pass" or not r["required"] for r in results) else 1
    if cmd == "fork":
        forked, outcome = engine.fork(args.run, args.pick, args.into)
        print(outcome)
        if forked is not None:
            print(f"Next: assistant: in {forked.project.root}, read `gately prompt {forked.id}`, do step 'design', "
                  f"then `gately submit {forked.id}`")
        return 0
    handlers = {
        "submit": lambda: engine.submit(args.run, args.reviewer),
        "fail": lambda: engine.fail(args.run, args.reason),
        "skip": lambda: engine.skip(args.run, args.reason),
        "escalate": lambda: engine.escalate(args.run, args.reason),
        "approve": lambda: engine.approve(args.run),
        "sendback": lambda: engine.sendback(args.run, args.step, args.reason),
        "abort": lambda: engine.abort(args.run),
    }
    run_, outcome = handlers[cmd]()
    print(outcome + ("\n" + _status_text(engine, run_.state).split("\n")[-1] if run_.state else ""))
    return 0
