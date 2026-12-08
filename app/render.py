"""Markdown -> Telegram HTML, with LaTeX turned into readable Unicode."""

from __future__ import annotations

import html
import re

from .latex import latex_to_text

TG_LIMIT = 4000

_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_BLOCK_MATH = re.compile(r"\$\$(.+?)\$\$", re.S)
_INLINE_MATH = re.compile(r"(?<![\\$])\$([^$\n]+?)\$(?!\$)")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_NOPARA = r"(?:(?!\n\s*\n).)"  # anything except a paragraph break
_BOLD_ITALIC = re.compile(rf"\*\*\*(\S{_NOPARA}*?)\*\*\*", re.S)
_BOLD = re.compile(rf"\*\*(\S{_NOPARA}*?)\*\*", re.S)
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)([^*\n]+?)\*(?![*\w])")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.M)
_TABLE = re.compile(r"(?:^[ \t]*\|.*\|[ \t]*(?:\n|$)){2,}", re.M)
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
PRE_TABLE_WIDTH = 34  # wider tables do not fit a phone screen as monospace text
_BULLET = re.compile(r"^(\s*)[-*+]\s+", re.M)


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _plain(cell: str) -> str:
    cell = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), cell)
    cell = re.sub(r"`([^`]+)`", r"\1", cell)
    return re.sub(r"\$([^$]+)\$", lambda m: latex_to_text(m.group(1)), cell)


def table_to_md(block: str) -> str:
    """Telegram has no tables. A narrow table becomes aligned monospace text,
    a wide one becomes a list: one item per row, «header: value» inside."""
    lines = [ln for ln in block.strip("\n").split("\n") if ln.strip()]
    if len(lines) < 2 or not _TABLE_SEP.match(lines[1]):
        return block
    header = _cells(lines[0])
    rows = [_cells(ln) for ln in lines[2:]]
    n = len(header)
    rows = [(r + [""] * n)[:n] for r in rows]
    plain = [[_plain(c) for c in r] for r in [header] + rows]
    widths = [max(len(r[i]) for r in plain) for i in range(n)]
    if sum(widths) + 3 * (n - 1) <= PRE_TABLE_WIDTH:
        fmt = lambda r: " │ ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip()  # noqa: E731
        sep = "─┼─".join("─" * w for w in widths)
        body = "\n".join([fmt(plain[0]), sep] + [fmt(r) for r in plain[1:]])
        return f"\n```\n{body}\n```\n"
    items = []
    for r in rows:
        first = r[0] or "—"
        rest = [f"{h}: {v}" if h else v for h, v in zip(header[1:], r[1:]) if v]
        items.append(f"- **{first}**" + (" — " + "; ".join(rest) if rest else ""))
    return "\n" + "\n".join(items) + "\n"


def md_to_html(md: str) -> str:
    slots: list[str] = []

    def keep(fragment: str) -> str:
        slots.append(fragment)
        return f"\x00{len(slots) - 1}\x00"

    def fence(m: re.Match) -> str:
        return keep(f"<pre>{html.escape(m.group(1).rstrip())}</pre>")

    text = _FENCE.sub(fence, md)
    text = _TABLE.sub(lambda m: _FENCE.sub(fence, table_to_md(m.group(0))), text)
    # a display formula: its own line, regular font (monospace made formulas look like code)
    text = _BLOCK_MATH.sub(lambda m: keep(html.escape(latex_to_text(m.group(1)))), text)
    text = _INLINE_MATH.sub(lambda m: keep(f"<i>{html.escape(latex_to_text(m.group(1)))}</i>"), text)
    text = _INLINE_CODE.sub(lambda m: keep(f"<code>{html.escape(m.group(1))}</code>"), text)
    text = _LINK.sub(
        lambda m: keep(f'<a href="{html.escape(m.group(2), quote=True)}">{html.escape(m.group(1))}</a>'),
        text,
    )
    text = html.escape(text, quote=False)
    text = _HEADING.sub(r"<b>\1</b>", text)
    text = _BOLD_ITALIC.sub(r"<b><i>\1</i></b>", text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _BULLET.sub(lambda m: f"{m.group(1)}• ", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return re.sub(r"\x00(\d+)\x00", lambda m: slots[int(m.group(1))], text)


def strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s))


_PRE_BLOCK = re.compile(r"<pre>.*?</pre>", re.S)


def _blocks(text: str, limit: int) -> list[str]:
    """Paragraphs, with every <pre> kept whole (or split into several <pre>)."""
    out: list[str] = []
    pos = 0
    for m in _PRE_BLOCK.finditer(text):
        out.extend(p for p in text[pos:m.start()].split("\n\n") if p.strip())
        pre = m.group(0)
        if len(pre) <= limit:
            out.append(pre)
        else:
            body, cur = pre[5:-6], ""
            for line in body.split("\n"):
                line = line[: limit - 20]
                if cur and len(cur) + len(line) + 12 > limit:
                    out.append(f"<pre>{cur}</pre>")
                    cur = line
                else:
                    cur = f"{cur}\n{line}" if cur else line
            if cur:
                out.append(f"<pre>{cur}</pre>")
        pos = m.end()
    out.extend(p for p in text[pos:].split("\n\n") if p.strip())
    return out


def split_html(text: str, limit: int = TG_LIMIT) -> list[str]:
    """Split on paragraph boundaries so each piece fits one Telegram message."""
    chunks: list[str] = []
    cur = ""
    for para in _blocks(text, limit):
        if len(para) > limit:  # a monster paragraph: drop markup and hard-split
            if cur:
                chunks.append(cur)
                cur = ""
            plain = html.escape(strip_tags(para), quote=False)
            chunks.extend(plain[i : i + limit] for i in range(0, len(plain), limit))
            continue
        candidate = f"{cur}\n\n{para}" if cur else para
        if len(candidate) > limit:
            chunks.append(cur)
            cur = para
        else:
            cur = candidate
    if cur:
        chunks.append(cur)
    # safety net: Telegram rejects unbalanced markup, send such a piece as plain text
    return [c if is_balanced(c) else html.escape(strip_tags(c), quote=False) for c in chunks] or [""]


_TAG = re.compile(r"<(/?)(b|i|code|pre|a)(?:\s[^>]*)?>")


def is_balanced(fragment: str) -> bool:
    stack: list[str] = []
    for m in _TAG.finditer(fragment):
        closing, tag = m.group(1), m.group(2)
        if not closing:
            stack.append(tag)
        elif not stack or stack.pop() != tag:
            return False
    return not stack


def extractive_short(md: str, max_chars: int = 700) -> tuple[str, bool]:
    """Fallback 'summary' without an LLM: the first paragraphs of the answer.

    Returns ``(text, truncated)``.
    """
    paras = [p for p in re.split(r"\n\s*\n", md.strip()) if p.strip()]
    out: list[str] = []
    size = 0
    for p in paras:
        if out and size + len(p) > max_chars:
            break
        out.append(p)
        size += len(p)
    short = "\n\n".join(out)
    truncated = len(out) < len(paras)
    if len(short) > max_chars * 1.5:
        cut = short[: int(max_chars * 1.5)]
        short = cut[: cut.rfind(" ")] + "…" if " " in cut else cut + "…"
        truncated = True
    return short, truncated
