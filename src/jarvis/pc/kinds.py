"""What kinds of files there are, and how one is told about."""

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from .folders import Item

KINDS = {
    "画像": "jpg jpeg png gif webp bmp tif tiff heic heif avif svg ico raw cr2 cr3 nef arw dng psd",
    "動画": "mp4 mov avi mkv wmv webm m4v mpg mpeg flv",
    "音楽": "mp3 wav m4a flac aac ogg opus wma aif aiff mid midi",
    "PDF": "pdf",
    "文書": "doc docx odt rtf txt md pages epub",
    "表": "xls xlsx xlsm ods csv tsv",
    "スライド": "ppt pptx odp key",
    "圧縮ファイル": "zip 7z rar tar gz tgz bz2 xz lzh cab",
    "プログラム": "exe msi msix msixbundle appx appxbundle iso",
}
FOLDER, OTHER = "フォルダ", "その他"
_OF = {f".{suffix}": kind for kind, suffixes in KINDS.items() for suffix in suffixes.split()}
# These are only shown when somebody opens them, like all the kinds above but the last.
_ONLY_SHOWN = {
    ".json", ".xml", ".yaml", ".yml", ".toml", ".ini", ".log", ".srt", ".vtt", ".css", ".c", ".h", ".cpp",
    ".hpp", ".cs", ".go", ".rs", ".java", ".kt", ".swift", ".ts", ".tsx", ".jsx", ".sql", ".ipynb",
}  # fmt: skip
# Windows runs these when somebody opens them.
_RUNS = {
    ".exe", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
    ".wsh", ".hta", ".msi", ".reg", ".lnk", ".url", ".inf", ".cpl", ".jar", ".py", ".pyw",
}  # fmt: skip
# Links on the desktop, and what a browser has not finished yet
_STAYS = {".lnk", ".url", ".crdownload", ".part", ".partial", ".tmp", ".download"}


def kind_of(path: Path) -> str:
    return _OF.get(path.suffix.lower(), OTHER)


def is_a(item: Item, kind: str) -> bool:
    return item.is_folder if kind == FOLDER else not item.is_folder and kind_of(item.path) == kind


def is_only_shown(path: Path) -> bool:
    """Whether nothing but a look at it comes of opening it. Whatever is not known might be a program."""
    return path.is_dir() or path.suffix.lower() in _ONLY_SHOWN or kind_of(path) not in ("プログラム", OTHER)


def runs(path: Path) -> bool:
    return path.suffix.lower() in _RUNS


def can_be_tidied(item: Item) -> bool:
    return not item.is_folder and item.path.suffix.lower() not in _STAYS


def how_big(size: float) -> str:
    """1536 → 1.5 KB"""
    units = ["B", "KB", "MB", "GB", "TB"]
    while size >= 1000 and len(units) > 1:
        size /= 1024
        units.pop(0)
    return f"{size:.0f} {units[0]}" if size >= 10 or units[0] == "B" else f"{size:.1f} {units[0]}"


def when(at: float) -> str:
    day = datetime.fromtimestamp(at)
    return f"{day:%m/%d %H:%M}" if day.year == datetime.now().year else f"{day:%Y/%m/%d}"


def all_of(items: Iterable[Item]) -> int:
    return sum(item.size for item in items)
