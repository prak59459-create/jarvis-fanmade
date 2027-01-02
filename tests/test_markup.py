import pytest
from PySide6.QtGui import QTextDocument

from jarvis.window import markup


def shown(text: str) -> str:
    """What the user sees of it."""
    document = QTextDocument()
    document.setHtml(text)
    return document.toPlainText().replace("\xa0", " ")


@pytest.mark.parametrize(
    ("written", "seen"),
    [
        ("富士山は **3776 メートル** です。", "富士山は 3776 メートル です。"),
        ("`x * 2 ** 3` を **計算**", " x * 2 ** 3  を 計算"),
        ("2 * 3 * 4 = 24", "2 * 3 * 4 = 24"),
        ("## 手順\n1. 置く\n2) 動かす\n- 見る", "手順\n1.  置く\n2)  動かす\n•  見る"),
        ("| 品 | 値段 |\n|---|---|\n| 茶 | 120 円 |\nです。", "\n品\n値段\n茶\n120 円\n\nです。"),
        ("a < b & c > d", "a < b & c > d"),
    ],
)
def test_what_an_ai_writes(written: str, seen: str) -> None:
    assert shown(markup.rich(written)) == seen


@pytest.mark.parametrize(
    "written",
    [
        '<img src="//evil/share/x.png">',
        "![x](file:///C:/secret.png)",
        "![x](https://example.com/x.png)",
        "[ここ](javascript:alert(1))",
        "[ここ](file:///C:/Windows)",
        '<a href="jarvis:setup">x</a>',
        "[x](jarvis:setup)",
        "`<script>`",
        '[x](https://example.com/"onclick="x)',
    ],
)
def test_nothing_is_loaded_and_nothing_else_is_a_link(written: str) -> None:
    made = markup.rich(written)
    assert "<img" not in made
    assert "<script" not in made
    assert '<a href="jarvis' not in made
    assert '<a href="javascript' not in made
    assert '<a href="file' not in made
    assert ' onclick="' not in made
    for link in made.split('<a href="')[1:]:
        assert link.startswith("https://example.com/")


def test_what_was_typed_keeps_its_blanks() -> None:
    typed = "説明して\n\nfor n in range(3):\n    print(n  < 2)\n**x**"
    assert shown(markup.plain(typed)) == typed


def test_links() -> None:
    made = markup.rich("[天気](https://example.com/a?b=1&c=2)と https://example.org/x。")
    assert 'href="https://example.com/a?b=1&amp;c=2"' in made
    assert 'href="https://example.org/x"' in made
    assert shown(made) == "天気と https://example.org/x。"
    assert markup.link("file:///x", "<b>") == "&lt;b&gt;"


def test_advice_leads_to_the_right_place() -> None:
    made = markup.advice("Groq には、設定の「クラウド」です。Ollama は「準備と点検」（setup.bat）で <入れて>")
    assert '<a href="jarvis:settings/クラウド">設定の「クラウド」</a>' in made
    assert '<a href="jarvis:setup">「準備と点検」</a>で' in made
    assert '<a href="jarvis:plugs">「道具を足す」</a>を開いて' in markup.advice("「道具を足す」を開いて")
    assert "&lt;入れて&gt;" in made
    assert (
        shown(markup.advice("「準備と点検」（setup.bat）で入れる", "「準備を始める」"))
        == "「準備を始める」で入れる"
    )
