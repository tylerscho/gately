"""A small, safe Markdown renderer for the review page. Standard library only.

Everything is escaped before any markup is added, so a report can never put its own HTML on the page: no raw HTML
pass-through, no entities decoded, and links are shown as text (never followed). It covers what gately's reports
use: headings, paragraphs, lists and nested lists, bold, italics, inline code, fenced code blocks, quotes, simple
tables and rules. Anything else is shown as the plain text it is.
"""
import html
import re

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
RULE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$|^\s*\|\s*:?-{2,}:?\s*\|\s*$")
CODE_SPAN = re.compile(r"(`+)(.+?)\1", re.S)


def inline(text):
    """One line or paragraph: escaped, then code, bold, italics. Links become 'text (address)'."""
    text = str(text).replace("\x00", "")
    spans = []

    def keep(match):
        spans.append("<code>" + html.escape(match.group(2).strip() or match.group(2)) + "</code>")
        return f"\x00{len(spans) - 1}\x00"

    text = html.escape(CODE_SPAN.sub(keep, text))
    text = re.sub(r"\[([^\]\n]+)\]\(([^()\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![^\s(\[])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", r"<em>\1</em>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: spans[int(m.group(1))], text)


def plain(text):
    """Inline Markdown as bare words, for titles: no code marks, bold, links or list markers."""
    text = CODE_SPAN.sub(lambda m: m.group(2).strip(), str(text))
    text = re.sub(r"\[([^\]\n]+)\]\([^()\s]+\)", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+|^\s{0,3}#{1,6}\s+", "", text, flags=re.M)
    return " ".join(text.split())


def render(text, shift=2):
    """A report as HTML. Headings move down `shift` levels, so a report's '#' sits under the page's own headings."""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").expandtabs(4).split("\n")
    return "".join(_blocks(lines, shift))


def _starts_block(line, next_line):
    return bool(FENCE.match(line) or HEADING.match(line) or RULE.match(line) or QUOTE.match(line)
                or ITEM.match(line) or _table_start(line, next_line))


def _table_start(line, next_line):
    return "|" in line and next_line is not None and "|" in next_line and bool(TABLE_SEP.match(next_line))


def _blocks(lines, shift):
    out, i, n = [], 0, len(lines)
    while i < n:
        line = lines[i]
        following = lines[i + 1] if i + 1 < n else None
        if not line.strip():
            i += 1
            continue
        fence = FENCE.match(line)
        if fence:
            mark = fence.group(1)
            close = re.compile(r"^\s*" + re.escape(mark[0]) + "{" + str(len(mark)) + r",}\s*$")
            body, i = [], i + 1
            while i < n and not close.match(lines[i]):
                body.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + html.escape("\n".join(body)) + "</code></pre>")
            continue
        heading = HEADING.match(line)
        if heading:
            level = min(len(heading.group(1)) + shift, 6)
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            i += 1
            continue
        if RULE.match(line):
            out.append("<hr>")
            i += 1
            continue
        if QUOTE.match(line):
            body = []
            while i < n and lines[i].strip() and QUOTE.match(lines[i]):
                body.append(QUOTE.match(lines[i]).group(1))
                i += 1
            out.append("<blockquote>" + "".join(_blocks(body, shift)) + "</blockquote>")
            continue
        if _table_start(line, following):
            head, rows, i = _cells(line), [], i + 2
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(_cells(lines[i]))
                i += 1
            out.append(_table(head, rows))
            continue
        if ITEM.match(line):
            entries, i = _list_entries(lines, i)
            pos = 0
            while pos < len(entries):
                part, pos = _one_list(entries, pos)
                out.append(part)
            continue
        para = [line.strip()]
        i += 1
        while i < n and lines[i].strip() and not _starts_block(lines[i], lines[i + 1] if i + 1 < n else None):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + inline("\n".join(para)) + "</p>")
    return out


def _list_entries(lines, i):
    """The lines of one list block as [indent, ordered, start, text lines], until something that is not the list."""
    entries, n = [], len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            if j < n and (ITEM.match(lines[j]) or len(lines[j]) - len(lines[j].lstrip()) >= 2) \
                    and not FENCE.match(lines[j]) and not HEADING.match(lines[j]):
                i = j
                continue
            break
        item = ITEM.match(line)
        if item and not RULE.match(line):
            marker = item.group(2)
            ordered = marker[0].isdigit()
            entries.append([len(item.group(1)), ordered, int(marker[:-1]) if ordered else 1, [item.group(3).strip()]])
            i += 1
            continue
        if FENCE.match(line) or HEADING.match(line) or RULE.match(line) or QUOTE.match(line):
            break
        entries[-1][3].append(line.strip())
        i += 1
    return entries, i


def _one_list(entries, i):
    """One list from entries[i]: its siblings, with deeper entries nested in the item before them."""
    base, ordered, start = entries[i][0], entries[i][1], entries[i][2]
    tag = "ol" if ordered else "ul"
    parts = [f'<ol start="{start}">' if ordered and start != 1 else f"<{tag}>"]
    while i < len(entries) and base <= entries[i][0] < base + 2 and entries[i][1] == ordered:
        parts.append("<li>" + inline("\n".join(entries[i][3])))
        i += 1
        while i < len(entries) and entries[i][0] >= base + 2:
            nested, i = _one_list(entries, i)
            parts.append(nested)
        parts.append("</li>")
    parts.append(f"</{tag}>")
    return "".join(parts), i


def _cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _table(head, rows):
    width = len(head)
    top = "".join(f"<th>{inline(c)}</th>" for c in head)
    body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in (row + [""] * width)[:width]) + "</tr>"
                   for row in rows)
    return f'<div class="table"><table><thead><tr>{top}</tr></thead><tbody>{body}</tbody></table></div>'
