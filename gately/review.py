"""The review page an approval opens: what the run proposes at a glance (what it delivers, the files it may change,
the exact commands gately will run, what is out of scope, what approving starts), the design or the reports, and a
side panel where the owner changes only what should change (everything starts as Keep), pins notes onto the design
with Option-click, and presses Send back or Approve at the bottom.

Reports are shown as Markdown through gately's own small renderer, which escapes everything first. The page cannot
approve anything: its decision still has to be confirmed in the gately dialog. Nothing is loaded from the network.
"""
import base64
import hashlib
import html
import json
import time
import re
from pathlib import Path

from . import GatelyError, markdown, notes, profile, references, taste
from .store import atomic_write, now
from .workflows import DATA

CSP = ("default-src 'none'; img-src data: file: blob:; style-src 'unsafe-inline' file:; font-src data: file:; "
       "script-src 'unsafe-inline' file:; media-src data: file: blob:; frame-src 'self' file:; connect-src 'self'")
PANEL = 440
REPORT_LIMIT = 60_000
TITLE_LIMIT = 72


def _fonts():
    out = []
    for weight in (400, 500, 600):
        data = base64.b64encode((DATA / "fonts" / f"manrope-{weight}-latin.woff2").read_bytes()).decode()
        out.append(f"@font-face{{font-family:'gately-ui';font-weight:{weight};src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    return "".join(out)


# The look gately shares with its website. The page and the panel each declare these once; the typeface is one variable.
TOKENS = ("--paper:#F1F1EE;--white:#FFFFFF;--dialog:#F8F8F6;--ink:#1B1D21;--ink-hover:#000000;--soft:#4A4D55;--muted:#6E7079;"
          "--line:rgba(27,29,33,.1);--hover:#E6E6E1;--passed:#2F8F5B;--waiting:#B7851A;--waiting-fill:#E9B949;--caught:#B0442C;"
          "--focus:#4F7BD9;--ease:cubic-bezier(.2,.7,.2,1);--out:cubic-bezier(.16,1,.3,1);"
          "--font-ui:'gately-ui',-apple-system,'Helvetica Neue',sans-serif;"
          "--font-mono:ui-monospace,'SF Mono',Menlo,Consolas,monospace")
TICK = {"pass": "<svg class='tk' viewBox='0 0 20 20' aria-hidden='true'><circle cx='10' cy='10' r='9' fill='currentColor' "
                "opacity='.14'/><path d='M6 10.2l2.6 2.6L14 7.4' fill='none' stroke='currentColor' stroke-width='1.8' "
                "stroke-linecap='round' stroke-linejoin='round'/></svg>",
        "fail": "<svg class='tk' viewBox='0 0 20 20' aria-hidden='true'><circle cx='10' cy='10' r='9' fill='currentColor' "
                "opacity='.14'/><path d='M7 7l6 6M13 7l-6 6' fill='none' stroke='currentColor' stroke-width='1.8' "
                "stroke-linecap='round'/></svg>"}


def gate(size=16, waiting=False):
    """gately's Arch mark, solid in its text's colour. The dot in the opening means gately waits for the person."""
    dot = "<circle cx='12' cy='14.05' r='2.25' fill='currentColor'/>" if waiting else ""
    return (f"<svg class='mark' viewBox='0 0 24 24' width='{size}' height='{size}' aria-hidden='true'><path fill='currentColor' "
            "transform='translate(3 4.82) scale(.032847) translate(-238 -300)' "
            f"d='M238 318Q512 366 786 318L770 404Q512 446 254 404ZM330 300h84v437h-84zM610 300h84v437h-84z'/>{dot}</svg>")


# Shared by the page and the panel (the panel lives in a shadow root, so it needs its own copy).
GLANCE_CSS = """
b,strong{font-weight:600}
code{font:400 .92em/1.45 var(--font-mono);background:var(--paper);border:1px solid var(--line);border-radius:6px;padding:1px 4px;overflow-wrap:anywhere;color:var(--ink)}
.glance{background:var(--white);border:1px solid var(--line);border-radius:14px;padding:4px 24px}
.glance>h2,.glance>summary{font-size:15px;font-weight:600;color:var(--ink);margin:16px 0 4px}
.g{display:grid;grid-template-columns:168px minmax(0,1fr);gap:4px 20px;padding:16px 0;border-top:1px solid var(--line)}
.glance>h2+.g,.glance>summary+.g{border-top:0}
.g h3{font-size:14px;font-weight:500;line-height:1.5;margin:0;color:var(--muted)}.g h3 .n{font-weight:400;margin-left:8px;font-variant-numeric:tabular-nums}
.gb{font-size:15px;line-height:1.5;color:var(--ink);min-width:0}.gb p{margin:0 0 8px}
.gb ul,.gb ol{margin:0;padding:0;list-style:none}.gb li{margin:0 0 8px;padding-left:24px;position:relative}
.gb ul ul{margin-top:8px}
.dots li::before{content:'';position:absolute;left:8px;top:.7em;width:6px;height:6px;border-radius:50%;background:var(--muted)}
.tag{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.fine{font-size:14px;color:var(--soft);margin-top:4px!important}
.res li{padding-left:28px}.res .tk{position:absolute;left:0;top:2px;width:20px;height:20px}
.res .pass .tk{color:var(--passed)}.res .fail .tk{color:var(--caught)}
.flow{display:flex;flex-direction:column;align-items:flex-start;gap:8px;margin-top:8px!important}
.flow li{margin:0;padding:4px 12px;background:var(--paper);border-radius:8px;font-size:14px;line-height:1.5}
.flow li.gate{display:flex;align-items:center;gap:8px;background:var(--ink);color:var(--white)}
.flow .mark{flex:none}
.plain{font-size:14px;color:var(--soft);margin:0 0 4px}
.hint-new{margin:8px 0 4px;padding:8px 12px;border-radius:10px;background:var(--paper);color:var(--ink);font-size:14px;line-height:1.5}
"""

PANEL_CSS = GLANCE_CSS + ":host{all:initial;" + TOKENS + "}" + """
*{box-sizing:border-box;font-family:var(--font-ui);margin:0}
.panel{position:fixed;top:0;right:0;bottom:0;width:__W__px;background:var(--dialog);color:var(--ink);border-left:1px solid var(--line);display:flex;flex-direction:column;z-index:2147483646;-webkit-font-smoothing:antialiased}
.top{padding:16px 20px 12px;border-bottom:1px solid var(--line);position:relative}
.top small{display:block;font-size:12px;color:var(--muted);font-weight:500;padding-right:56px}
.top h1{font-size:17px;font-weight:600;line-height:1.3;margin-top:4px}
.top h1 .mark{display:inline-block;vertical-align:-6px;margin:0 4px 0 -3px;color:var(--waiting)}
.top p{font-size:14px;color:var(--soft);margin-top:8px;line-height:1.5}
.fold{display:none;position:absolute;top:12px;right:16px;height:32px;padding:0 12px;border-radius:10px;border:1px solid var(--line);background:var(--white);font-size:13px;font-weight:500;color:var(--ink);cursor:pointer;transition:background-color .15s var(--ease)}
.fold:hover{background:var(--paper)}
.body{flex:1;overflow:auto;padding:8px 20px 20px}
.body>.glance{margin-top:16px;padding:4px 16px}.glance>summary{cursor:pointer;margin:12px 0 4px}
.panel .g{grid-template-columns:1fr;gap:4px;padding:12px 0}.panel .gb{font-size:14px}
h2{font-size:15px;font-weight:600;color:var(--ink);margin:24px 0 8px;display:flex;justify-content:space-between}
h2 span+span{font-weight:400;color:var(--muted);font-variant-numeric:tabular-nums}
.card{background:var(--white);border:1px solid var(--line);border-radius:14px;padding:12px 16px;margin-bottom:8px;transition:border-color .15s var(--ease)}
.card.light{padding:8px 12px;margin-bottom:8px;border-radius:12px}
.card.changed{border-color:var(--waiting)}
.card.loved{border-color:var(--passed)}.card.picked{border-color:var(--ink)}
.text{font-size:15px;line-height:1.5;color:var(--ink);overflow-wrap:anywhere}
.seg{display:grid;gap:8px;margin-top:8px}
.seg.n2{grid-template-columns:1fr 1fr}.seg.n3{grid-template-columns:1fr 1fr 1fr}
.seg button{height:36px;border-radius:10px;border:1px solid var(--line);background:var(--white);font-size:14px;font-weight:500;color:var(--ink);cursor:pointer;transition:background-color .15s var(--ease),transform .35s var(--out)}
.seg button:hover{background:var(--paper)}
.seg button:active{transform:scale(.97)}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
.seg button.on{background:var(--ink);border-color:var(--ink);color:var(--white)}
.seg button.on.change{background:var(--waiting-fill);border-color:var(--waiting-fill);color:var(--ink)}
.acts{display:block}.light .acts{display:flex;align-items:center;gap:8px;margin-top:8px}
.light .seg{display:inline-flex;gap:4px;margin:0}.light .seg button{height:32px;padding:0 12px;border-radius:9px;font-size:13px}
.light .seg button.on.keep{background:var(--paper);border-color:var(--line);color:var(--ink)}
.add{margin-left:auto;background:none;border:0;color:var(--muted);font-size:13px;text-decoration:underline;text-underline-offset:4px;cursor:pointer;padding:4px 2px;transition:color .15s var(--ease)}
.add:hover{color:var(--ink)}
.add[hidden],textarea[hidden]{display:none}
textarea{display:block;width:100%;min-height:64px;margin-top:8px;border:1px solid var(--line);border-radius:10px;padding:8px 12px;font-size:14px;line-height:1.5;color:var(--ink);resize:none;overflow:hidden;background:var(--white)}
.light textarea{min-height:52px;margin-top:8px;font-size:14px}
textarea::placeholder{color:var(--muted)}
.note{display:flex;gap:8px;align-items:flex-start}.note .n{flex:none;width:24px;height:24px;border-radius:50%;background:var(--ink);color:var(--white);font-size:12px;font-weight:500;display:grid;place-items:center;margin-top:2px}
.note .where{font-size:12px;color:var(--muted);margin-top:2px}.note .x{margin-left:auto;background:none;border:0;color:var(--muted);font-size:18px;cursor:pointer;line-height:1}
.hint{font-size:14px;color:var(--soft);line-height:1.5}
.mode{display:inline-flex;align-items:center;gap:8px;font-size:13px;font-weight:500;padding:4px 12px;border-radius:10px;border:1px solid var(--line);background:var(--white);cursor:pointer;color:var(--ink);margin-left:4px;transition:background-color .15s var(--ease)}
.mode.on{background:var(--ink);color:var(--white);border-color:var(--ink)}
.foot{border-top:1px solid var(--line);padding:12px 20px 16px;background:var(--dialog)}
.count{font-size:14px;color:var(--soft);margin-bottom:8px;font-weight:500}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:8px}.what{margin:8px 2px 0;font-size:12px;line-height:1.5;color:var(--soft)}.what b{color:var(--ink);font-weight:600}.row2 button{height:44px;font-size:15px}
.ghost.back:disabled,.fin:disabled{opacity:.45;cursor:default;transform:none}
.link{display:block;margin:8px auto 0;background:none;border:0;color:var(--muted);font-size:12px;text-decoration:underline;text-underline-offset:4px;cursor:pointer;transition:color .15s var(--ease)}
.link:hover{color:var(--ink)}
.fin{height:44px;border:0;border-radius:12px;background:var(--ink);color:var(--white);font-size:15px;font-weight:500;cursor:pointer;transition:background-color .15s var(--ease),transform .35s var(--out)}
.fin:hover:not(:disabled){background:var(--ink-hover)}
.ghost{height:44px;border:1px solid var(--line);border-radius:12px;background:var(--white);font-size:15px;font-weight:500;cursor:pointer;color:var(--ink);transition:background-color .15s var(--ease),transform .35s var(--out)}
.ghost:hover:not(:disabled){background:var(--paper)}
.fin:active:not(:disabled),.ghost:active:not(:disabled){transform:scale(.97)}
.done{margin-top:8px;padding:12px 16px;border-radius:12px;background:var(--white);border:1px solid var(--line);color:var(--ink);font-size:14px;line-height:1.5;display:none}
.pin{position:absolute;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50% 50% 50% 3px;background:var(--waiting-fill);color:var(--ink);border:2px solid var(--white);font-size:12px;font-weight:500;display:grid;place-items:center;box-shadow:0 3px 8px rgba(27,29,33,.25);z-index:2147483645;pointer-events:none}
.pick{font-size:12px;color:var(--muted);margin-top:4px}
.pick.clash,.pick.liked{display:flex;align-items:center;gap:8px;color:var(--ink);font-weight:500}
.pick.clash::before,.pick.liked::before{content:'';flex:none;width:8px;height:8px;border-radius:50%}
.pick.clash::before{background:var(--caught)}.pick.liked::before{background:var(--passed)}
@media (max-width:1000px){.panel{width:100%;top:auto;height:62vh;border-left:0;border-top:1px solid var(--line);box-shadow:0 -8px 24px rgba(27,29,33,.08)}
.fold{display:block;top:8px}.top{padding:8px 16px;min-height:48px}.top small{display:none}
.top h1{font-size:16px;padding-right:72px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.top p{margin-top:4px;font-size:12px}
.body{padding:4px 16px 16px}.foot{padding:8px 16px 12px}.count{margin-bottom:8px}.row2 button{font-size:14px}
.what{font-size:12px}.link{display:none}
.panel.folded{height:auto}.panel.folded .body,.panel.folded .top p,.panel.folded .what{display:none}}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""

PANEL_JS = r"""
(function(){
var S=__SUMMARY__, MODE=__MODE__, GATE=__GATE__, KEY='gately-review-'+S.run+'-'+S.step;
var st={decisions:{},notes:[],overall:''};try{var saved=JSON.parse(localStorage.getItem(KEY)||'null');if(saved)st=saved;else if(S.restore)st=restored(S.restore)}catch(e){}
// A choice that was not confirmed, shown again when this browser has nothing stored for the page (a new server).
function restored(c){var s={decisions:{},notes:[],overall:c.overall||''};c.items.forEach(function(it){if(it.decision||it.note)s.decisions[it.section+':'+it.index]={decision:it.decision,note:it.note}});c.notes.forEach(function(n){s.notes.push({x:n.x,y:n.y,fx:n.fx,fy:n.fy,selector:n.selector,element_text:n.element_text,image:n.image,frame:n.frame,label:n.element_text?'"'+n.element_text.slice(0,40)+'"':'Your note',text:n.text})});return s}
var commenting=false;
var host=document.createElement('div');host.setAttribute('data-gately-panel','');['keydown','keyup','keypress'].forEach(function(k){host.addEventListener(k,function(e){e.stopPropagation()})});document.documentElement.appendChild(host);var root=host.attachShadow({mode:'open'});
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function store(){try{localStorage.setItem(KEY,JSON.stringify(st))}catch(e){}}
function grow(t){t.style.height='auto';t.style.height=(t.scrollHeight+2)+'px'}
function words(n,one){return n+' '+one+(n===1?'':'s')}
var PICK=!!(S.directions&&S.directions.length), PLACE=S.has_design?'the design':'the page';
// Directions must be picked; every other item starts as Keep, so only changes need a click.
var sections=[];
if(PICK)sections.push({key:'direction',title:'Directions',sub:'Pick one, or say what to take from each',opts:['pick','skip'],labels:{pick:'Pick this',skip:'Not this'},items:S.directions,def:null});
if(S.choices&&S.choices.length)sections.push({key:'choice',title:'Design choices',opts:['love','keep','change'],labels:{love:'Love it',keep:'Keep',change:'Change'},items:S.choices,def:'keep'});
if(S.criteria&&S.criteria.length)sections.push({key:'criterion',title:'What you get',opts:['keep','change'],labels:{keep:'Keep',change:'Change'},items:S.criteria,def:'keep'});
if(S.states&&S.states.length)sections.push({key:'state',title:'What happens in each case',sub:'Cases it must handle. Press Change if one is missing or wrong.',opts:['keep','change'],labels:{keep:'Keep',change:'Change'},items:S.states,def:'keep'});
if(S.checks&&S.checks.length)sections.push({key:'check',title:'Commands gately will run',opts:['keep','change'],labels:{keep:'Keep',change:'Change'},items:S.checks,def:'keep'});
var defs={},secs={};sections.forEach(function(sec){secs[sec.key]=sec;sec.items.forEach(function(it,i){defs[sec.key+':'+i]=sec.def})});
function dec(id){var d=st.decisions[id];return d&&d.decision?d.decision:defs[id]}
function note(id){return(st.decisions[id]||{}).note||''}
var html='<style>'+__CSS__+'</style><div class="layer"></div><aside class="panel" aria-label="Your review"><div class="top"><button type="button" class="fold" aria-expanded="true">Hide</button>'+(MODE==='screens'?'':'<small>'+esc(S.kind_label)+'</small>')+'<h1>'+GATE+esc(MODE==='screens'?'Your decision':S.title)+'</h1><p>'+(PICK?'Pick one look, or say what to take from each.':'Everything starts as Keep. Press Change only where something should change.')+'</p>'+(PICK&&S.goal?'<p>'+esc(S.goal)+'</p>':'')+'</div><div class="body">'+(S.glance_panel||'');
var hinted=!S.hint;
sections.forEach(function(sec){html+='<h2><span>'+esc(sec.title)+'</span><span>'+sec.items.length+'</span></h2>'+(sec.sub?'<p class="hint" style="margin:-2px 0 8px">'+esc(sec.sub)+'</p>':'')+(!hinted&&sec.def?(hinted=true,'<p class="hint-new">'+esc(S.hint)+'</p>'):'');sec.items.forEach(function(it,i){var id=sec.key+':'+i;html+='<div class="card'+(sec.def?' light':'')+'" data-id="'+id+'"><div class="text">'+(it.command?'<p class="plain">gately will run this exact command on your Mac. '+(it.tag==='a check you approved before'?'You approved it before.':'You have not approved it before.')+'</p>':'')+(it.html||esc(it.text))+'</div>'+(it.tag&&!it.command?'<div class="pick'+(/^Clashes/.test(it.tag)?' clash':/^Matches/.test(it.tag)?' liked':'')+'">'+esc(it.tag)+'</div>':'')+'<div class="acts"><div class="seg n'+sec.opts.length+'" role="group" aria-label="Your decision">'+sec.opts.map(function(o){return '<button type="button" data-o="'+o+'" class="'+o+'" aria-pressed="false">'+esc(sec.labels[o])+'</button>'}).join('')+'</div>'+(sec.def?'<button type="button" class="add">Add a note</button>':'')+'</div><textarea'+(sec.def?' hidden':'')+' placeholder="'+(sec.def?'Your note':'What to take from it, or what to change')+'" aria-label="Note on '+esc(it.text.slice(0,40))+'"></textarea></div>'})});
if(S.notes_hint)html+='<h2><span>Notes on '+PLACE+'</span><span class="nc">0</span></h2><p class="hint"><b>'+esc(S.notes_hint)+'</b> anywhere on '+PLACE+(MODE==='directions'?' (inside any direction)':'')+' to pin a note there. The Option key is next to the Command key. Plain clicks use the design as normal. <button type="button" class="mode">Comment mode: off</button></p><div class="notes"></div>';
html+='<h2><span>Anything else</span></h2><textarea class="overall" placeholder="Overall thoughts, or what to do next"></textarea></div><div class="foot"><div class="count" aria-live="polite"></div><div class="row2"><button type="button" class="ghost back">Send back</button><button type="button" class="fin ok">Approve and continue</button></div><p class="what"></p><button type="button" class="link copy">Copy my notes to paste into your AI chat</button><div class="done" role="status"></div></div></aside>';
root.innerHTML=html;
var layer=root.querySelector('.layer'),panel=root.querySelector('.panel');
function paint(card){var id=card.dataset.id,d=dec(id),n=note(id);card.querySelectorAll('.seg button').forEach(function(b){var on=b.dataset.o===d;b.classList.toggle('on',on);b.setAttribute('aria-pressed',on?'true':'false')});card.classList.toggle('changed',d==='change');card.classList.toggle('loved',d==='love');card.classList.toggle('picked',d==='pick');var ta=card.querySelector('textarea'),add=card.querySelector('.add');if(add){var open=d==='change'||!!n.trim()||!!card.__writing;ta.hidden=!open;add.hidden=open;ta.placeholder=d==='change'?'What should change?':'Your note'}if(!ta.hidden)grow(ta)}
root.querySelectorAll('.card[data-id]').forEach(function(card){var id=card.dataset.id,sec=secs[id.split(':')[0]],ta=card.querySelector('textarea'),add=card.querySelector('.add');ta.value=note(id);
card.querySelectorAll('.seg button').forEach(function(b){b.onclick=function(){var dd=st.decisions[id]||{},o=b.dataset.o;if(sec.def){dd.decision=(o!=='keep'&&dec(id)===o)?'keep':o}else{dd.decision=dd.decision===o?null:o;if(o==='pick'&&dd.decision==='pick'){Object.keys(st.decisions).forEach(function(k){if(k!==id&&k.indexOf('direction:')===0&&st.decisions[k].decision==='pick')st.decisions[k].decision=null});root.querySelectorAll('.card[data-id^="direction:"]').forEach(function(c){if(c!==card)paint(c)})}}st.decisions[id]=dd;store();paint(card);count();if(dd.decision==='change')ta.focus()}});
if(add)add.onclick=function(){card.__writing=true;paint(card);ta.focus()};
ta.addEventListener('input',function(){var dd=st.decisions[id]||{};dd.note=ta.value;st.decisions[id]=dd;store();grow(ta);count()});
ta.addEventListener('blur',function(){if(add&&!ta.value.trim()){card.__writing=false;paint(card)}});
setTimeout(function(){paint(card)},0)});
var ov=root.querySelector('.overall');ov.value=st.overall||'';ov.addEventListener('input',function(){st.overall=ov.value;store();grow(ov);count()});setTimeout(function(){grow(ov)},0);
var fold=root.querySelector('.fold');fold.onclick=function(){var f=!panel.classList.contains('folded');panel.classList.toggle('folded',f);fold.textContent=f?'Show':'Hide';fold.setAttribute('aria-expanded',f?'false':'true');if(f)document.documentElement.setAttribute('data-gately-folded','');else document.documentElement.removeAttribute('data-gately-folded')};
function selector(el){var parts=[];while(el&&el.nodeType===1&&el!==document.body&&parts.length<5){var s=el.tagName.toLowerCase();if(el.id){parts.unshift(s+'#'+el.id);break}var c=(el.getAttribute('class')||'').trim().split(/\s+/).filter(Boolean).slice(0,2);if(c.length)s+='.'+c.join('.');parts.unshift(s);el=el.parentElement}return parts.join(' > ')}
function drawNotes(){var box=root.querySelector('.notes');if(!box)return;layer.innerHTML='';box.innerHTML='';document.querySelectorAll('iframe').forEach(function(f){try{f.contentDocument.querySelectorAll('.gately-pin').forEach(function(x){x.remove()})}catch(e){}});st.notes.forEach(function(n,i){if(n.frame){var f=[].filter.call(document.querySelectorAll('iframe'),function(x){return x.getAttribute('title')===n.frame})[0];try{var d=f.contentDocument,de=d.documentElement;var q=d.createElement('div');q.className='gately-pin';q.style.left=(n.fx*de.scrollWidth)+'px';q.style.top=(n.fy*de.scrollHeight)+'px';q.textContent=i+1;d.body.appendChild(q)}catch(e){}}else{var p=document.createElement('div');p.className='pin';p.style.left=n.x+'px';p.style.top=n.y+'px';p.textContent=i+1;layer.appendChild(p)}var c=document.createElement('div');c.className='card';c.innerHTML='<div class="note"><span class="n">'+(i+1)+'</span><div style="flex:1"><div class="where">'+esc(n.label)+'</div></div><button class="x" title="Remove note" aria-label="Remove note">&times;</button></div><textarea placeholder="What do you think about this part?"></textarea>';var ta=c.querySelector('textarea');ta.value=n.text||'';ta.addEventListener('input',function(){n.text=ta.value;store();grow(ta);count()});c.querySelector('.x').onclick=function(){st.notes.splice(i,1);store();drawNotes()};box.appendChild(c);setTimeout(function(){grow(ta)},0)});var nc=root.querySelector('.nc');if(nc)nc.textContent=st.notes.length;count()}
function tally(){var t={changes:0,notes:0,picked:0};Object.keys(defs).forEach(function(id){var d=dec(id);if(d==='change')t.changes++;else if(note(id).trim())t.notes++;if(d==='pick')t.picked++});t.notes+=st.notes.filter(function(n){return(n.text||'').trim()}).length+((st.overall||'').trim()?1:0);return t}
function count(){var t=tally(),all=t.changes+t.notes,mine=words(t.notes,'note')+', '+words(t.changes,'change');root.querySelector('.count').textContent=(PICK?(t.picked?'Look picked. ':'No look picked yet. '):'')+(all?mine:PICK?'No notes yet.':'No notes or changes: everything is kept as shown.');var o=root.querySelector('.ok');if(o){if(S.step==='pick-look'){o.disabled=sent||!t.picked;o.textContent=t.picked?'Approve my pick':'Pick a look to approve'}else{o.textContent='Approve and continue'}}var w=root.querySelector('.what');if(w)w.innerHTML=S.step==='pick-look'?'<b>Approve my pick</b>: the design is made in the look you picked, with your notes. <b>Send back</b>: three new directions, made with your notes. After either button, a small gately window opens for you to confirm.':S.builds_later===false?'<b>Approve</b>: finish. Notes are kept on record only, nothing after this changes the code. <b>Send back</b>: the build is fixed with your notes and shown to you again. After either button, a small gately window opens for you to confirm.':'<b>Approve</b>: carry on'+(all?', and your notes and changes get made in the next steps':'')+'. <b>Send back</b>: this step is redone with '+(all?'your notes and changes':'what you type in the small gately window')+', and shown to you again first. After either button, a small gately window opens for you to confirm.'}
var mode=root.querySelector('.mode');if(mode)mode.onclick=function(){commenting=!commenting;mode.classList.toggle('on',commenting);mode.textContent=commenting?'Comment mode: on':'Comment mode: off'};
function addNote(n){st.notes.push(n);store();drawNotes();var areas=root.querySelectorAll('.notes textarea');if(areas.length){areas[areas.length-1].focus();areas[areas.length-1].scrollIntoView({block:'center'})}}
function frameNote(f,d,e){var de=d.documentElement,el=e.target;var fx=e.pageX/Math.max(de.scrollWidth,1),fy=e.pageY/Math.max(de.scrollHeight,1);var text=((el.innerText||el.alt||(el.getAttribute&&el.getAttribute('aria-label'))||'')+'').trim().replace(/\s+/g,' ').slice(0,80);var name=f.getAttribute('title')||'the design';addNote({frame:name,x:e.pageX,y:e.pageY,fx:Math.round(fx*1000)/1000,fy:Math.round(fy*1000)/1000,selector:selector(el),element_text:text,image:name,label:name+': '+(text?'"'+text.slice(0,40)+'"':selector(el))+', '+Math.round(fx*100)+'% across, '+Math.round(fy*100)+'% down',text:''})}
function hookFrames(){document.querySelectorAll('iframe').forEach(function(f){function attach(){var d;try{d=f.contentDocument}catch(e){return}if(!d||!d.documentElement||d.__gately)return;d.__gately=true;var s=d.createElement('style');s.textContent='.gately-pin{position:absolute;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50% 50% 50% 3px;background:#E9B949;color:#1B1D21;border:2px solid #fff;font:500 12px sans-serif;display:grid;place-items:center;box-shadow:0 3px 8px rgba(0,0,0,.25);z-index:2147483647;pointer-events:none}';(d.head||d.documentElement).appendChild(s);d.addEventListener('click',function(e){if(!(commenting||e.altKey))return;e.preventDefault();e.stopPropagation();frameNote(f,d,e)},true);drawNotes()}f.addEventListener('load',attach);attach()})}
hookFrames();
document.addEventListener('click',function(e){if(!S.has_design||!(commenting||e.altKey))return;if(e.target&&e.target.tagName==='IFRAME')return;var path=e.composedPath();if(path.indexOf(host)!==-1)return;e.preventDefault();e.stopPropagation();var el=path[0]&&path[0].nodeType===1?path[0]:e.target;var img=el.closest&&el.closest('[data-gately-image]');var r=img?img.getBoundingClientRect():null;var de=document.documentElement;var fx=r?(e.clientX-r.left)/r.width:e.pageX/Math.max(de.scrollWidth,1),fy=r?(e.clientY-r.top)/r.height:e.pageY/Math.max(de.scrollHeight,1);var text=img?'':((el.innerText||el.alt||el.getAttribute('aria-label')||'').trim().replace(/\s+/g,' ').slice(0,80));var label=(text?'"'+text.slice(0,40)+'"':(img?img.getAttribute('data-gately-image'):selector(el)))+', '+Math.round(fx*100)+'% across, '+Math.round(fy*100)+'% down';st.notes.push({x:e.pageX,y:e.pageY,fx:Math.round(fx*1000)/1000,fy:Math.round(fy*1000)/1000,selector:img?null:selector(el),element_text:text,image:img?img.getAttribute('data-gately-image'):null,label:label,text:''});store();drawNotes();var areas=root.querySelectorAll('.notes textarea');if(areas.length){areas[areas.length-1].focus();areas[areas.length-1].scrollIntoView({block:'center'})}},true);
function payload(){var items=[];sections.forEach(function(sec){sec.items.forEach(function(it,i){var id=sec.key+':'+i;items.push({section:sec.key,index:i,text:it.text,decision:dec(id)||null,note:note(id).trim()})})});return{gately_review:1,run:S.run,step:S.step,page:S.page||null,saved_at:new Date().toISOString(),items:items,notes:st.notes.filter(function(n){return(n.text||'').trim()}).map(function(n){return{type:'change',text:n.text.trim(),fx:n.fx,fy:n.fy,x:n.x,y:n.y,selector:n.selector,element_text:n.element_text,image:n.image,frame:n.frame||null}}),overall:(st.overall||'').trim()}}
var DONE={'approved':'Done: approved. The run goes on. You can close this page.','sent back':'Done: sent back. The assistant makes your changes, then shows you again. You can close this page.','not confirmed':'Not confirmed in the gately window, so nothing changed. When you are ready, ask your AI to run gately ask again.','no decision':'No answer came from the gately window, so nothing changed. When you are ready, ask your AI to run gately ask again.'};
function follow(box){var tries=0;(function poll(){fetch('../state').then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(st){if(st.ask&&st.ask.step===S.step&&DONE[st.ask.outcome]){box.textContent=DONE[st.ask.outcome];return}if(st.step!==S.step||(st.status!=='waiting'&&st.status!=='stopped')){box.textContent='Done: gately has your decision and the run has moved on. You can close this page.';return}if(++tries<900)setTimeout(poll,2000)}).catch(function(){box.textContent='This page lost touch with gately. Ask your AI what happened: it runs gately ask --wait.'})})()}
var sent=false;function lock(on){sent=on;root.querySelector('.ok').disabled=on;root.querySelector('.back').disabled=on;if(!on)count()}
function decide(which){if(sent)return;var p=payload();p.decision=which;var box=root.querySelector('.done');box.style.display='block';
if(location.protocol==='http:'){lock(true);fetch('../decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(p)}).then(function(r){if(r.status===409){lock(false);box.textContent='This page is out of date, so gately did not take this choice. Use the newest gately page. If you cannot find it, ask your AI to run gately ask again.';return}if(!r.ok)throw 0;box.textContent='Your choice ('+(which==='approve'?'Approve':'Send back')+') is with gately. Now confirm it in the small gately window that opens.';follow(box)}).catch(function(){lock(false);box.textContent='Could not reach gately. Is the run still waiting for you?'})}
else{var b=new Blob([JSON.stringify(p,null,2)],{type:'application/json'});var a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='gately-review-'+S.run+'-'+S.step+'.json';document.body.appendChild(a);a.click();a.remove();box.textContent=S.look_only?'Your notes are saved in your Downloads folder. This page cannot approve or send back. Next, ask your AI to run gately notes import, then gately ask. Your notes go with the run: you decide on the page that opens, and the gately window lists your notes before you approve.':'Saved. Now choose '+(which==='approve'?'Approve':'Send back')+' in the gately dialog.'}}
root.querySelector('.ok').onclick=function(){decide('approve')};root.querySelector('.back').onclick=function(){decide('sendback')};
root.querySelector('.copy').onclick=function(){var p=payload();var t='Review of '+S.run+' ('+S.step+'):\n'+p.items.filter(function(x){return(x.decision&&x.decision!=='keep')||x.note}).map(function(x){return '- '+x.section+' "'+x.text.slice(0,60)+'": '+(x.decision||'')+(x.note?' ('+x.note+')':'')}).join('\n')+(p.notes.length?'\nNotes on '+PLACE+':\n'+p.notes.map(function(n,i){return (i+1)+'. '+n.text}).join('\n'):'')+(p.overall?'\nOverall: '+p.overall:'');navigator.clipboard.writeText(t)};
drawNotes();count();
})();
"""


def short_title(goal_md, request, limit=TITLE_LIMIT):
    """A short heading: the request's first sentence when it is short (the owner's own words), else the goal's,
    without asides in brackets, cut at a clause break that leaves enough to read, or at a word; never mid-word."""
    asked = _sentence(request)
    if asked and len(asked) <= limit:
        return asked
    sentence = _sentence(goal_md) or asked
    if not sentence:
        return "Review"
    if len(sentence) <= limit:
        return sentence
    window = sentence[:limit + 1]
    breaks = [m.start() for m in re.finditer(r"[,;:]\s|\s[-–—]\s", window) if m.start() >= 40]
    if breaks:
        return sentence[:breaks[-1]].rstrip(" ,;:-–—")
    cut = window.rfind(" ")
    if cut < 20:
        cut = limit
    return sentence[:cut].rstrip(" ,;:-–—.") + "…"


def _sentence(md):
    text = _clean(_first_paragraph(md or ""))
    return re.split(r"(?<=[.!?])\s+(?=\S)", text, maxsplit=1)[0].rstrip(" .") if text else ""


def _first_paragraph(md):
    lines = []
    for line in str(md).splitlines():
        if not line.strip() or re.match(r"^\s{0,3}#{1,6}\s", line):
            if lines:
                break
            continue
        if lines and re.match(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+", line):
            break
        lines.append(line)
    return " ".join(lines)


def _clean(text):
    text = markdown.plain(text)
    for _ in range(2):
        text = re.sub(r"\s*\([^()]*\)", "", text)
    return " ".join(re.sub(r"\s+([,;:.!?])", r"\1", text).split())


def _no_label(text):
    """'AC1: does X' -> 'does X': the page lists them with ticks, not numbers."""
    return re.sub(r"^\s*AC\d+\s*[:.)-]\s*", "", str(text))


def _lead(md, limit=420):
    """The opening paragraph of a section, when it opens with one (not a list or code)."""
    para = _first_paragraph(md or "")
    if not para or re.match(r"^\s*(?:[-*+>|]|\d{1,9}[.)]\s|```|~~~)", para):
        return ""
    if len(para) > limit:
        para = para[:limit].rsplit(" ", 1)[0] + "…"
    return f"<p>{markdown.inline(para)}</p>"


def prepare(summary, has_design=False):
    """The page's data: a short title, and each item's text as safe HTML (its plain text stays for the review)."""
    s = json.loads(json.dumps(summary))
    s["title"] = short_title(s.get("goal_md", ""), s.get("request", ""))
    s["has_design"] = bool(has_design)
    s["notes_hint"] = "Hold ⌥ Option and click" if has_design else ""
    s["hint"] = ("If something is wrong, press Change and say what you want instead."
                 if profile.beginner() else "")
    for key in ("criteria", "states", "choices", "directions"):
        for it in s.get(key) or []:
            it["html"] = markdown.inline(_no_label(it["text"]) if key == "criteria" else it["text"])
    for it in s.get("checks") or []:
        it["html"] = f"<code>{html.escape(it['text'])}</code>" if it.get("command") else html.escape(it["text"])
    return s


def glance(s, in_panel=False):
    """What the run proposes and what approving starts, in plain words. What you get and the commands are not here:
    they are cards in the panel, so each item shows once."""
    e = html.escape
    rows = []
    def row(title, body, count=None):
        n = f"<span class='n'>{count}</span>" if count is not None else ""
        rows.append(f"<div class='g'><h3>{e(title)}{n}</h3><div class='gb'>{body}</div></div>")

    lead = _lead(s.get("direction_md"))
    if lead:
        row("The look" if s.get("direction_label") == "Chosen direction" else "How it will be done", lead)
    if s.get("files"):
        row("Files it may change", "<ul class='dots'>" + "".join(f"<li><code>{e(p)}</code></li>" for p in s["files"])
            + "</ul><p class='fine'>gately refuses the work if any other file changes.</p>", len(s["files"]))
    if any(it.get("command") for it in s.get("checks") or []):
        row("Commands gately will run", "<p>They are listed in the decision panel, each with Keep and Change.</p><p class='fine'>"
            "Only these, and only after you approve this exact plan. gately records what each one really returns.</p>")
    if s.get("results"):
        passed = sum(1 for r in s["results"] if r.get("status") == "pass")
        items = "".join(f"<li class='{'pass' if r.get('status') == 'pass' else 'fail'}'>"
                        f"{TICK['pass' if r.get('status') == 'pass' else 'fail']}{e(r['id'])}: "
                        f"{e(r.get('status', ''))} <span class='tag'>{e(str(r.get('seconds', '')))} s</span></li>"
                        for r in s["results"])
        row("Check results", f"<ul class='res'>{items}</ul><p class='fine'>{passed} passed, "
            f"{len(s['results']) - passed} did not.</p>")
    if s.get("out_of_scope_md"):
        row("Not in this run", f"<div class='dots'>{markdown.render(s['out_of_scope_md'], shift=3)}</div>")
    if s.get("next"):
        steps = s["next"]
        flow = "".join(f"<li class='gate'>{gate()}You decide again: {e(x['title'])}</li>" if x["type"] == "gate"
                       else f"<li>{e(x['title'])}</li>" for x in steps)
        if steps[-1]["type"] != "gate":
            flow += "<li>Done</li>"
        button = "Approve my pick" if s.get("step") == "pick-look" else "Approve and continue"
        row("When you approve", f"<p>Press <b>{button}</b>, then confirm in the small gately window. Then:</p>"
            f"<ul class='flow'>{flow}</ul>")
    if not rows:
        return ""
    if in_panel:
        return "<details class='glance' open><summary>At a glance</summary>" + "".join(rows) + "</details>"
    return ("<section class='glance' aria-labelledby='glance-h'><h2 id='glance-h'>At a glance</h2>" + "".join(rows)
            + "</section>")


def _panel(summary, mode):
    data = {k: v for k, v in summary.items() if not k.endswith("_md")}
    safe = json.dumps(data).replace("<", "\\u003c")
    # The page data goes in last, so words such as __MODE__ in a request are never replaced inside it.
    js = (PANEL_JS.replace("__GATE__", json.dumps(gate(24, waiting=True))).replace("__MODE__", json.dumps(mode))
          .replace("__CSS__", json.dumps(PANEL_CSS.replace("__W__", str(PANEL)))).replace("__SUMMARY__", safe))
    return (f"<style>{_fonts()}html{{margin-right:{PANEL}px!important}}@media (max-width:1000px){{html{{margin-right:0!important;"
            "margin-bottom:62vh!important}html[data-gately-folded]{margin-bottom:120px!important}}</style>"
            f"<script>{js}</script>")


def page_path(run, step_id, look_only=False):
    # gately review's page has its own file, so a page that waits for a decision keeps its page id
    return run.artifacts / (f"notes-only-{step_id}.html" if look_only else f"review-{step_id}.html")


PAGE_CSS = GLANCE_CSS + ":root{" + TOKENS + "}" + """
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 var(--font-ui);-webkit-font-smoothing:antialiased}
a{color:var(--ink);text-underline-offset:4px}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
main{max-width:1400px;margin:0 auto;padding:32px 32px 80px}main.read{max-width:920px}
.hd small{display:block;font-size:13px;color:var(--soft);font-weight:500}
.hd h1{font-size:28px;line-height:1.2;font-weight:600;letter-spacing:-.02em;margin:8px 0;text-wrap:balance}
.asked{margin:0 0 24px;color:var(--soft);font-size:14px;line-height:1.6;max-width:72ch}.asked b{color:var(--ink)}
h1{font-size:22px;line-height:1.25;font-weight:600;letter-spacing:-.02em;margin:0}
.sub{color:var(--soft);margin:4px 0 16px;font-size:14px}h2{font-size:17px;font-weight:600;margin:32px 0 8px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;align-items:stretch}
figure{margin:0;background:var(--white);border:1px solid var(--line);border-radius:14px;padding:8px;display:flex;flex-direction:column}
figure img{width:100%;aspect-ratio:4/3;object-fit:contain;border-radius:6px;background:var(--paper)}
figure iframe{width:100%;aspect-ratio:3/4;border:0;border-radius:6px;background:var(--white)}
figcaption{font-size:14px;color:var(--soft);padding:8px 4px 2px;display:flex;justify-content:space-between;gap:8px}
figcaption a{color:var(--ink);font-weight:500}
details.report{background:var(--white);border:1px solid var(--line);border-radius:14px;margin:0 0 8px}
details.report>summary{list-style:none;cursor:pointer;padding:16px;display:flex;align-items:center;gap:12px;font-weight:600}
details.report>summary::-webkit-details-marker{display:none}
details.report>summary::before{content:'';width:8px;height:8px;border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);transform:rotate(-45deg);transition:transform .15s var(--out);flex:none;margin:0 2px}
details.report[open]>summary::before{transform:rotate(45deg)}
details.report>summary:focus-visible{border-radius:14px}
.size{margin-left:auto;font-weight:400;color:var(--muted);font-size:14px;font-variant-numeric:tabular-nums}
.md{padding:4px 24px 20px;border-top:1px solid var(--line);overflow-wrap:anywhere}
.md h3{font-size:17px;margin:16px 0 8px;line-height:1.3}.md h4{font-size:15px;margin:20px 0 8px}.md h5,.md h6{font-size:14px;margin:16px 0 4px}
.md p{margin:8px 0}.md ul,.md ol{margin:8px 0;padding-left:24px}.md li{margin:4px 0}.md li>ul,.md li>ol{margin:4px 0}
.md pre{background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:8px 12px;overflow:auto}
.md pre code{background:none;border:0;padding:0;font-size:14px;overflow-wrap:normal}
.md blockquote{margin:8px 0;padding:2px 16px;border-left:2px solid var(--line);color:var(--soft)}
.md hr{border:0;border-top:1px solid var(--line);margin:16px 0}
.table{overflow-x:auto}.md table{border-collapse:collapse;font-size:14px;margin:8px 0}
.md th,.md td{border:1px solid var(--line);padding:8px;text-align:left;vertical-align:top}.md th{background:var(--paper);font-weight:500}
.cut{background:var(--paper);color:var(--ink);padding:8px 12px;border-radius:10px;font-size:14px;margin-top:16px}
.cut a{color:var(--ink);font-weight:500}
@media (max-width:720px){main{padding:20px 20px 64px}.hd h1{font-size:24px}.glance{padding:4px 16px}
.g{grid-template-columns:1fr;gap:8px}.md{padding:4px 16px 16px}details.report>summary{padding:12px 16px}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
"""


def image_src(path, limit=1_500_000):
    path = Path(path)
    if path.is_file() and path.stat().st_size <= limit:
        kind = "png" if path.read_bytes()[:4] == b"\x89PNG" else "jpeg"
        return f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()
    return path.as_uri()


def _shell(title, body, summary, mode, main_class=""):
    cls = f" class='{main_class}'" if main_class else ""
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta http-equiv='Content-Security-Policy' content=\"{CSP}\">"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title><style>"
            f"{_fonts()}{PAGE_CSS}</style></head><body><main{cls}>{body}</main>{_panel(summary, mode)}</body></html>")


# Runs before the design's own scripts: keys typed in gately's panel (a space in a note) never reach the design's
# keyboard shortcuts, whether the design listens on window, document or body, in either phase, or via onkeydown.
KEY_GUARD = ("<script>(function(){var K={keydown:1,keyup:1,keypress:1},add=EventTarget.prototype.addEventListener,"
             "rem=EventTarget.prototype.removeEventListener,wrapped=new WeakMap();"
             "function ours(e){var p=e.composedPath?e.composedPath():[];for(var i=0;i<p.length;i++){var n=p[i];"
             "if(n&&n.hasAttribute&&n.hasAttribute('data-gately-panel'))return true}return false}"
             "function top(o){return o===window||o===document||o===document.documentElement||o===document.body}"
             "EventTarget.prototype.addEventListener=function(type,fn,opt){if(K[type]&&fn&&top(this)){var w=wrapped.get(fn);"
             "if(!w){w=function(e){if(ours(e))return;return typeof fn==='function'?fn.call(this,e):fn.handleEvent(e)};"
             "wrapped.set(fn,w)}return add.call(this,type,w,opt)}return add.call(this,type,fn,opt)};"
             "EventTarget.prototype.removeEventListener=function(type,fn,opt){return rem.call(this,type,(fn&&wrapped.get(fn))||fn,opt)}"
             "})()</script>")


def build_mockup(run, step_id, mockup, summary):
    s = prepare(summary, has_design=True)
    s["glance_panel"] = glance(s, in_panel=True)
    text = Path(mockup).read_text(encoding="utf-8")
    meta = f'<meta http-equiv="Content-Security-Policy" content="{CSP}">' + KEY_GUARD
    text = re.sub(r"(?i)(<head[^>]*>)", lambda m: m.group(1) + meta, text, count=1) if re.search(r"(?i)<head", text) else meta + text
    panel = _panel(s, "mockup")
    text = re.sub(r"(?i)</body>", lambda m: panel + m.group(0), text, count=1) if re.search(r"(?i)</body>", text) else text + panel
    out = page_path(run, step_id, summary.get("look_only"))
    atomic_write(out, text)
    return out


def _report(run, sid, path):
    """One report as a closed section that opens to the rendered Markdown; says so if the text is cut."""
    e = html.escape
    text = path.read_text(encoding="utf-8")
    shown, cut = text, len(text) > REPORT_LIMIT
    if cut:
        shown = text[:REPORT_LIMIT].rsplit("\n", 1)[0]
    rel = path.relative_to(run.artifacts).as_posix()
    note = (f"<p class='cut'>This report is cut here: the page shows {len(shown):,} of its {len(text):,} characters. "
            f"<a href='{e(rel)}'>Open the whole report</a> ({e(path.name)}).</p>" if cut else "")
    label = sid.replace("-", " ").capitalize()
    shown = re.sub(r"\A\s*#\s+[^\n]*\n", "", shown)  # the report's own '# Requirement' repeats the label above it
    return (f"<details class='report'><summary><span>{e(label)}</span><span class='size'>{len(text.split()):,} words"
            f"</span></summary><div class='md'>{markdown.render(shown)}{note}</div></details>")


def _references(run):
    """The reference images the design steps saved, so the owner sees what the ideas came from."""
    e = html.escape
    found = references.images(run)
    if not found:
        return ""
    figures = "".join(f"<figure><img data-gately-image='{e('Reference: ' + label)}' src='{e(image_src(run.artifacts / rel))}' "
                      f"alt='Reference: {e(label)}'><figcaption><span>{e(label)}</span></figcaption></figure>"
                      for label, rel in found)
    return ("<h2>References</h2><p class='sub'>What the design took its ideas from. The report says what came from "
            f"each.</p><div class='grid'>{figures}</div>")


def build_screens(run, step_id, groups, summary):
    e = html.escape
    shots = any(s for _, s in groups)
    s = prepare(summary, has_design=shots)
    body = [f"<header class='hd'><small>{e(s.get('kind_label') or 'Review')}</small><h1>{e(s['title'])}</h1>"
            f"<p class='asked'><b>You asked:</b> {markdown.inline(s.get('request', ''))}</p></header>", glance(s)]
    order = [st["id"] for st in run.state["workflow"]["steps"]]
    reports = [(sid, run.artifacts / rec["report"]) for sid, rec in
               sorted(run.state["steps"].items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))
               if rec.get("report") and rec.get("status") == "done" and (run.artifacts / rec["report"]).is_file()]
    if not shots and reports:
        body.append("<h2>Full reports</h2><p class='sub'>What the assistant wrote. Open one to read it in full.</p>")
        body += [_report(run, sid, path) for sid, path in reports]
    if shots:
        body.append("<p class='sub' style='margin-top:24px'>Before and after. Hold Option and click any spot to pin a note.</p>")
    for title, pics in groups:
        if pics:
            body.append(f"<h2>{e(title)}</h2><div class='grid'>")
            for label, rel in pics:
                body.append(f"<figure><img data-gately-image='{e(title + ': ' + label)}' src='{e(image_src(run.artifacts / rel))}' "
                            f"alt='{e(title)}: {e(label)}'><figcaption><span>{e(label)}</span></figcaption></figure>")
            body.append("</div>")
    body.append(_references(run))
    out = page_path(run, step_id, summary.get("look_only"))
    atomic_write(out, _shell(f"gately: {s['title']}", "".join(body), s, "screens", "" if shots else "read"))
    return out


def build_directions(run, step_id, pages, summary):
    """Each direction full width, rendered at a real desktop size and scaled to fit, one per row."""
    e = html.escape
    s = prepare(summary, has_design=True)
    s["glance_panel"] = glance(s, in_panel=True)
    body = [f"<h1>Three looks for {e(run.state['project_name'])}</h1><p class='sub'>Each one is a working page shown at "
            "desktop size: click and scroll inside it, or open it full size. Decide on the right.</p>"]
    for letter, name, rel in pages:
        body.append(f"<section class='dir'><div class='dh'><span class='badge'>{letter.upper()}</span><b>{e(name)}</b>"
                    f"<a href='{e(rel)}' target='_blank'>Open full size</a></div><div class='frame'>"
                    f"<iframe src='{e(rel)}' title='Direction {letter.upper()}'></iframe></div></section>")
    script = ("<script>(function(){function fit(){document.querySelectorAll('.frame').forEach(function(f){"
              "var s=f.clientWidth/1280;f.querySelector('iframe').style.transform='scale('+s+')';f.style.height=(800*s)+'px'})}"
              "addEventListener('resize',fit);fit();setTimeout(fit,50)})();</script>")
    style = ("<style>.dir{background:var(--white);border:1px solid var(--line);border-radius:16px;padding:16px;margin:0 0 24px}"
             ".dh{display:flex;align-items:center;gap:8px;margin:0 2px 12px;font-size:16px}.dh b{font-weight:600}"
             ".dh a{margin-left:auto;color:var(--ink);font-weight:500;font-size:14px}.badge{width:28px;height:28px;"
             "border-radius:8px;background:var(--ink);color:var(--white);display:grid;place-items:center;font-weight:600;"
             "font-size:14px}.frame{position:relative;overflow:hidden;border-radius:8px;border:1px solid var(--line)}"
             ".frame iframe{position:absolute;top:0;left:0;width:1280px;height:800px;border:0;transform-origin:0 0;"
             "background:var(--white)}main{max-width:1100px}</style>")
    body.append(_references(run))
    out = page_path(run, step_id, summary.get("look_only"))
    atomic_write(out, _shell("Pick a look", style + "".join(body) + script, s, "directions"))
    return out


def find_saved(run_id, step_id, since_ts=0):
    folder = notes.downloads()
    if not folder.is_dir():
        return []
    try:
        files = [p for p in folder.glob(f"gately-review-{run_id}-{step_id}*.json") if p.stat().st_mtime >= since_ts]
    except OSError:
        return []
    return sorted(files, key=lambda p: p.stat().st_mtime)


def restorable(choice):
    """What the next page needs to show a choice again: its item decisions and notes, its pins and its comment."""
    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None  # noqa: E731
    text = lambda v, n: str(v)[:n] if isinstance(v, str) else ""  # noqa: E731
    items = [{"section": text(it.get("section"), 20), "index": it["index"], "decision": text(it.get("decision"), 10) or None,
              "note": text(it.get("note"), 1500)}
             for it in choice.get("items") or [] if isinstance(it, dict) and isinstance(it.get("index"), int)]
    pins = [{"text": text(n.get("text"), 1000), "x": num(n.get("x")), "y": num(n.get("y")), "fx": num(n.get("fx")),
             "fy": num(n.get("fy")), "selector": text(n.get("selector"), 300) or None,
             "element_text": text(n.get("element_text"), 160), "image": text(n.get("image"), 120) or None,
             "frame": text(n.get("frame"), 60) or None}
            for n in choice.get("notes") or [] if isinstance(n, dict) and text(n.get("text"), 1000).strip()]
    return {"items": items, "notes": pins, "overall": text(choice.get("overall"), 2000)}


def read(run, path):
    """Validate a saved review; return it, or None if it was already read."""
    raw = Path(path).read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise GatelyError(f"{Path(path).name} is not a gately review file") from None
    return parse(run, data, Path(path).name)


def parse(run, data, name="review"):
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    seen = run.state.setdefault("review_files", [])
    if digest in seen:
        return None
    path = Path(name)
    if not isinstance(data, dict) or data.get("gately_review") != 1 or data.get("run") != run.id:
        raise GatelyError(f"{Path(path).name} is not a review of this run")
    items = []
    for it in data.get("items") or []:
        if isinstance(it, dict) and it.get("section") in ("direction", "choice", "criterion", "check", "state"):
            items.append({"section": it["section"], "text": str(it.get("text", ""))[:400],
                          "decision": it.get("decision") if it.get("decision") in ("pick", "skip", "love", "keep", "change") else None,
                          "note": " ".join(str(it.get("note") or "").split())[:1500]})
    pins = []
    for n in data.get("notes") or []:
        if isinstance(n, dict) and str(n.get("text") or "").strip():
            num = lambda v: round(float(v), 3) if isinstance(v, (int, float)) else None  # noqa: E731
            pins.append({"type": "change", "text": " ".join(str(n["text"]).split())[:1000], "fx": num(n.get("fx")),
                         "fy": num(n.get("fy")), "selector": str(n.get("selector") or "")[:300] or None,
                         "frame": str(n.get("frame") or "")[:60] or None,
                         "element_text": str(n.get("element_text") or "")[:160], "image": str(n.get("image") or "")[:120] or None})
    seen.append(digest)
    return {"step": str(data.get("step") or ""), "items": items, "notes": pins,
            "overall": " ".join(str(data.get("overall") or "").split())[:2000], "file": path.name}


def changes(review):
    """Everything in a review that asks for a change, as notes for the next brief."""
    out = []
    for it in review["items"]:
        if it["decision"] == "change" or (it["note"] and it["decision"] in (None, "keep", "skip")):
            # Add a note on an item that stays as it is: a comment, not a change to make
            out.append({"type": "change" if it["decision"] == "change" else "note", "text": it["note"] or "change this",
                        "element_text": it["text"][:160], "section": it["section"]})
        elif it["decision"] == "pick" and it["note"]:
            out.append({"type": "change", "text": f"picked; {it['note']}", "element_text": it["text"][:160], "section": "direction"})
    out += review["notes"]
    if review["overall"]:
        out.append({"type": "change", "text": review["overall"], "element_text": "overall", "section": "overall"})
    return out


def apply(run, review):
    """Store a review's notes on the run and learn from it: Love it becomes a confirmed like."""
    store = run.dir / "notes.json"
    existing = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else []
    round_no = max([n.get("round", 0) for n in existing] + [0]) + 1
    new = changes(review)
    for n in new:
        n.update(round=round_no, step=review["step"], status="open", imported_at=now(), imported_ts=time.time())
    atomic_write(store, json.dumps(existing + new, indent=2, ensure_ascii=False) + "\n")
    learned = []
    for it in review["items"]:
        if it["section"] == "choice" and it["decision"] == "love":
            added = taste.add("like", it["text"] + (f" ({it['note']})" if it["note"] else ""), source=f"you loved it in run {run.id}")
            if added:
                learned.append(added)
    for it in review["items"]:
        if it["section"] == "direction" and it["decision"] == "skip" and it["note"]:
            added = taste.add("dislike", it["note"], source=f"your Not this in run {run.id}", proposed=True)
            if added:
                learned.append(added)
    picked = [it for it in review["items"] if it["section"] == "direction" and it["decision"] == "pick"]
    return new, learned, picked
