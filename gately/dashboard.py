"""gately's UI: one local page that shows what gately is doing, how it works and what it caught.

A static file (no server). It refreshes itself every few seconds while a run is open, keeps open sections and the
scroll position, embeds its own fonts, and its Content Security Policy forbids loading anything from the network.
"""
import base64
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import notes, taste
from . import GatelyError
from .store import atomic_write, home, read_state
from .workflows import DATA

E = html.escape
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; font-src data:; "
       "img-src data: file:")

ICONS = {
    "doc": '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="M10 13h6M10 17h4"/>',
    "compass": '<circle cx="12" cy="12" r="8.5"/><path d="m15.5 8.5-2 5-5 2 2-5z"/>',
    "shield": '<path d="M12 3 5 6v5c0 4.5 3 8 7 10 4-2 7-5.5 7-10V6z"/><path d="m9 12 2 2 4-4"/>',
    "code": '<path d="m9 8-4 4 4 4M15 8l4 4-4 4"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    "flask": '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3"/><path d="M7.5 15h9"/>',
    "bulb": '<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/>',
    "flag": '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
    "image": '<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="m4 17 5-4 4 3 3-2 4 3"/>',
    "bug": '<rect x="7" y="8" width="10" height="12" rx="5"/><path d="M12 8V5M9 5l1.5 2M15 5l-1.5 2M3.5 12H7M17 12h3.5M4 18l3-1.5M20 18l-3-1.5"/>',
    "person": '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c1-3.5 3.8-5.5 7-5.5s6 2 7 5.5"/>',
    "terminal": '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="m7 10 3 2.5L7 15M12.5 15H17"/>',
    "gately": '<path d="M3 9h18l-3 6H6z"/><path d="M12 15v5M9 20h6M12 4v5"/>',
    "fence": '<path d="M4 20V8l2-3 2 3v12M16 20V8l2-3 2 3v12M4 11h16M4 16h16"/>',
    "docx": '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="m10.5 12.5 4 4M14.5 12.5l-4 4"/>',
    "flaskx": '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3"/><path d="m10.5 14 3 3M13.5 14l-3 3"/>',
    "eyex": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><path d="m4 4 16 16"/>',
    "pencil": '<path d="m15 5 4 4L9 19H5v-4z"/><path d="m4 4 16 16"/>',
    "lock": '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3"/>',
    "heart": '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>',
    "thumbdown": '<path d="M7 4h9l3 8-2 2h-4l1 4.5a1.8 1.8 0 0 1-3.3 1.2L7 14z"/><path d="M4 4h3v10H4z"/>',
    "star": '<path d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8L3.5 9.7l5.9-.9z"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5.5A1.5 1.5 0 0 0 14.5 4h-9A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "dot": '<circle cx="12" cy="12" r="4"/>',
}
STEP_ICON = {"requirement": "doc", "design": "compass", "implement": "code", "review": "eye", "test": "flask",
             "knowledge": "bulb", "summary": "flag", "reproduce": "bug", "fix": "code", "solo": "code",
             "confirm-bug": "flask", "look": "image"}
CATCH_TILES = [
    ("scope", "fence", "Edits outside the plan", "Files changed that the approved plan did not allow."),
    ("unfinished", "docx", "Unfinished work sent back", "Reports with gaps, placeholders or missing mockups."),
    ("failed-check", "flaskx", "Failing checks caught", "gately ran the tests itself and they failed."),
    ("review", "eyex", "Review problems sent back", "Serious findings in review returned the work."),
    ("reviewer-edit", "pencil", "Reviewer edits blocked", "A reviewer tried to change code it was reviewing."),
    ("unapproved", "lock", "Unapproved commands blocked", "Commands you had not approved were not run."),
]


def _icon(name, cls="i"):
    return f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true">{ICONS.get(name, ICONS["dot"])}</svg>'


