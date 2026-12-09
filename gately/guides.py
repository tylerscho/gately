"""Short guides for people new to gately, shown as one local page (gately guide, or from the first visit)."""
import html

from . import markdown
from .store import atomic_write, home
from .workflows import DATA

GUIDES = [("what-gately-is", "What gately is"), ("your-first-real-run", "Your first real run"),
          ("approving", "Approving, changing or sending back"), ("when-gately-says-no", "When gately says no"),
          ("design-runs", "Design runs"), ("make-gately-yours", "Make gately yours"), ("updating", "Updating gately")]


def page():
    from .review import PAGE_CSS, _fonts
    contents = "".join(f"<li><a href='#{slug}'>{html.escape(title)}</a></li>" for slug, title in GUIDES)
    body = "".join(f"<article class='guide md' id='{slug}'>"
                   f"{markdown.render((DATA / 'guides' / f'{slug}.md').read_text(encoding='utf-8'), shift=1)}</article>"
                   for slug, _ in GUIDES)
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><title>gately guides</title><style>"
            f"{_fonts()}{PAGE_CSS}"
            ".guide{background:#fff;border:1px solid #E4E4E0;border-radius:16px;padding:6px 26px 18px;margin:0 0 16px}"
            ".guide h2{font-size:22px;margin:18px 0 6px}.toc{margin:0 0 24px;padding-left:20px;line-height:1.9}"
            ".toc a{color:#1B1D21}</style></head><body><main class='read'>"
            "<header class='hd'><small>gately</small><h1>Guides</h1><p class='asked'>Short and plain. Read the one you "
            f"need.</p></header><ul class='toc'>{contents}</ul>{body}</main></body></html>")


def write():
    path = home() / "guides.html"
    atomic_write(path, page())
    return path
