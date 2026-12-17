"""Click-to-comment reviews ("clicky"): a local page of a proposed design where the owner clicks anywhere and types
a note. Each note keeps where it was placed (page position, the element under the click and its text) and its kind:
like, dislike or change. Notes are saved by the page as a small JSON file (Downloads), then imported by gately into
the run, so the next step's assistant reads them. No server, and the page may load nothing from the network.
"""
import base64
import hashlib
import html
import json
import time
import re
from datetime import datetime
from pathlib import Path

from . import GatelyError, taste
from .store import atomic_write, now
from .workflows import DATA

CSP = ("default-src 'none'; img-src data: file: blob:; style-src 'unsafe-inline' file:; font-src data: file:; "
       "script-src 'unsafe-inline' file:; media-src data: file: blob:")
MAX_NOTES = 200
KINDS = ("like", "dislike", "change")


def _font_css():
    out = []
    for weight in (400, 500, 600):
        data = base64.b64encode((DATA / "fonts" / f"manrope-{weight}-latin.woff2").read_bytes()).decode()
        out.append(f"@font-face{{font-family:'gately-ui';font-weight:{weight};font-display:swap;"
                   f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    return "".join(out)


OVERLAY_CSS = """
:host{all:initial}
*{box-sizing:border-box;font-family:'gately-ui',-apple-system,'Helvetica Neue',sans-serif}
.bar{position:fixed;right:16px;bottom:16px;width:300px;max-height:70vh;display:flex;flex-direction:column;background:#0B1322;color:#EEF2FA;border-radius:16px;box-shadow:0 12px 32px rgba(5,10,20,.35),inset 0 1px 0 rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.1);z-index:2147483646;overflow:hidden}
.head{padding:14px 16px 10px;display:flex;align-items:center;gap:10px}
.head b{font-weight:600;font-size:15px;flex:1}
.mode{font-size:12px;padding:6px 10px;border-radius:999px;border:1px solid rgba(255,255,255,.25);background:transparent;color:inherit;cursor:pointer}
.mode.on{background:#6A9BEF;border-color:#6A9BEF;color:#0B1322;font-weight:600}
.hint{padding:0 16px 10px;font-size:12px;color:#A9B4C8;line-height:1.45}
.list{overflow:auto;padding:0 10px 10px;display:flex;flex-direction:column;gap:6px}
.item{display:flex;gap:10px;align-items:flex-start;background:rgba(255,255,255,.05);border-radius:10px;padding:8px 10px;font-size:13px;line-height:1.4;cursor:pointer}
.item p{margin:0;flex:1;word-break:break-word}.item small{display:block;color:#A9B4C8;font-size:11px;margin-top:2px}
.num{flex:none;width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-size:11px;font-weight:600;color:#0B1322}
.k-like{background:#7FD3A2}.k-dislike{background:#F2867D}.k-change{background:#FFC93C}
.del{background:none;border:0;color:#A9B4C8;cursor:pointer;font-size:16px;line-height:1;padding:0 2px}
.foot{display:grid;grid-template-columns:1fr 1fr;gap:8px;padding:10px 12px 12px;border-top:1px solid rgba(255,255,255,.08)}
.btn{height:40px;border-radius:12px;border:0;font-weight:600;font-size:13px;cursor:pointer;box-shadow:inset 0 -3px 0 rgba(0,0,0,.25)}
.btn:active{transform:translateY(2px);box-shadow:inset 0 -1px 0 rgba(0,0,0,.25)}
.primary{background:#6A9BEF;color:#0B1322}.quiet{background:rgba(255,255,255,.1);color:#EEF2FA}
.pin{position:absolute;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50% 50% 50% 4px;display:grid;place-items:center;font-size:11px;font-weight:600;color:#0B1322;box-shadow:0 3px 8px rgba(0,0,0,.3);z-index:2147483645;cursor:pointer;border:2px solid #fff}
.pop{position:absolute;width:280px;background:#fff;color:#1d1d1b;border-radius:14px;box-shadow:0 14px 36px rgba(5,10,20,.3);padding:12px;z-index:2147483647}
.pop textarea{width:100%;height:84px;border:1px solid #d9dde5;border-radius:10px;padding:8px 10px;font-size:14px;resize:vertical;outline:none}
.pop textarea:focus{border-color:#6A9BEF;box-shadow:0 0 0 3px rgba(106,155,239,.25)}
.kinds{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin:0 0 8px}
.kind{height:32px;border-radius:999px;border:1px solid #d9dde5;background:#fff;font-size:12px;font-weight:500;cursor:pointer;color:#1d1d1b}
.kind.sel{border-color:transparent;color:#0B1322;font-weight:600}
.kind.sel.k-like{background:#7FD3A2}.kind.sel.k-dislike{background:#F2867D}.kind.sel.k-change{background:#FFC93C}
.pop .quiet{background:#EEF1F6;color:#1d1d1b;box-shadow:inset 0 -3px 0 rgba(0,0,0,.08)}
.row{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px}
.where{font-size:11px;color:#6b6b66;margin:0 0 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar{width:360px;max-height:82vh}
.tabs{display:grid;grid-template-columns:1fr 1fr;gap:4px;margin:0 12px 10px;background:rgba(255,255,255,.06);border-radius:12px;padding:4px}
.tab{height:34px;border:0;border-radius:9px;background:transparent;color:#A9B4C8;font-size:13px;font-weight:500;cursor:pointer}
.tab.on{background:#EEF2FA;color:#0B1322;font-weight:600}
.pane{overflow:auto;padding:0 16px 12px;font-size:13px;line-height:1.5}
.pane h4{margin:14px 0 6px;font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#A9B4C8;font-weight:600}
.pane p{margin:0}.lead2{font-size:15px;font-weight:600;color:#fff;margin:2px 0 6px}
.pane ul{margin:0;padding:0;list-style:none;display:grid;gap:6px}
.pane li{background:rgba(255,255,255,.05);border-radius:10px;padding:8px 10px}
.files{display:flex;flex-wrap:wrap;gap:6px}.files span{background:rgba(255,255,255,.08);border-radius:999px;padding:3px 10px;font-size:12px}
.tag{display:inline-block;margin-top:4px;font-size:11px;font-weight:600;border-radius:999px;padding:2px 8px}
.t-clash{background:#3D1F1D;color:#F2867D}.t-new{background:rgba(255,255,255,.1);color:#C9D2E2}.t-like{background:#163626;color:#7FD3A2}
.res{display:flex;justify-content:space-between}.ok{color:#7FD3A2;font-weight:600}.no{color:#F2867D;font-weight:600}
details.ac summary{cursor:pointer;color:#C9D2E2;font-size:13px;margin-top:12px}details.ac ul{margin-top:8px}
.answer{margin:0 12px;padding:10px 12px;border-radius:12px;background:rgba(255,201,60,.12);color:#FFE29A;font-size:12px;line-height:1.45}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:#0B1322;color:#fff;padding:10px 16px;border-radius:12px;font-size:13px;z-index:2147483647}
"""

OVERLAY_JS = r"""
(function(){
var RUN=__RUN__, STEP=__STEP__, PAGE=__PAGE__, SUM=__SUMMARY__, KEY='gately-notes-'+RUN+'-'+STEP;
var notes=[]; try{notes=JSON.parse(localStorage.getItem(KEY)||'[]')}catch(e){}
var on=true, host=document.createElement('div'); host.id='gately-review';
document.documentElement.appendChild(host);
var root=host.attachShadow({mode:'open'});
root.innerHTML='<style>'+__CSS__+'</style><div class="layer"></div><div class="bar"><div class="head"><b>'+(SUM?'Review':'Your notes')+'</b><button class="mode on">Commenting</button></div>'+(SUM?'<div class="tabs"><button class="tab on" data-t="sum">What you are approving</button><button class="tab" data-t="notes">Your notes</button></div><div class="pane sum"></div>':'')+'<div class="notesbox"><div class="hint">Click anywhere on the design to leave a note. Mark it like, dislike or change. Turn commenting off to use the page normally.</div><div class="list"></div></div>'+(SUM?'<div class="answer">When you are done, answer in the gately dialog: Approve, or type why and Send back.</div>':'')+'<div class="foot"><button class="btn quiet copy">Copy for chat</button><button class="btn primary save">Save notes</button></div></div>';
var layer=root.querySelector('.layer'), list=root.querySelector('.list'), mode=root.querySelector('.mode');
if(SUM){var pane=root.querySelector('.sum'),nb=root.querySelector('.notesbox');nb.style.display='none';nb.style.overflow='auto';
var h='<p class="lead2">'+esc(SUM.request)+'</p>';if(SUM.goal)h+='<p>'+esc(SUM.goal)+'</p>';
if(SUM.direction)h+='<h4>Direction</h4><p>'+esc(SUM.direction)+'</p>';
var C=SUM.choices||{clash:[],new:[],liked:[]};if(C.clash.length+C.new.length+C.liked.length){h+='<h4>Design choices</h4><ul>';C.clash.forEach(function(c){h+='<li>'+esc(c.choice)+'<br><span class="tag t-clash">Clashes with your dislike: '+esc(c.because.replace(/\s*\(\d{4}-.*$/,''))+'</span></li>'});C.new.forEach(function(c){h+='<li>'+esc(c)+'<br><span class="tag t-new">New to you</span></li>'});C.liked.forEach(function(c){h+='<li>'+esc(c)+'<br><span class="tag t-like">Matches what you like</span></li>'});h+='</ul>'}
if(SUM.checks&&SUM.checks.length){h+='<h4>gately will run</h4><ul>';SUM.checks.forEach(function(c){h+='<li>'+esc(c.name)+'<br><span style="color:#A9B4C8;font-size:12px">'+esc(c.detail)+'</span></li>'});h+='</ul>'}
if(SUM.results&&SUM.results.length){h+='<h4>Check results</h4><ul>';SUM.results.forEach(function(r){h+='<li class="res"><span>'+esc(r.id)+'</span><span class="'+(r.status==='pass'?'ok':'no')+'">'+(r.status==='pass'?'Passed':'Failed')+'</span></li>'});h+='</ul>'}
if(SUM.files&&SUM.files.length){h+='<h4>May change '+SUM.files.length+' files</h4><div class="files">'+SUM.files.map(function(f){return '<span>'+esc(f)+'</span>'}).join('')+'</div>'}
if(SUM.criteria&&SUM.criteria.length){h+='<details class="ac"><summary>'+SUM.criteria.length+(SUM.criteria.length===1?' thing':' things')+' it must do</summary><ul>'+SUM.criteria.map(function(c){return '<li>'+esc(c)+'</li>'}).join('')+'</ul></details>'}
pane.innerHTML=h;root.querySelectorAll('.tab').forEach(function(b){b.onclick=function(){root.querySelectorAll('.tab').forEach(function(x){x.className='tab'+(x===b?' on':'')});var s=b.dataset.t==='sum';pane.style.display=s?'':'none';nb.style.display=s?'none':''}})}
function store(){try{localStorage.setItem(KEY,JSON.stringify(notes))}catch(e){}}
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function selector(el){var parts=[];while(el&&el.nodeType===1&&el!==document.body&&parts.length<6){var s=el.tagName.toLowerCase();if(el.id){parts.unshift(s+'#'+el.id);break}var c=(el.getAttribute('class')||'').trim().split(/\s+/).filter(Boolean).slice(0,2);if(c.length)s+='.'+c.join('.');var p=el.parentElement;if(p){var same=[].filter.call(p.children,function(x){return x.tagName===el.tagName});if(same.length>1)s+=':nth-of-type('+(same.indexOf(el)+1)+')'}parts.unshift(s);el=p}return parts.join(' > ')}
function label(n){var t=(n.element_text||'').trim();return (t?'"'+t.slice(0,40)+'"':n.selector||'')+(n.image?' on '+n.image:'')+', '+Math.round(n.fx*100)+'% across, '+Math.round(n.fy*100)+'% down'}
function draw(){layer.innerHTML='';list.innerHTML='';var nt=root.querySelector('.tab[data-t="notes"]');if(nt)nt.textContent='Your notes'+(notes.length?' ('+notes.length+')':'');notes.forEach(function(n,i){var p=document.createElement('div');p.className='pin k-'+n.type;p.style.left=n.x+'px';p.style.top=n.y+'px';p.textContent=i+1;p.onclick=function(e){e.stopPropagation();edit(n.x,n.y,n,i)};layer.appendChild(p);var it=document.createElement('div');it.className='item';it.innerHTML='<span class="num k-'+n.type+'">'+(i+1)+'</span><p>'+esc(n.text)+'<small>'+esc(n.type)+' · '+esc(label(n))+'</small></p><button class="del" title="Delete note">&times;</button>';it.onclick=function(){window.scrollTo({top:Math.max(0,n.y-200),behavior:'smooth'})};it.querySelector('.del').onclick=function(e){e.stopPropagation();notes.splice(i,1);store();draw()};list.appendChild(it)})}
var pop=null;function close(){if(pop){pop.remove();pop=null}}
function edit(x,y,info,index){close();var n=index==null?info:notes[index];var kind=n.type||'change';pop=document.createElement('div');pop.className='pop';pop.style.left=Math.min(x+14,document.documentElement.scrollWidth-300)+'px';pop.style.top=(y+14)+'px';pop.innerHTML='<p class="where">'+esc(label(n))+'</p><div class="kinds"><button class="kind" data-k="like">Like</button><button class="kind" data-k="dislike">Dislike</button><button class="kind" data-k="change">Change</button></div><textarea placeholder="What do you think about this part?"></textarea><div class="row"><button class="btn quiet cancel">Cancel</button><button class="btn primary ok">Save note</button></div>';var ta=pop.querySelector('textarea');ta.value=n.text||'';function paint(){[].forEach.call(pop.querySelectorAll('.kind'),function(b){b.className='kind'+(b.dataset.k===kind?' sel k-'+kind:'')})}pop.querySelectorAll('.kind').forEach(function(b){b.onclick=function(e){e.stopPropagation();kind=b.dataset.k;paint()}});paint();pop.onclick=function(e){e.stopPropagation()};pop.querySelector('.cancel').onclick=close;pop.querySelector('.ok').onclick=function(){var t=ta.value.trim();if(!t){ta.focus();return}n.text=t;n.type=kind;n.at=new Date().toISOString();if(index==null)notes.push(n);store();close();draw()};ta.addEventListener('keydown',function(e){if(e.key==='Enter'&&(e.metaKey||e.ctrlKey))pop.querySelector('.ok').click();if(e.key==='Escape')close()});layer.appendChild(pop);ta.focus()}
document.addEventListener('click',function(e){if(!on)return;var path=e.composedPath();if(path.indexOf(host)!==-1)return;e.preventDefault();e.stopPropagation();var el=path[0]&&path[0].nodeType===1?path[0]:e.target;var img=el.closest&&el.closest('[data-gately-image]');var r=img?img.getBoundingClientRect():null;var de=document.documentElement;var info={x:e.pageX,y:e.pageY,fx:r?(e.clientX-r.left)/r.width:e.pageX/Math.max(de.scrollWidth,1),fy:r?(e.clientY-r.top)/r.height:e.pageY/Math.max(de.scrollHeight,1),viewport:{w:innerWidth,h:innerHeight},selector:img?null:selector(el),element_text:img?'':((el.innerText||el.alt||el.getAttribute('aria-label')||'').trim().replace(/\s+/g,' ').slice(0,120)),image:img?img.getAttribute('data-gately-image'):null};info.fx=Math.round(info.fx*1000)/1000;info.fy=Math.round(info.fy*1000)/1000;edit(e.pageX,e.pageY,info,null)},true);
mode.onclick=function(){on=!on;mode.className='mode'+(on?' on':'');mode.textContent=on?'Commenting':'Commenting off';close()};
function payload(){return{gately_notes:1,run:RUN,step:STEP,page:PAGE,saved_at:new Date().toISOString(),notes:notes.map(function(n,i){return Object.assign({id:i+1},n)})}}
function toast(t){var d=document.createElement('div');d.className='toast';d.textContent=t;root.appendChild(d);setTimeout(function(){d.remove()},2600)}
root.querySelector('.save').onclick=function(){var b=new Blob([JSON.stringify(payload(),null,2)],{type:'application/json'});var a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='gately-notes-'+RUN+'-'+STEP+'.json';document.body.appendChild(a);a.click();a.remove();toast('Saved to your Downloads. gately picks it up when you answer the approval.')};
root.querySelector('.copy').onclick=function(){var t='Notes on '+RUN+' ('+STEP+'):\n'+notes.map(function(n,i){return (i+1)+'. ['+n.type+'] '+n.text+' (at '+label(n)+')'}).join('\n');navigator.clipboard.writeText(t).then(function(){toast('Copied. Paste it into the chat.')},function(){toast('Copy did not work here; use Save notes.')})};
draw();
})();
"""


def _overlay(run_id, step_id, page, summary=None):
    safe = json.dumps(summary).replace("<", "\\u003c") if summary else "null"
    js = (OVERLAY_JS.replace("__RUN__", json.dumps(run_id)).replace("__STEP__", json.dumps(step_id))
          .replace("__PAGE__", json.dumps(page)).replace("__CSS__", json.dumps(OVERLAY_CSS))
          .replace("__SUMMARY__", safe))
    return f"<style>{_font_css()}</style><script>{js}</script>"


def image_src(path, limit=1_500_000):
    """Embed an image so it shows in any browser (some block one local file loading another)."""
    path = Path(path)
    if path.is_file() and path.stat().st_size <= limit:
        kind = "png" if path.read_bytes()[:4] == b"\x89PNG" else "jpeg"
        return f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()
    return path.as_uri()


def page_path(run, step_id):
    return run.artifacts / f"review-{step_id}.html"


def build_mockup_page(run, step_id, mockup, summary=None):
    """A copy of the assistant's mockup with the note layer added, next to it so relative files still load."""
    text = Path(mockup).read_text(encoding="utf-8")
    meta = f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
    if re.search(r"(?i)<head[^>]*>", text):
        text = re.sub(r"(?i)(<head[^>]*>)", lambda m: m.group(1) + meta, text, count=1)
    else:
        text = meta + text
    overlay = _overlay(run.id, step_id, "mockup", summary)
    text = re.sub(r"(?i)</body>", lambda m: overlay + m.group(0), text, count=1) if re.search(r"(?i)</body>", text) \
        else text + overlay
    out = page_path(run, step_id)
    atomic_write(out, text)
    return out


def build_screens_page(run, step_id, groups, summary=None):
    """groups: list of (title, [(label, relative image path)]). Shown side by side at equal size."""
    e = html.escape
    body = [f"<h1>{e(run.state['request'][:140])}</h1><p class='sub'>Run {e(run.id)}. Click any spot to leave a note.</p>"]
    for title, shots in groups:
        if not shots:
            continue
        body.append(f"<h2>{e(title)}</h2><div class='grid'>")
        for label, rel in shots:
            src = image_src(run.artifacts / rel)
            body.append(f"<figure><img data-gately-image='{e(title + ': ' + label)}' src='{e(src)}' alt='{e(label)}'>"
                        f"<figcaption>{e(label)}</figcaption></figure>")
        body.append("</div>")
    page = ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta http-equiv='Content-Security-Policy' content=\"{CSP}\">"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><title>Review</title><style>"
            f"{_font_css()}body{{margin:0;background:#F4F5F8;color:#1d1d1b;font:15px/1.5 'gately-ui',sans-serif}}"
            "main{max-width:1240px;margin:0 auto;padding:28px 20px 120px}h1{font-size:22px;font-weight:600;margin:0}"
            ".sub{color:#6b6b66;margin:4px 0 20px}h2{font-size:16px;font-weight:600;margin:24px 0 10px}"
            ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;align-items:start}"
            "figure{margin:0;background:#fff;border-radius:14px;padding:10px;box-shadow:0 2px 10px rgba(11,19,34,.08)}"
            "img{display:block;width:100%;height:auto;border-radius:8px}figcaption{font-size:13px;color:#6b6b66;padding:8px 4px 2px}"
            "main{padding-right:400px}@media (max-width:900px){main{padding-right:20px}}"
            "</style></head><body><main>" + "".join(body) + "</main>" + _overlay(run.id, step_id, "screenshots", summary) +
            "</body></html>")
    out = page_path(run, step_id)
    atomic_write(out, page)
    return out