def _fonts():
    out = []
    folder = DATA / "fonts"
    for weight in (400, 500, 600):
        data = base64.b64encode((folder / f"manrope-{weight}-latin.woff2").read_bytes()).decode()
        out.append(f"@font-face{{font-family:'gately-ui';font-weight:{weight};font-display:swap;"
                   f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    return "".join(out)


CSS = """
:root{--bg:#F3F4F7;--card:#FFFFFF;--ink:#121826;--muted:#5D6678;--line:#E3E6EC;--accent:#2F64CC;--accent-soft:#E6EEFC;
--gold:#B07A00;--gold-soft:#FFF4D6;--ok:#22804F;--ok-soft:#E3F4EA;--bad:#C2362D;--bad-soft:#FBE7E5;--shadow:0 1px 2px rgba(18,24,38,.06),0 6px 20px rgba(18,24,38,.06)}
@media (prefers-color-scheme:dark){:root{--bg:#0B1322;--card:#131D31;--ink:#EEF2FA;--muted:#A9B4C8;--line:#22304A;--accent:#6A9BEF;--accent-soft:#1A2B4C;
--gold:#FFC93C;--gold-soft:#3A2F12;--ok:#6FCF97;--ok-soft:#163626;--bad:#F2867D;--bad-soft:#3D1F1D;--shadow:0 1px 2px rgba(0,0,0,.3),0 8px 24px rgba(0,0,0,.25)}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 'gately-ui',-apple-system,"Helvetica Neue",Arial,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1120px;margin:0 auto;padding:28px 16px 72px}
h1,h2,h3,.num{font-family:'gately-ui',sans-serif}h1,.num{letter-spacing:-.01em}
h2{font-size:20px;font-weight:600;margin:40px 0 4px}h2+.lead{margin-top:0}
.lead{color:var(--muted);margin:4px 0 16px;max-width:680px}
.i{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
header{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.mark{width:44px;height:44px;border-radius:14px;background:var(--accent);color:#fff;display:grid;place-items:center;box-shadow:inset 0 -3px 0 rgba(0,0,0,.22)}
.mark .i{width:26px;height:26px}
header h1{font-size:28px;font-weight:600;margin:0;line-height:1.1}header p{margin:2px 0 0;color:var(--muted)}
.live{margin-left:auto;display:flex;align-items:center;gap:8px;color:var(--muted);font-size:13px}
.live b{width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 4px var(--ok-soft)}
.live.off b{background:var(--muted);box-shadow:none}
.card{background:var(--card);border-radius:16px;box-shadow:var(--shadow)}
.now{padding:20px;margin-bottom:14px}
.now-top{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap}
.now h3{font-size:20px;font-weight:600;margin:0;flex:1 1 360px;line-height:1.3}
.meta{color:var(--muted);font-size:13px}
.chip{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;padding:5px 10px;border-radius:999px;white-space:nowrap}
.chip .i{width:15px;height:15px}
.c-you{background:var(--gold-soft);color:var(--gold)}.c-ai{background:var(--accent-soft);color:var(--accent)}
.c-gately{background:var(--ok-soft);color:var(--ok)}.c-bad{background:var(--bad-soft);color:var(--bad)}.c-done{background:var(--ok-soft);color:var(--ok)}
.c-mute{background:var(--line);color:var(--muted)}
.track{display:flex;gap:0;margin:20px 0 6px;overflow-x:auto;padding-bottom:4px}
.node{flex:1 1 0;min-width:84px;display:flex;flex-direction:column;align-items:center;text-align:center;position:relative;font-size:12px;color:var(--muted)}
.node:before{content:"";position:absolute;top:19px;left:-50%;width:100%;height:2px;background:var(--line);z-index:0}
.node:first-child:before{display:none}.node.done:before,.node.active:before,.node.wait:before{background:var(--accent)}
.dot{width:40px;height:40px;border-radius:50%;display:grid;place-items:center;background:var(--card);border:2px solid var(--line);color:var(--muted);position:relative;z-index:1;margin-bottom:6px}
.done .dot{background:var(--accent);border-color:var(--accent);color:#fff}
.active .dot{border-color:var(--accent);color:var(--accent);box-shadow:0 0 0 5px var(--accent-soft)}
.wait .dot{border-color:var(--gold);color:var(--gold);box-shadow:0 0 0 5px var(--gold-soft)}
.fail .dot{border-color:var(--bad);color:var(--bad);box-shadow:0 0 0 5px var(--bad-soft)}
.skip .dot{border-style:dashed}
.node.active,.node.wait,.node.fail{color:var(--ink);font-weight:600}
.next{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-top:14px;padding:14px 16px;border-radius:14px;background:var(--accent-soft)}
.next.you{background:var(--gold-soft)}.next.bad{background:var(--bad-soft)}
.next p{margin:0;flex:1 1 300px;font-weight:500}
.cmd{display:inline-flex;align-items:center;gap:10px;background:var(--card);border-radius:12px;padding:8px 8px 8px 14px;font-size:14px;font-weight:500;box-shadow:inset 0 -2px 0 var(--line)}
.copy{border:0;background:var(--accent);color:#fff;border-radius:10px;height:34px;padding:0 12px;display:inline-flex;align-items:center;gap:6px;font:600 13px 'gately-ui',sans-serif;cursor:pointer;box-shadow:inset 0 -3px 0 rgba(0,0,0,.22)}
.copy:active{transform:translateY(2px);box-shadow:inset 0 -1px 0 rgba(0,0,0,.22)}.copy:focus-visible{outline:3px solid var(--accent-soft);outline-offset:2px}
.copy .i{width:16px;height:16px}
.feed{list-style:none;margin:16px 0 0;padding:0;display:grid;gap:6px}
.feed li{display:flex;gap:12px;font-size:14px}.feed time{color:var(--muted);width:46px;flex:none}
.feed .k{color:var(--bad)}.feed .y{color:var(--gold)}
.empty{padding:22px;color:var(--muted);display:flex;gap:12px;align-items:center}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);grid-auto-rows:1fr;gap:14px}
.tile{padding:18px;display:flex;flex-direction:column;gap:6px}
.tile .top{display:flex;align-items:center;justify-content:space-between}
.tile .num{font-size:34px;font-weight:600;line-height:1}.tile .num.zero{color:var(--muted)}
.tile .ic{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent)}
.tile b{font-weight:600}.tile span{color:var(--muted);font-size:13px}
.flow{display:grid;grid-template-columns:repeat(4,1fr);grid-auto-rows:1fr;gap:14px}
.stage{padding:16px;display:flex;flex-direction:column;gap:8px}
.stage .h{display:flex;align-items:center;gap:10px;font-weight:600}
.stage .n{width:26px;height:26px;border-radius:50%;background:var(--accent-soft);color:var(--accent);display:grid;place-items:center;font-size:12px;font-weight:600;flex:none}
.stage p{margin:0;color:var(--muted);font-size:13px}
.who{display:flex;gap:16px;flex-wrap:wrap;margin:0 0 16px;font-size:14px;color:var(--muted)}
.who span{display:inline-flex;align-items:center;gap:8px}
.taste{display:grid;grid-template-columns:repeat(3,1fr);grid-auto-rows:1fr;gap:14px}
.taste .card{padding:16px}.taste h3{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:600;margin:0 0 8px}
.taste ul{margin:0;padding-left:18px;font-size:14px}.taste li{margin:3px 0}.taste .meta{margin:0}
.pending{margin-top:14px;padding:14px 16px}
details.run{margin-bottom:10px}
details.run>summary{list-style:none;cursor:pointer;padding:16px 18px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
details.run>summary::-webkit-details-marker{display:none}
details.run>summary:focus-visible{outline:3px solid var(--accent);outline-offset:2px;border-radius:16px}
.rq{flex:1 1 320px;font-weight:600}.body{padding:0 18px 18px}
table{width:100%;border-collapse:collapse;font-size:14px;margin:12px 0}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:12px}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}
.shots{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;margin:12px 0}
.shots figure{margin:0;background:var(--bg);border-radius:12px;padding:8px;aspect-ratio:4/3;display:flex;flex-direction:column}
.shots img{width:100%;flex:1;min-height:0;object-fit:contain;border-radius:8px}.shots figcaption{font-size:12px;color:var(--muted);padding-top:6px}
.links{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}.links a{color:var(--accent);font-weight:500;font-size:14px;text-decoration:none}
.links a:hover{text-decoration:underline}
footer{margin-top:48px;color:var(--muted);font-size:13px;display:flex;gap:8px;align-items:center}
@media (max-width:900px){.tiles,.taste{grid-template-columns:repeat(2,1fr)}.flow{grid-template-columns:repeat(2,1fr)}}
@media (max-width:560px){.tiles,.taste,.flow{grid-template-columns:1fr}.live{margin-left:0}main{padding:20px 16px 56px}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
"""

SCRIPT = """
(function(){var KEY='gately-ui-state';
try{var s=JSON.parse(sessionStorage.getItem(KEY)||'{}');(s.open||[]).forEach(function(id){var d=document.getElementById(id);if(d)d.open=true});if(s.y)scrollTo(0,s.y)}catch(e){}
function save(){try{sessionStorage.setItem(KEY,JSON.stringify({y:scrollY,open:[].map.call(document.querySelectorAll('details[open]'),function(d){return d.id})}))}catch(e){}}
document.querySelectorAll('.copy').forEach(function(b){b.addEventListener('click',function(){var t=b.getAttribute('data-copy');navigator.clipboard.writeText(t).then(function(){var o=b.lastChild.textContent;b.lastChild.textContent='Copied';setTimeout(function(){b.lastChild.textContent=o},1500)})})});
if(document.body.dataset.live==='1'){setInterval(function(){save();location.reload()},4000)}
addEventListener('beforeunload',save);
})();
"""

FLOW = [
    ("doc", "Requirement", "ai", "The assistant pins down the goal and numbered acceptance criteria.",
     "gately checks every section is filled and the criteria are listed."),
    ("compass", "Design and plan", "ai", "Options, references, a mockup for UI, the files to touch and the checks to run.",
     "gately checks every criterion has a check and the plan names real files."),
    ("shield", "Your approval", "you", "You read it, click notes onto the mockup, then approve or send it back.",
     "Only a person can answer; gately will run only the commands you saw."),
    ("code", "Implement", "ai", "The assistant builds exactly what you approved.",
     "gately refuses any changed file outside the plan."),
    ("eye", "Review", "ai", "A fresh reviewer reads the change and, for UI, looks at screenshots.",
     "gately checks the reviewer changed nothing; serious findings send it back."),
    ("flask", "Checks", "gately", "gately runs the approved tests and its design check itself.",
     "Real exit codes are recorded; a failure goes back to implement."),
    ("image", "Look", "you", "For UI work you see before and after, side by side.",
     "Your notes and taste are saved for next time."),
    ("flag", "Summary", "ai", "What was delivered, what was checked, what is left.",
     "gately re-checks every report and the event history before delivering."),
]


def _when(value):
    try:
        return datetime.fromisoformat(value).astimezone()
    except (TypeError, ValueError):
        return None


def _hm(value):
    t = _when(value)
    return t.strftime("%H:%M") if t else ""


def _ago(value):
    t = _when(value)
    if not t:
        return ""
    s = int((datetime.now(timezone.utc) - t).total_seconds())
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return t.strftime("%d %b")


def _span(a, b):
    ta, tb = _when(a), _when(b)
    if not ta or not tb:
        return ""
    s = int((tb - ta).total_seconds())
    return f"{s // 3600} h {s % 3600 // 60} min" if s >= 3600 else (f"{s // 60} min" if s >= 60 else f"{s} s")


def _jsonl(path):
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def collect(damaged=None):
    """Every readable run, newest first. damaged: a list that gets (project name, run id) of each run gately cannot read."""
    runs = []
    projects = home() / "projects"
    if projects.is_dir():
        for state_path in projects.glob("*/runs/*/state.json"):
            try:
                state = read_state(state_path)
            except GatelyError:
                if damaged is not None:
                    damaged.append((state_path.parent.parent.parent.name, state_path.parent.name))
                continue
            folder = state_path.parent
            state["_dir"] = str(folder)
            state["_events"] = _jsonl(folder / "events.jsonl")
            state["_catches"] = _jsonl(folder / "catches.jsonl")
            notes_path = folder / "notes.json"
            state["_notes"] = json.loads(notes_path.read_text(encoding="utf-8")) if notes_path.is_file() else []
            runs.append(state)
    runs.sort(key=lambda s: s.get("created_at") or "", reverse=True)
    return runs


def _sentence(event, steps):
    a = event.get("action")
    title = {s["id"]: s.get("title", s["id"]) for s in steps}
    sid = event.get("step")
    if a == "start":
        return f"Run started ({event.get('workflow')}).", ""
    if a == "enter":
        kind = next((s["type"] for s in steps if s["id"] == sid), "agent")
        back = f" Came back: {event['reason']}" if event.get("reason") else ""
        if kind == "gate":
            return f"Waiting for you: {title.get(sid, sid)}.{back}", "y"
        if kind == "script":
            return f"Ready for gately to run the checks.{back}", ""
        return f"Assistant started: {title.get(sid, sid)}.{back}", ""
    if a == "submit":
        who = f" (reviewer: {event['reviewer']})" if event.get("reviewer") else ""
        return f"Assistant finished {sid}; gately checked it{who}.", ""
    if a == "fail":
        return f"{sid} did not pass: {event.get('reason')}", "k"
    if a == "sendback":
        by = "You" if event.get("by") == "owner" else "gately"
        return f"{by} sent it back to {event.get('to')}: {event.get('reason')}", "k" if by == "gately" else "y"
    if a == "checks":
        res = ", ".join(f"{r['id']} {'passed' if r['status'] == 'pass' else 'failed'}" for r in event.get("results", []))
        return f"gately ran the checks: {res}.", "" if all(r["status"] == "pass" for r in event.get("results", [])) else "k"
    if a == "approve":
        if event.get("kind") == "extra-round":
            return "You allowed one more round.", "y"
        what = re.sub(r"^(approve|confirm|accept)\s+", "", title.get(sid, sid), flags=re.I)
        return f"You approved {what[:1].lower() + what[1:]}.", "y"
    if a == "notes":
        return f"gately read {event.get('count')} of your review notes.", "y"
    if a == "skip":
        return f"{sid} skipped: {event.get('reason')}", ""
    if a == "escalate":
        return "Escalated from small to standard.", ""
    if a == "abort":
        return (f"Closed: {event['reason']}." if event.get("reason") else "You aborted the run."), "y"
    if a == "delivered":
        return "Delivered.", ""
    if a == "delivery-blocked":
        return "Delivery blocked: " + "; ".join(event.get("problems", [])[:2]), "k"
    if a == "stopped":
        return f"Stopped after repeated failures at {sid}.", "k"
    if a == "catch":
        return _catch_sentence(event), "k"
    return a, ""


def _catch_sentence(c):
    kind, msg, step = c.get("kind"), c.get("message", ""), c.get("step") or "the"
    if kind == "scope":
        files = re.search(r"plan: (.+?)(?:\.\s|\.?$)", msg)
        return f"gately stopped an edit outside the plan: {files.group(1).strip() if files else 'see the run'}."
    if kind == "unfinished":
        return f"gately sent back an unfinished {step} report."
    if kind == "reviewer-edit":
        return "gately blocked the reviewer from changing code."
    if kind == "stale":
        return "gately noticed files changed after they were built and reviewed."
    if kind in ("unapproved-command", "plan-changed"):
        return "gately refused to run commands you had not approved."
    if kind == "bad-review":
        return "gately rejected a review that pointed at files that do not exist."
    return f"gately refused {c.get('command') or 'a command'}."


def _unique_catches(catches):
    seen, out = set(), []
    for c in catches:
        if c.get("kind") == "out-of-order":
            continue
        key = (c.get("kind"), c.get("step"), c.get("message"))
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def _feed(state, limit=6):
    events = state["_events"]
    # a step skipped as soon as it was entered (the look is already saved) did not happen: show only the skip
    events = [e for i, e in enumerate(events) if not (e.get("action") == "enter" and i + 1 < len(events) and
              events[i + 1].get("action") == "skip" and events[i + 1].get("step") == e.get("step"))]
    items = list(events) + [{**c, "action": "catch"} for c in _unique_catches(state["_catches"])]
    items.sort(key=lambda e: e.get("at") or "")
    items = items[-limit:][::-1]
    steps = state["workflow"]["steps"]
    rows = []
    for e in items:
        text, tone = _sentence(e, steps)
        rows.append(f"<li><time>{_hm(e.get('at'))}</time><span class='{tone}'>{E(text)}</span></li>")
    return "<ul class='feed'>" + "".join(rows) + "</ul>"


def _track(state):
    out = ["<div class='track'>"]
    idx = state.get("index", 0)
    for i, s in enumerate(state["workflow"]["steps"]):
        rec = state["steps"].get(s["id"], {})
        st = rec.get("status", "pending")
        cls = {"done": "done", "skipped": "done skip", "failed": "fail"}.get(st, "")
        if i == idx and state["status"] in ("active", "waiting", "stopped"):
            cls = "fail" if state["status"] == "stopped" else ("wait" if s["type"] == "gate" else "active")
        icon = "shield" if s["type"] == "gate" else ("flask" if s["type"] == "script" else STEP_ICON.get(s["id"], "doc"))
        inner = _icon("check") if st == "done" and "active" not in cls and "wait" not in cls else _icon(icon)
        label = s["id"].replace("-", " ")
        out.append(f"<div class='node {cls}'><div class='dot'>{inner}</div>{E(label)}</div>")
    out.append("</div>")
    return "".join(out)


def _who(state):
    steps = state["workflow"]["steps"]
    i = state.get("index", 0)
    step = steps[i] if 0 <= i < len(steps) else None
    rid = state["id"]
    if state["status"] == "stopped":
        return ("bad", "c-bad", "flaskx", "Stopped", f"It failed twice at {step['id']}. Allow one more round, send it back or abort.",
                f"gately approve {rid}")
    if state["status"] == "waiting":
        return ("you", "c-you", "person", "Your turn", f"{step.get('title', 'Approve')}. A dialog will ask you, and the clickable mockup opens.",
                f"gately approve {rid}")
    if step and step["type"] == "script":
        return ("", "c-gately", "gately", "gately is next", "The assistant asks gately to run the approved checks.", f"gately run-checks {rid}")
    n = steps.index(step) + 1 if step in steps else 0
    return ("", "c-ai", "terminal", "Assistant working", f"The assistant is on step {n} of {len(steps)}: {step.get('title', step['id']).lower()}.", None)


def _now(runs):
    open_runs = [r for r in runs if r.get("status") in ("active", "waiting", "stopped")]
    if not open_runs:
        return ("<div class='card empty'>" + _icon("gately") +
                "<span>Nothing is running. Ask your assistant to use gately for the next change.</span></div>")
    out = []
    for r in open_runs:
        tone, chip, icon, label, text, cmd = _who(r)
        command = (f"<span class='cmd'>{E(cmd)}<button class='copy' data-copy='{E(cmd)}'>{_icon('copy')}<span>Copy</span>"
                   "</button></span>") if cmd else ""
        out.append(f"<article class='card now'><div class='now-top'><span class='chip {chip}'>{_icon(icon)}{E(label)}</span>"
                   f"<h3>{E(r['request'][:180])}</h3></div><div class='meta'>{E(r['project_name'])} · {E(r['workflow']['name'])} "
                   f"workflow · started {E(_ago(r.get('created_at')))}</div>{_track(r)}"
                   f"<div class='next {tone}'><p>{E(text)}</p>{command}</div>{_feed(r)}</article>")
    return "".join(out)


def _caught(runs):
    counts = {k: 0 for k, *_ in CATCH_TILES}
    for r in runs:
        for c in _unique_catches(r["_catches"]):
            kind = {"plan-changed": "unapproved", "unapproved-command": "unapproved", "stale": "scope"}.get(c.get("kind"), c.get("kind"))
            if kind in counts:
                counts[kind] += 1
        counts["failed-check"] += sum(1 for c in r.get("checks", []) if c.get("status") != "pass" and c.get("step") != "confirm-bug")
        review_ids = {s["id"] for s in r["workflow"]["steps"] if s.get("review")}
        counts["review"] += sum(1 for e in r["_events"] if e.get("action") == "fail" and e.get("step") in review_ids)
    tiles = []
    for key, icon, label, text in CATCH_TILES:
        n = counts[key]
        tiles.append(f"<div class='card tile'><div class='top'><span class='num{' zero' if not n else ''}'>{n}</span>"
                     f"<span class='ic'>{_icon(icon)}</span></div><b>{E(label)}</b><span>{E(text)}</span></div>")
    return "<div class='tiles'>" + "".join(tiles) + "</div>"


def _flow():
    cards = []
    who = {"ai": ("c-ai", "terminal", "Assistant"), "you": ("c-you", "person", "You"), "gately": ("c-gately", "gately", "gately")}
    for n, (icon, name, actor, does, checks) in enumerate(FLOW, 1):
        chip, ic, lab = who[actor]
        cards.append(f"<div class='card stage'><div class='h'><span class='n'>{n}</span>{E(name)}</div>"
                     f"<span class='chip {chip}' style='align-self:flex-start'>{_icon(ic)}{lab}</span>"
                     f"<p>{E(does)}</p><p><b style='color:var(--ink);font-weight:600'>gately checks:</b> {E(checks)}</p></div>")
    return ("<div class='who'><span>" + _icon("terminal") + "The assistant does the work</span><span>" + _icon("gately") +
            "gately checks and records</span><span>" + _icon("person") + "You decide</span></div><div class='flow'>" +
            "".join(cards) + "</div>")


def _taste():
    data = taste.load()
    def plain(text):
        return re.sub(r"\s*\(\d{4}-\d{2}-\d{2}[^)]*\)\s*$", "", text)

    def block(title, icon, items, empty):
        body = ("<ul>" + "".join(f"<li title='{E(e['text'])}'>{E(plain(e['text']))}</li>" for e in items[-8:]) + "</ul>"
                if items else f"<p class='meta'>{E(empty)}</p>")
        return f"<div class='card'><h3>{_icon(icon)}{E(title)} <span class='meta'>{len(items)}</span></h3>{body}</div>"
    out = ["<div class='taste'>",
           block("Likes", "heart", data["Likes"], "Notes you mark Like on a design land here."),
           block("Dislikes", "thumbdown", data["Dislikes"], "Notes you mark Dislike land here; gately warns when a design repeats one."),
           block("Inspirations", "star", data["Inspirations"], "Sites and apps you draw on: gately taste add inspiration ..."),
           "</div>"]
    if data["Proposed"]:
        items = "".join(f"<li title='{E(e['text'])}'><b style='font-weight:600'>{E((e.get('kind') or '').capitalize())}:</b> "
                        f"{E(plain(e['text']))}</li>" for e in data["Proposed"])
        nums = " ".join(str(n) for n in range(1, len(data["Proposed"]) + 1))
        out.append(f"<div class='card pending'><b>Waiting for you to confirm</b><p class='meta' style='margin:2px 0 8px'>"
                   f"Inferred by an assistant from your notes. Confirm the ones that are right.</p><ol style='margin:0 0 10px;padding-left:18px'>"
                   f"{items}</ol><span class='cmd'>gately taste confirm {nums}<button class='copy' data-copy='gately taste confirm {nums}'>"
                   f"{_icon('copy')}<span>Copy</span></button></span></div>")
    return "".join(out)


def _run_detail(r, embed):
    steps = r["workflow"]["steps"]
    folder = Path(r["_dir"])
    rows = []
    for s in steps:
        rec = r["steps"].get(s["id"], {})
        st = rec.get("status", "pending")
        cls = "ok" if st == "done" else ("bad" if st == "failed" else "")
        note = rec.get("last_failure") or rec.get("skip_reason") or ((rec.get("reviewer") or {}).get("name"))
        rows.append(f"<tr><td>{E(s['id'])}</td><td class='{cls}'>{E(st)}</td><td>{E(_span(rec.get('started_at'), rec.get('finished_at')))}</td>"
                    f"<td>{rec.get('failures') or ''}</td><td>{E(note or '')}</td></tr>")
    out = [_track(r), "<table><tr><th>Step</th><th>Status</th><th>Time</th><th>Failures</th><th>Note</th></tr>", *rows, "</table>"]
    if r.get("checks"):
        out.append("<table><tr><th>Check run by gately</th><th>Result</th><th>Exit code</th><th>Time</th><th>Step</th></tr>")
        for c in r["checks"]:
            cls = "ok" if c["status"] == "pass" else "bad"
            out.append(f"<tr><td>{E(c['id'])}</td><td class='{cls}'>{E(c['status'])}</td><td>{E(str(c.get('exit')))}</td>"
                       f"<td>{c.get('seconds')} s</td><td>{E(c.get('step', ''))}</td></tr>")
        out.append("</table>")
    review = r.get("last_review")
    if review and review.get("findings"):
        out.append("<table><tr><th>Review finding</th><th>Where</th><th>Severity</th></tr>")
        for f in review["findings"]:
            cls = "bad" if f["severity"] in ("blocker", "major") else ""
            out.append(f"<tr><td>{E(f['text'])}</td><td>{E(f['path'])}:{f['line']}</td><td class='{cls}'>{E(f['severity'])}</td></tr>")
        out.append("</table>")
    cand = r.get("candidate")
    if cand:
        allowed = ", ".join((r.get("plan") or {}).get("allowed_paths", []))
        out.append(f"<p class='meta'>Changed files ({len(cand['paths'])}): {E(', '.join(cand['paths'][:20]))}. Plan allowed: {E(allowed)}.</p>")
    shots = []
    for s in steps:
        for shot in r["steps"].get(s["id"], {}).get("screenshots") or []:
            src = notes.image_src(folder / "artifacts" / shot["path"], limit=800_000) if embed[0] > 0 else (folder / "artifacts" / shot["path"]).as_uri()
            embed[0] -= 1
            title = "Before" if s["id"] == "design" else ("After" if s.get("review") else s["id"])
            shots.append(f"<figure><img src='{E(src)}' alt='{E(title)}: {E(shot['label'])}'><figcaption>{E(title)}: {E(shot['label'])}</figcaption></figure>")
    if shots:
        out.append("<div class='shots'>" + "".join(shots) + "</div>")
    if r["_notes"]:
        out.append("<table><tr><th>Your note</th><th>Kind</th><th>Where</th><th>Status</th></tr>")
        for n in r["_notes"]:
            where = n.get("element_text") or n.get("image") or n.get("selector") or ""
            out.append(f"<tr><td>{E(n['text'])}</td><td>{E(n['type'])}</td><td>{E(where[:60])}</td><td>{E(n.get('status', ''))}</td></tr>")
        out.append("</table>")
    links = []
    for s in steps:
        rep = r["steps"].get(s["id"], {}).get("report")
        if rep and (folder / "artifacts" / rep).is_file():
            links.append(f"<a href='{E((folder / 'artifacts' / rep).as_uri())}'>{E(s['id'])} report</a>")
    for page in sorted((folder / "artifacts").glob("review-*.html")):
        links.append(f"<a href='{E(page.as_uri())}'>Click-to-comment page ({E(page.stem[7:])})</a>")
    for page in sorted((folder / "artifacts").glob("notes-only-*.html")):  # what gately review makes
        links.append(f"<a href='{E(page.as_uri())}'>Page for your notes ({E(page.stem[11:])})</a>")
    if links:
        out.append("<div class='links'>" + "".join(links) + "</div>")
    out.append("<h3 style='font-size:15px;margin:14px 0 0'>History</h3>" + _feed(r, limit=40))
    return "".join(out)


def _runs(runs):
    if not runs:
        return ""
    out = []
    embed = [12]  # embed the newest screenshots; older ones are linked
    for r in runs:
        st = r.get("status")
        chip = {"delivered": ("c-done", "check", "Delivered"), "aborted": ("c-mute", "dot", "Aborted"),
                "stopped": ("c-bad", "flaskx", "Stopped"), "waiting": ("c-you", "person", "Your turn")}.get(st, ("c-ai", "terminal", "Working"))
        catches = len(_unique_catches(r["_catches"])) + sum(1 for c in r.get("checks", []) if c.get("status") != "pass" and c.get("step") != "confirm-bug")
        out.append(f"<details class='card run' id='run-{E(r['id'])}'><summary><span class='chip {chip[0]}'>{_icon(chip[1])}{chip[2]}</span>"
                   f"<span class='rq'>{E(r['request'][:150])}</span><span class='meta'>{E(r['project_name'])} · {E(r['workflow']['name'])} · "
                   f"{E(_ago(r.get('created_at')))}{f' · {catches} caught' if catches else ''}</span></summary>"
                   f"<div class='body'>{_run_detail(r, embed)}</div></details>")
    return "<h2>All runs</h2><p class='lead'>Open one to see every step, check, finding, screenshot and note.</p>" + "".join(out)


def render(runs):
    live = any(r.get("status") in ("active", "waiting", "stopped") for r in runs)
    stamp = datetime.now().strftime("%H:%M")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta http-equiv='Content-Security-Policy' content=\"{CSP}\">"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><title>gately</title>"
            f"<style>{_fonts()}{CSS}</style></head><body data-live='{1 if live else 0}'><main>"
            f"<header><div class='mark'>{_icon('gately')}</div><div><h1>gately</h1>"
            "<p>What your assistants are doing, and what gately caught.</p></div>"
            f"<div class='live{'' if live else ' off'}'><b></b>{'Live, updated ' if live else 'Updated '}{stamp}</div></header>"
            "<h2>Now</h2><p class='lead'>Each open run, who is up next, and the one thing to do.</p>" + _now(runs) +
            "<h2>What gately caught</h2><p class='lead'>Each of these would otherwise have come back to you as done.</p>" + _caught(runs) +
            "<h2>How it works</h2><p class='lead'>The ui workflow, step by step. Other workflows use the same parts.</p>" + _flow() +
            "<h2>Your design taste</h2><p class='lead'>Learned from your notes on designs. Every design step reads it.</p>" + _taste() +
            _tinkerers() +
            _runs(runs) +
            f"<footer>{_icon('lock')}Made on this Mac by gately. This page loads nothing from the internet.</footer>"
            f"</main><script>{SCRIPT}</script></body></html>")


