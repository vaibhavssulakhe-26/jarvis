"""A small, safe markdown view for the chat: fenced code blocks, bullet and numbered lists, **bold** and `code`. Everything is HTML-escaped first and only
tags made here are added, so a reply can never put markup, links or images on the screen. Plain replies are not touched (`has_markdown` is False)."""
import html
import re

FENCE = re.compile(r"```[ \t]*([\w+#.-]*)[ \t]*\n?(.*?)(?:```|\Z)", re.S)
LIST_LINE = re.compile(r"^[ \t]*(?:([-*•])|(\d{1,3})[.)])[ \t]+(\S.*)$")
BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
CODE = re.compile(r"`([^`\n]+)`")
CODE_STYLE = "background-color:#0e0e0e; color:#f5f5f5; font-family:monospace; white-space:pre; padding:8px; border-radius:8px;"
INLINE_STYLE = "background-color:rgba(245,245,245,0.10); color:#f5f5f5; font-family:monospace;"


def has_markdown(text):
    """True when the reply holds a code fence or at least one list line."""
    text = str(text)
    return "```" in text or any(LIST_LINE.match(line) for line in text.splitlines())


def split(text):
    """The reply as [("text", str)] and [("code", str, language)] parts, in order. An unclosed fence runs to the end (a reply that is still arriving)."""
    parts, at = [], 0
    text = str(text)
    for m in FENCE.finditer(text):
        if m.start() > at:
            parts.append(("text", text[at:m.start()]))
        parts.append(("code", m.group(2).strip("\n"), m.group(1)))
        at = m.end()
    if at < len(text):
        parts.append(("text", text[at:]))
    return parts


def codes(text):
    """The code of each fenced block, for the copy buttons."""
    return [p[1] for p in split(text) if p[0] == "code" and p[1].strip()]


def _inline(line):
    out = html.escape(line, quote=False)
    out = CODE.sub(lambda m: f'<span style="{INLINE_STYLE}">{m.group(1)}</span>', out)
    return BOLD.sub(lambda m: f"<b>{m.group(1)}</b>", out)


def _block(text):
    html_lines, items, kind = [], [], ""

    def close():
        nonlocal items, kind
        if items:
            tag = "ol" if kind == "ol" else "ul"
            html_lines.append(f"<{tag} style='margin:2px 0 2px 0;'>" + "".join(f"<li>{i}</li>" for i in items) + f"</{tag}>")
        items, kind = [], ""

    for line in text.split("\n"):
        m = LIST_LINE.match(line)
        if m:
            now = "ol" if m.group(2) else "ul"
            if kind and kind != now:
                close()
            kind = now
            items.append(_inline(m.group(3)))
            continue
        close()
        if line.strip():
            html_lines.append(_inline(line) + "<br>")
    close()
    return "".join(html_lines)


def to_html(text):
    """The reply as the HTML subset a QLabel shows. Code blocks are <pre> with a monospace face and a dark panel."""
    out = []
    for part in split(text):
        if part[0] == "code":
            out.append(f'<pre style="{CODE_STYLE}">{html.escape(part[1], quote=False)}</pre>')
        else:
            out.append(_block(part[1]))
    return "".join(out)