def downloads():
    return Path.home() / "Downloads"


def find_saved(run_id, since_ts=0):
    folder = downloads()
    if not folder.is_dir():
        return []
    try:
        files = [p for p in folder.glob(f"gately-notes-{run_id}*.json") if p.stat().st_mtime >= since_ts]
    except OSError:
        return []
    return sorted(files, key=lambda p: p.stat().st_mtime)


def _validate(data, run_id):
    if not isinstance(data, dict) or data.get("gately_notes") != 1 or data.get("run") != run_id:
        raise GatelyError("that file is not a gately notes file for this run")
    notes = data.get("notes")
    if not isinstance(notes, list) or len(notes) > MAX_NOTES:
        raise GatelyError("the notes file has no note list, or too many notes")
    clean = []
    for n in notes:
        if not isinstance(n, dict) or n.get("type") not in KINDS or not isinstance(n.get("text"), str):
            continue
        text = " ".join(n["text"].split())[:1000]
        if not text:
            continue
        num = lambda v: round(float(v), 3) if isinstance(v, (int, float)) else None  # noqa: E731
        clean.append({"type": n["type"], "text": text, "fx": num(n.get("fx")), "fy": num(n.get("fy")),
                      "x": num(n.get("x")), "y": num(n.get("y")),
                      "selector": str(n.get("selector") or "")[:300] or None,
                      "element_text": str(n.get("element_text") or "")[:160],
                      "image": str(n.get("image") or "")[:120] or None})
    return str(data.get("step") or ""), clean


