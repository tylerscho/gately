"""gately's built-in design check: scans the changed files for things the owner never wants on screen.

Errors fail the check: monospace fonts, em dashes, exclamation marks, emoji, hype words and "Powered by" an AI
provider in text a person sees. Warnings are reported but do not fail: common "AI look" patterns. It reads files
only; it runs nothing.
"""
import re
from pathlib import Path

UI_EXT = {".html", ".htm", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".swift", ".strings",
          ".json", ".md"}
MARKUP = {".html", ".htm", ".vue", ".svelte", ".jsx", ".tsx"}
CODE = {".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".swift"}
MONO_FONT = re.compile(r"(?i)\b(monospace|ui-monospace|menlo|monaco|consolas|courier|sf ?mono|sfmono|fira code|"
                       r"jetbrains mono|source code pro|roboto mono|ibm plex mono|cascadia)\b")
CSS_FONT = re.compile(r"(?i)font(?:-family)?\s*:\s*([^;{}\n]+)|fontFamily\s*:\s*(['\"`][^'\"`]+['\"`])")
SWIFT_MONO = re.compile(r"\.monospaced\(\)|design:\s*\.monospaced\b|\.fontDesign\(\.monospaced\)")
TAILWIND_MONO = re.compile(r"(?<![\w-])font-mono(?![\w-])")
MONO_TAGS = re.compile(r"(?i)<(code|pre|kbd|samp|tt)\b")
EMOJI = re.compile("[\U0001F300-\U0001FAFF\U0001F000-\U0001F2FF☀-➿⭐⭕⌚⌛⏩-⏺]")
EXCLAIM = re.compile(r"[A-Za-z0-9)\]'\"’”]!+(?=\s|$|[\"'`<])")
HYPE = re.compile(r"(?i)\b(seamless(ly)?|supercharg\w*|unleash\w*|effortless(ly)?|magical(ly)?|next-level|"
                  r"game[- ]chang\w*|revolutionar\w*|cutting-edge|blazing(ly)?[- ]fast)\b")
POWERED = re.compile(r"(?i)powered by (claude|anthropic|openai|chatgpt|gpt|gemini|ai)\b")
STRINGS = re.compile(r'"""[\s\S]*?"""|"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\]|\\.)*`')
TAG_TEXT = re.compile(r">([^<>{}]+)<")
VISIBLE_ATTR = re.compile(r'(?i)\b(?:title|alt|placeholder|aria-label|label)\s*=\s*"([^"]*)"')
RULES = ("monospace font", "monospace by default", "em dash", "exclamation mark", "emoji", "hype word", "powered by AI",
         "AI look", "font not bundled")
LEVELS = ("fail", "warn", "off")
RULE_HELP = {"monospace font": "Letters that look typed, with every character the same width, like code in a sentence.",
             "monospace by default": "Parts that show in monospace, the typed look with every letter the same width, unless they are restyled, such as blocks of code shown on a page.",
             "em dash": "The long dash in text people read. It joins two phrases, like a pause in a sentence.",
             "exclamation mark": "Exclamation marks in text people read, such as Welcome back followed by a mark.",
             "emoji": "Emoji in text, or used as icons, such as a rocket or sparkle picture.",
             "hype word": "Words like seamless, supercharge, unleash, effortless, magical, next-level, game-changing.",
             "powered by AI": "Lines like \"Powered by\" an AI provider in the interface.",
             "AI look": "Gradient text, glassy blurred panels and purple gradients, such as a title that fades from purple to blue.",
             "font not bundled": "A named web font the visitor's device will not have. The page must carry the font file, or use a system font."}
WARNINGS = [
    (re.compile(r"(?i)background-clip\s*:\s*text|-webkit-background-clip\s*:\s*text|bg-clip-text"), "gradient text"),
    (re.compile(r"(?i)backdrop-filter\s*:\s*blur|backdrop-blur"), "glassy blur panel"),
    (re.compile(r"(?i)gradient\([^)]*(#8b5cf6|#7c3aed|#a855f7|#6366f1|#9333ea|violet|purple|indigo)"), "purple gradient"),
    (re.compile(r"(?i)(from|via|to)-(purple|violet|indigo|fuchsia)-\d{3}"), "purple gradient"),
]


def _line(text, offset):
    return text.count("\n", 0, offset) + 1


def _visible_spans(path, text):
    """(offset, string) pairs of text a person may read."""
    ext = path.suffix.lower()
    spans = []
    if ext in (".md", ".strings", ".json"):
        if ext == ".md":
            stripped = re.sub(r"```[\s\S]*?```", lambda m: " " * len(m.group()), text)
            return [(0, stripped)]
        return [(m.start(), m.group()) for m in STRINGS.finditer(text)]
    if ext in MARKUP:
        body = re.sub(r"(?is)<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->",
                      lambda m: " " * len(m.group()), text)
        spans += [(m.start(1), m.group(1)) for m in TAG_TEXT.finditer(body)]
        spans += [(m.start(1), m.group(1)) for m in VISIBLE_ATTR.finditer(body)]
    if ext in CODE:
        blocks = [(0, text)]
    elif ext in (".html", ".htm"):
        blocks = [(m.start(), m.group()) for m in re.finditer(r"(?is)<script\b.*?</script>", text)]
    else:
        blocks = []
    for base, chunk in blocks:
        for m in STRINGS.finditer(chunk):
            literal = m.group()
            if re.fullmatch(r"['\"`][./@~#][^\s'\"`]*['\"`]", literal):
                continue  # import paths, selectors, URLs
            spans.append((base + m.start() + 1, literal[1:-1]))
    if ext in (".css", ".scss"):
        spans += [(m.start(1), m.group(1)) for m in re.finditer(r"content\s*:\s*['\"]([^'\"]*)['\"]", text)]
    return spans


def scan_file(root, name, allow_mono=False):
    path = Path(root) / name
    if path.suffix.lower() not in UI_EXT or not path.is_file() or path.stat().st_size > 2_000_000:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    out = []

    def add(level, offset, rule, detail):
        if allow_mono and rule == "monospace font":
            level = "warning"
        out.append({"level": level, "path": name, "line": _line(text, offset), "rule": rule, "detail": detail[:120]})

    ext = path.suffix.lower()
    if ext != ".md":
        for m in CSS_FONT.finditer(text):
            value = m.group(1) or m.group(2) or ""
            if MONO_FONT.search(value):
                add("error", m.start(), "monospace font", value.strip())
        for m in TAILWIND_MONO.finditer(text):
            add("error", m.start(), "monospace font", "font-mono class")
        if ext == ".swift":
            for m in SWIFT_MONO.finditer(text):
                add("error", m.start(), "monospace font", m.group())
        if ext in MARKUP:
            for m in MONO_TAGS.finditer(text):
                add("warning", m.start(), "monospace by default", f"<{m.group(1)}> renders monospace unless restyled")
        for pattern, label in WARNINGS:
            for m in pattern.finditer(text):
                add("warning", m.start(), "AI look", label)
    def context(span, at):
        start = span.rfind("\n", 0, at) + 1
        end = span.find("\n", at)
        return span[start:end if end != -1 else len(span)].strip()

    for offset, span in _visible_spans(path, text):
        if span.strip().startswith("#!"):
            continue
        for pattern, rule in ((re.compile("—"), "em dash"), (EXCLAIM, "exclamation mark"), (EMOJI, "emoji"),
                              (HYPE, "hype word"), (POWERED, "powered by AI")):
            for m in pattern.finditer(span):
                add("error", offset + m.start(), rule, context(span, m.start()))
    seen, unique = set(), []
    for f in out:
        key = (f["path"], f["line"], f["rule"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


SYSTEM_FONTS = {f.lower() for f in (
    "-apple-system", "blinkmacsystemfont", "system-ui", "ui-sans-serif", "ui-serif", "ui-rounded", "ui-monospace",
    "sans-serif", "serif", "monospace", "cursive", "fantasy", "math", "emoji", "inherit", "initial", "unset", "revert",
    "segoe ui", "roboto", "helvetica", "helvetica neue", "arial", "arial narrow", "arial black", "georgia", "times",
    "times new roman", "avenir", "avenir next", "avenir next condensed", "sf pro", "sf pro text", "sf pro display",
    "sf pro rounded", "sf mono", "san francisco", "menlo", "monaco", "courier", "courier new", "verdana", "tahoma",
    "trebuchet ms", "gill sans", "palatino", "optima", "futura", "baskerville", "didot", "hoefler text",
    "american typewriter", "noto sans", "noto serif", "ubuntu", "cantarell", "oxygen", "fira sans", "droid sans",
    "apple color emoji", "segoe ui emoji", "segoe ui symbol", "noto color emoji", "consolas", "lucida grande",
    "rockwell", "impact", "charter", "iowan old style", "new york")}
FACE = re.compile(r"@font-face\s*\{[^}]*?font-family\s*:\s*['\"]?([^;'\"}]+)", re.I | re.S)
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "__pycache__", "DerivedData"}


def bundled_fonts(root):
    """Font families the project ships itself, from every @font-face in its CSS and HTML."""
    found, seen = set(), 0
    for path in Path(root).rglob("*"):
        if seen > 3000:
            break
        if any(part in SKIP_DIRS for part in path.parts) or path.suffix.lower() not in (".css", ".scss", ".html", ".htm", ".vue", ".svelte"):
            continue
        seen += 1
        try:
            if path.stat().st_size < 3_000_000:
                found |= {m.strip().lower() for m in FACE.findall(path.read_text(encoding="utf-8", errors="replace"))}
        except OSError:
            continue
    return found


def _families(value):
    value = re.sub(r"!important", "", value)
    out = []
    for part in value.split(","):
        part = part.strip()
        part = re.sub(r"^(?:(?:italic|oblique|normal|bold|bolder|lighter|small-caps|condensed|expanded|\d{3}|[\d.]+(?:px|rem|em|%|pt|vw|vh)(?:/[\w.%-]+)?)\s+)+", "", part, flags=re.I)
        part = part.strip().strip("'\"").strip()
        if part and not part.lower().startswith("var(") and not re.fullmatch(r"[\d.]+\w*", part):
            out.append(part)
    return out


def font_findings(root, names):
    """Fonts a page names that it does not ship and a visitor's device will not have."""
    bundled = bundled_fonts(root)
    out = []
    for name in sorted(set(names)):
        path = Path(root) / name
        if path.suffix.lower() not in (".css", ".scss", ".html", ".htm", ".vue", ".svelte", ".jsx", ".tsx") or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text_no_faces = FACE.sub("", text)
        for m in CSS_FONT.finditer(text_no_faces):
            for fam in _families(m.group(1) or (m.group(2) or "").strip("'\"`")):
                low = fam.lower()
                if low not in bundled and low not in SYSTEM_FONTS and not low.startswith(("gately-",)):
                    out.append({"level": "error", "path": name, "line": text_no_faces.count("\n", 0, m.start()) + 1,
                                "rule": "font not bundled", "detail": f"{fam}: ship it with @font-face or use a system font"})
    seen, unique = set(), []
    for f in out:
        key = (f["path"], f["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def scan(root, names, allow_mono=False, levels=None):
    """All findings in the named files. `levels` (the person's taste: rule -> fail, warn or off) turns rules up, down
    or off; None keeps the built-in levels. A project's look that allows monospace still makes it a warning."""
    findings = []
    for name in sorted(set(names)):
        findings += scan_file(root, name, allow_mono)
    findings += font_findings(root, names)
    if levels is None:
        return findings
    out = []
    for f in findings:
        level = levels.get(f["rule"])
        if level == "off":
            continue
        if level in ("fail", "warn"):
            f = dict(f, level="error" if level == "fail" else "warning")
        if allow_mono and f["rule"] == "monospace font":
            f = dict(f, level="warning")
        out.append(f)
    return out
