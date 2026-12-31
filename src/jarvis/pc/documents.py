"""Gets the text out of documents: plain text, web pages, PDF, and those of Word, Excel and PowerPoint."""

import itertools
import re
import zipfile
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from ..core.hands import CannotDo

# More than this nobody reads, and neither does the expert.
_MOST_BYTES = 8_000_000
# What is packed can be much bigger once it is unpacked.
_MOST_UNPACKED = 80_000_000
_MOST_PAGES = 300

_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_LINK = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
# How Excel shows a number as a day or a time, unless the file says so itself
_DAYS = {*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)}


def text_of(path: Path) -> str:
    """All that is written in it. Raises CannotDo if there is nothing to read."""
    read = _READERS.get(path.suffix.lower(), _plain)
    try:
        text = read(path)
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError) as error:
        raise CannotDo(f"「{path.name}」を読めませんでした（{error}）。") from error
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def is_packed(path: Path) -> bool:
    """Whether it takes more than to write letters to make one."""
    return path.suffix.lower() in _READERS and path.suffix.lower() not in (".html", ".htm")


def code_of(raw: bytes) -> str:
    """In which of the usual ways Windows and its programs have written a text."""
    for mark, code in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(mark):
            return code
    for code in ("utf-8", "cp932"):
        try:
            raw.decode(code)
            return code
        except UnicodeDecodeError:
            continue
    return "utf-8"


def decoded(raw: bytes) -> str:
    return raw.decode(code_of(raw), "replace")


def looks_like_text(raw: bytes) -> bool:
    return raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\0" not in raw


def _plain(path: Path) -> str:
    with path.open("rb") as file:
        raw = file.read(_MOST_BYTES)
    if not looks_like_text(raw[:8192]):
        raise CannotDo(f"「{path.name}」は、文章として読めない種類のファイルです。")
    # The last letter may have been cut in two.
    return decoded(raw if len(raw) < _MOST_BYTES else raw[: raw.rfind(b"\n") + 1] or raw)


# PDF


def _pdf(path: Path) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise CannotDo(f"「{path.name}」には、パスワードがかかっています。")
        text = "\n\n".join(page.extract_text() for page in itertools.islice(reader.pages, _MOST_PAGES))
    except (PyPdfError, ImportError, RecursionError) as error:
        # Without another package it can't read those with the newest kind of lock.
        raise CannotDo(f"「{path.name}」を読めませんでした（{error}）。") from error
    if not text.strip():
        raise CannotDo(f"「{path.name}」には、文字が入っていません。紙を読み取った画像の PDF のようです。")
    return text


# What Office writes: a zip file full of XML


class _Package:
    def __init__(self, path: Path) -> None:
        self._zip = zipfile.ZipFile(path)
        self._room = _MOST_UNPACKED

    def __enter__(self) -> "_Package":
        return self

    def __exit__(self, *_: object) -> None:
        self._zip.close()

    @property
    def names(self) -> list[str]:
        return self._zip.namelist()

    def tree(self, name: str) -> ElementTree.Element:
        self._room -= self._zip.getinfo(name).file_size
        if self._room < 0:
            raise CannotDo("ファイルが大きすぎて読めません。")
        return ElementTree.fromstring(self._zip.read(name))


def _word(path: Path) -> str:
    with _Package(path) as package:
        body = package.tree("word/document.xml").find(f"{_WORD}body")
    return "\n".join(_blocks(body)) if body is not None else ""


def _blocks(within: ElementTree.Element) -> Iterator[str]:
    for block in within:
        if block.tag == f"{_WORD}p":
            yield _paragraph(block)
        elif block.tag == f"{_WORD}tbl":
            for row in block.iter(f"{_WORD}tr"):
                yield "\t".join(" ".join(_blocks(cell)).strip() for cell in row.findall(f"{_WORD}tc"))
        elif block.tag == f"{_WORD}sdt" and (inner := block.find(f"{_WORD}sdtContent")) is not None:
            yield from _blocks(inner)


def _paragraph(paragraph: ElementTree.Element) -> str:
    written = {f"{_WORD}tab": "\t", f"{_WORD}br": "\n", f"{_WORD}cr": "\n"}
    return "".join(
        part.text or "" if part.tag == f"{_WORD}t" else written.get(part.tag, "") for part in paragraph.iter()
    )


def _powerpoint(path: Path) -> str:
    with _Package(path) as package:
        found = (re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name) for name in package.names)
        slides = sorted((int(name[1]), name[0]) for name in found if name)
        told = []
        for number, name in slides:
            paragraphs = package.tree(name).iter(f"{_DRAWING}p")
            lines = ["".join(t.text or "" for t in p.iter(f"{_DRAWING}t")) for p in paragraphs]
            told.append(f"[スライド {number}]\n" + "\n".join(line for line in lines if line.strip()))
    return "\n\n".join(told)