def import_file(run, path):
    try:
        raw = Path(path).read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as error:
        raise GatelyError(f"could not read {path}: {error}") from None
    digest = hashlib.sha256(raw).hexdigest()
    seen = run.state.setdefault("notes_files", [])
    if digest in seen:
        return [], []
    seen.append(digest)
    step, clean = _validate(data, run.id)
    store = run.dir / "notes.json"
    existing = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else []
    round_no = max([n.get("round", 0) for n in existing] + [0]) + 1
    for n in clean:
        n.update(round=round_no, step=step, status="open", imported_at=now(), imported_ts=time.time())
    atomic_write(store, json.dumps(existing + clean, indent=2, ensure_ascii=False) + "\n")
    learned = []
    for n in clean:
        if n["type"] in ("like", "dislike"):
            where = f" (on {n['element_text'][:40]!r})" if n["element_text"] else ""
            added = taste.add(n["type"], n["text"] + where, source=f"your note on run {run.id}")
            if added:
                learned.append(added)
    return clean, learned


def open_notes(run):
    store = run.dir / "notes.json"
    if not store.is_file():
        return []
    return [n for n in json.loads(store.read_text(encoding="utf-8")) if n.get("status") == "open"]


def set_aside(run, rounds):
    """Mark the open notes of these rounds as set aside: their choice was not confirmed. They stay open, so nothing is
    lost, but the next choice on the page (which shows them again) replaces them."""
    store = run.dir / "notes.json"
    data = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else []
    for n in data:
        if n.get("status") == "open" and n.get("round") in rounds:
            n["set_aside"] = True
    atomic_write(store, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def close_open(run, why, keep_rounds=()):
    """Close the open notes; notes from keep_rounds stay open (approved with notes: the next steps still make them)."""
    store = run.dir / "notes.json"
    if not store.is_file():
        return 0
    data = json.loads(store.read_text(encoding="utf-8"))
    count = 0
    for n in data:
        if n.get("status") == "open" and n.get("round") not in keep_rounds:
            n.update(status="addressed", closed_reason=why, closed_at=now())
            count += 1
    atomic_write(store, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return count


def describe(n):
    where = n.get("element_text") or n.get("selector") or "the page"
    pos = (f", {round(n['fx'] * 100)}% across and {round(n['fy'] * 100)}% down"
           if n.get("fx") is not None and n.get("fy") is not None else "")
    img = f" in {n['image']}" if n.get("image") else ""
    return f"[{n['type']}] {n['text']} (at {where[:60]!r}{img}{pos})"
