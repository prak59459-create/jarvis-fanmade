"""Turns what an AI has written into the little HTML that the window can show.

The text may come from anywhere, so nothing in it is taken for HTML, and
nothing that comes out makes the window load anything.
"""

import html
import re

from .look import CODE_FAMILIES, CYAN, DIM, LINE, RAISED

# Links that the window follows itself
SETUP = "jarvis:setup"
HOME = "jarvis:home"
PLUGS = "jarvis:plugs"
COPIES = "jarvis:copies"
SETTINGS = "jarvis:settings/"

_LOOK_OF_CODE = f"background: {RAISED}; font-family: {', '.join(f"'{name}'" for name in CODE_FAMILIES)}"

_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)|(https?://[^\s<>「」『』、。）]+)")
_HEADING = re.compile(r"#{1,6}\s+(.*)")
_ITEM = re.compile(r"([-*+•・]|\d{1,3}[.)])\s+(.*)")
_RULE = re.compile(r"[-*_]{3,}$")
_CELLS = re.compile(r"\|(.+)\|$")
_BETWEEN = re.compile(r"[\s|:-]+$")
_WINDOWS = {"「家電をつなぐ」": HOME, "「道具を足す」": PLUGS, "「控えと引っ越し」": COPIES}
_PLACES = re.compile(rf"「準備と点検」(?:（setup\.bat）)?|{'|'.join(_WINDOWS)}|設定の「(\w+)」")


def rich(text: str) -> str:
    """What an AI has written, with the marks it likes to use: **bold**, `code`, links, lists and tables."""
    made: list[str] = []
    rows: list[str] = []
    for line in [*text.split("\n"), ""]:
        line = line.strip()
        if cells := _CELLS.match(line):
            if not _BETWEEN.match(line):
                rows.append("".join(f"<td>{_inline(cell.strip())}</td>" for cell in cells[1].split("|")))
            continue
        if rows:
            table = "".join(f"<tr>{row}</tr>" for row in rows)
            made.append(
                f'<table cellspacing="0" cellpadding="5" border="1" style="border-collapse: collapse;'
                f' border-color: {LINE}">{table}</table>'
            )
            rows = []
        if heading := _HEADING.match(line):
            made.append(_paragraph(f"<b>{_inline(heading[1])}</b>"))
        elif item := _ITEM.match(line):
            mark = item[1] if item[1][0].isdigit() else "•"
            made.append(
                f'<p style="margin: 1px 0 1px 18px; text-indent: -18px">{mark}&nbsp; {_inline(item[2])}</p>'
            )
        elif _RULE.match(line):
            made.append(_paragraph(f'<span style="color: {LINE}">{"─" * 12}</span>'))
        elif line:
            made.append(_paragraph(_inline(line)))
    return "".join(made)


def plain(text: str) -> str:
    """Any text just as it is, line by line, with its blanks."""
    return f'<p style="margin: 2px 0; white-space: pre-wrap">{html.escape(text)}</p>'


def advice(text: str, setup: str = f'<a href="{SETUP}">「準備と点検」</a>') -> str:
    """A text by JARVIS itself. Where it names a part of the window, a click goes there."""

    def link(found: re.Match[str]) -> str:
        if found[0] in _WINDOWS:
            return f'<a href="{_WINDOWS[found[0]]}">{found[0]}</a>'
        return f'<a href="{SETTINGS}{found[1]}">設定の「{found[1]}」</a>' if found[1] else setup

    return "".join(
        _paragraph(_PLACES.sub(link, _linked(line)) or "&nbsp;") for line in text.strip("\n").split("\n")
    )


def small(text: str) -> str:
    """The same, but less important."""
    return f'<div style="color: {DIM}">{text}</div>'


def link(url: str, text: str) -> str:
    """A link to a web page; only the text if the address is of another kind."""
    if not url.startswith(("https://", "http://")):
        return html.escape(text)
    return f'<a href="{html.escape(url)}" style="color: {CYAN}">{html.escape(text)}</a>'


def _paragraph(text: str) -> str:
    return f'<p style="margin: 2px 0">{text}</p>'


def _inline(text: str) -> str:
    """Code is left alone; everything around it may be bold or a link."""
    made: list[str] = []
    for number, piece in enumerate(_CODE.split(text)):
        if number % 2:
            made.append(f'<code style="{_LOOK_OF_CODE}">&nbsp;{html.escape(piece)}&nbsp;</code>')
        else:
            made.append(_BOLD.sub(lambda found: f"<b>{found[1] or found[2]}</b>", _linked(piece)))
    return "".join(made)


def _linked(text: str) -> str:
    made: list[str] = []
    at = 0
    for found in _LINK.finditer(text):
        made += [html.escape(text[at : found.start()]), link(found[2] or found[3], found[1] or found[3])]
        at = found.end()
    return "".join([*made, html.escape(text[at:])])