def _excel(path: Path) -> str:
    with _Package(path) as package:
        names = set(package.names)
        shared = []
        if "xl/sharedStrings.xml" in names:
            for item in package.tree("xl/sharedStrings.xml").findall(f"{_SHEET}si"):
                # Not what is written above the letters to say how they are read
                runs = [
                    item.find(f"{_SHEET}t"),
                    *(run.find(f"{_SHEET}t") for run in item.findall(f"{_SHEET}r")),
                ]
                shared.append("".join(run.text or "" for run in runs if run is not None))
        days = _days(package.tree("xl/styles.xml")) if "xl/styles.xml" in names else set()
        links = package.tree("xl/_rels/workbook.xml.rels")
        targets = {link.get("Id"): str(link.get("Target")) for link in links}
        told = []
        for sheet in package.tree("xl/workbook.xml").iter(f"{_SHEET}sheet"):
            target = targets.get(sheet.get(_LINK), "").lstrip("/")
            name = target if target.startswith("xl/") else f"xl/{target}"
            if name in names:
                told.append(f"[シート「{sheet.get('name')}」]\n{_rows(package.tree(name), shared, days)}")
    return "\n\n".join(told)


def _days(styles: ElementTree.Element) -> set[int]:
    """The styles that make a day of a number."""
    own = {
        int(form.get("numFmtId", 0))
        for form in styles.iter(f"{_SHEET}numFmt")
        if re.search(
            r"[ymdhg年月日]", re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", form.get("formatCode", "")), re.I
        )
    }
    cells = styles.find(f"{_SHEET}cellXfs")
    kinds = [int(style.get("numFmtId", 0)) for style in cells] if cells is not None else []
    return {number for number, kind in enumerate(kinds) if kind in _DAYS or kind in own}


def _rows(sheet: ElementTree.Element, shared: list[str], days: set[int]) -> str:
    lines = []
    for row in sheet.iter(f"{_SHEET}row"):
        cells: dict[int, str] = {}
        for cell in row.findall(f"{_SHEET}c"):
            if value := _value(cell, shared, days):
                cells[_column(cell.get("r", ""), len(cells))] = value
        if cells:
            lines.append("\t".join(cells.get(at, "") for at in range(max(cells) + 1)))
    return "\n".join(lines)


def _column(place: str, otherwise: int) -> int:
    """C7 → 2"""
    number = 0
    for letter in re.match(r"[A-Z]*", place)[0]:  # type: ignore[index]
        number = number * 26 + ord(letter) - 64
    # Nobody has so many columns, but somebody could write so into a file.
    return min(number - 1, 500) if number else otherwise


def _value(cell: ElementTree.Element, shared: list[str], days: set[int]) -> str:
    kind, value = cell.get("t", "n"), cell.findtext(f"{_SHEET}v") or ""
    if kind == "s":
        return shared[int(value)] if value.isdigit() and int(value) < len(shared) else ""
    if kind == "inlineStr":
        return "".join(part.text or "" for part in cell.iter(f"{_SHEET}t"))
    if kind == "b":
        return "はい" if value == "1" else "いいえ"
    if kind == "n" and value:
        number = float(value)
        if int(cell.get("s", 0)) in days and 0 < number < 2_958_466:
            return _day(number)
        # 0.1 + 0.2 is written as 0.30000000000000004.
        return f"{number:.12g}"
    return value


def _day(number: float) -> str:
    at = datetime(1899, 12, 30) + timedelta(seconds=round(number * 86400))
    if number < 1:
        return f"{at:%H:%M}"
    return f"{at:%Y-%m-%d}" if at.hour == at.minute == at.second == 0 else f"{at:%Y-%m-%d %H:%M}"


# Web pages


class _Html(HTMLParser):
    _SILENT = ("script", "style", "head", "template", "noscript", "svg")
    _LINES = ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table")

    def __init__(self) -> None:
        super().__init__()
        self.said: list[str] = []
        self._silent = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SILENT:
            self._silent += 1
        elif tag in self._LINES:
            self.said.append("\n")
        elif tag in ("td", "th"):
            self.said.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SILENT:
            self._silent = max(0, self._silent - 1)
        elif tag in self._LINES:
            self.said.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._silent:
            self.said.append(re.sub(r"\s+", " ", data))


def _web(path: Path) -> str:
    page = _Html()
    page.feed(_plain(path))
    lines = (line.strip() for line in "".join(page.said).splitlines())
    return "\n".join(line for line in lines if line)


def _too_old(path: Path) -> str:
    raise CannotDo(
        f"「{path.name}」は古い形式なので読めません。新しい形式（.docx や .xlsx）で保存し直してください。"
    )


_READERS: dict[str, Callable[[Path], str]] = {
    ".pdf": _pdf,
    ".docx": _word,
    ".docm": _word,
    ".xlsx": _excel,
    ".xlsm": _excel,
    ".pptx": _powerpoint,
    ".pptm": _powerpoint,
    ".html": _web,
    ".htm": _web,
    ".doc": _too_old,
    ".xls": _too_old,
    ".ppt": _too_old,
}
