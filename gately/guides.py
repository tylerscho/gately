"""Short guides for people new to gately, shown as one local page (gately guide, or from the first visit)."""
import html

from . import markdown
from .store import atomic_write, home
from .workflows import DATA

GUIDES = [("what-gately-is", "What gately is"), ("your-first-real-run", "Your first real run"),
          ("approving", "Approving, changing or sending back"), ("when-gately-says-no", "When gately says no"),
          ("design-runs", "Design runs"), ("make-gately-yours", "Make gately yours"), ("updating", "Updating gately")]
ABOUT = {"what-gately-is": "What gately does between you and your AI.",
         "your-first-real-run": "Where to start, and what to say.",
         "approving": "How to read a plan, and what each button does.",
         "when-gately-says-no": "What to do when gately stops the work.",
         "design-runs": "How looks are picked for things people see.",
         "make-gately-yours": "Your taste, workflows and your own rules.",
         "updating": "How to get the newest gately."}


def page():
    from .review import PAGE_CSS, _fonts
    contents = "".join(f"<li><a href='#{slug}'>{html.escape(title)}</a><span>{html.escape(ABOUT[slug])}</span></li>"
                       for slug, title in GUIDES)
    body = "".join(f"<article class='guide md' id='{slug}'>"
                   f"{markdown.render((DATA / 'guides' / f'{slug}.md').read_text(encoding='utf-8'), shift=1)}"
                   "<p class='up'><a href='#contents'>Back to the contents</a></p></article>"
                   for slug, _ in GUIDES)
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><title>gately guides</title><style>"
            f"{_fonts()}{PAGE_CSS}"
            ".guide{background:var(--white);border:1px solid var(--line);border-radius:14px;padding:8px 24px 16px;margin:0 0 16px}"
            ".guide h2{font-size:22px;line-height:1.25;letter-spacing:-.01em;margin:16px 0 8px}"
            ".toc{margin:0 0 24px;padding:0;list-style:none}.toc li{padding:8px 0}.toc a{font-weight:500}"
            ".toc span{display:block;color:var(--soft);font-size:14px}"
            ".up{margin:16px 0 0;font-size:14px}.up a{color:var(--soft)}</style></head><body><main class='read'>"
            "<header class='hd'><h1>Guides</h1><p class='asked'>Short and plain. Read the one you "
            f"need.</p></header><ul class='toc' id='contents'>{contents}</ul>{body}</main></body></html>")


def write():
    path = home() / "guides.html"
    atomic_write(path, page())
    return path