TINKER = [("Your taste", "gately taste", "Presets, what reads as AI-made to you, likes, and how strict the design check is."),
          ("Workflows", "ls ~/.gately/workflows", "Your own lists of steps, as JSON, for one project or every project."),
          ("Lessons", 'gately lesson add "your rule" --area App', "A rule every future brief includes."),
          ("Named checks", "gately checks add tests -- npm test", "A command you approve once, for small runs."),
          ("The guide", "gately guide", "Make gately yours, with every setting explained.")]


def _tinkerers():
    """Settings for people who like to tinker; out of the way for someone who said they have built nothing yet."""
    from . import profile
    if profile.load().get("experience") == "none":
        return ("<p class='lead'>More settings are in the guide Make gately yours: ask your AI to open gately's guides, "
                "or run <code>gately guide</code>.</p>")
    rows = "".join(f"<div class='card'><h3>{html.escape(title)}</h3><p class='meta'>{html.escape(what)}</p>"
                   f"<span class='cmd'>{html.escape(cmd)}<button class='copy' data-copy='{html.escape(cmd, quote=True)}'>"
                   "Copy</button></span></div>" for title, cmd, what in TINKER)
    return ("<h2>For tinkerers</h2><p class='lead'>gately works without any of this. Everything can be changed; see the "
            f"guide Make gately yours.</p><div class='taste'>{rows}</div>")


def write():
    path = home() / "dashboard.html"
    atomic_write(path, render(collect()))
    return path
