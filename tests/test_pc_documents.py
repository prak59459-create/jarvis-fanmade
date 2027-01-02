"""What is read out of documents. They are made here as Office and the browsers make them, only smaller."""

import zipfile
from pathlib import Path

import pytest

from jarvis.core.hands import CannotDo
from jarvis.pc.documents import decoded, is_packed, looks_like_text, text_of

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def packed(path: Path, **files: str) -> Path:
    with zipfile.ZipFile(path, "w") as package:
        for name, text in files.items():
            package.writestr(name.replace("__", "/") + ".xml", text)
    return path


@pytest.mark.parametrize("code", ["utf-8", "utf-8-sig", "cp932", "utf-16"])
def test_plain_text_however_it_was_written(tmp_path: Path, code: str) -> None:
    file = tmp_path / "メモ.txt"
    file.write_bytes("予定は\r\n\r\n\r\n\r\n三時です。\r\n".encode(code))
    assert text_of(file) == "予定は\n\n三時です。"


def test_what_is_no_text(tmp_path: Path) -> None:
    file = tmp_path / "絵.bin"
    file.write_bytes(b"\x89PNG\0\0\1")
    with pytest.raises(CannotDo, match="文章として読めない"):
        text_of(file)
    assert not looks_like_text(b"MZ\0") and looks_like_text("字".encode("utf-16"))
    assert decoded(b"\x81") == "�"


def test_a_document_of_word(tmp_path: Path) -> None:
    file = packed(
        tmp_path / "案内.docx",
        word__document=f"""<w:document {W}><w:body>
            <w:p><w:r><w:t>お知らせ</w:t></w:r></w:p>
            <w:p><w:r><w:t>集合は</w:t></w:r><w:r><w:tab/><w:t>九時</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:t>品</w:t></w:r></w:p></w:tc>
                <w:tc><w:p><w:r><w:t>数</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
            <w:sdt><w:sdtContent><w:p><w:r><w:t>以上</w:t></w:r></w:p></w:sdtContent></w:sdt>
        </w:body></w:document>""",
    )
    assert text_of(file) == "お知らせ\n集合は\t九時\n品\t数\n以上"
    assert is_packed(file) and not is_packed(Path("a.md")) and not is_packed(Path("a.html"))


def test_a_sheet_of_excel(tmp_path: Path) -> None:
    file = tmp_path / "家計.xlsx"
    packed(
        file,
        xl__workbook=f'<workbook {S} {R}><sheets><sheet name="一月" sheetId="1" r:id="rId1"/></sheets></workbook>',
        xl__sharedStrings=f"""<sst {S}><si><t>日付</t></si><si><r><t>電気</t></r><r><t>代</t></r>
            <rPh sb="0" eb="1"><t>デンキ</t></rPh></si></sst>""",
        xl__styles=f"""<styleSheet {S}><numFmts><numFmt numFmtId="164" formatCode="[$-411]ge.m.d"/>
            <numFmt numFmtId="165" formatCode="0.0&quot;日&quot;"/></numFmts>
            <cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="165"/></cellXfs></styleSheet>""",
        xl__worksheets__sheet1=f"""<worksheet {S}><sheetData>
            <row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>
            <row r="2"><c r="A2" s="1"><v>46387</v></c><c r="C2"><v>0.30000000000000004</v></c></row>
            <row r="3"><c r="A3" s="2"><v>46387.5</v></c><c r="C3" t="b"><v>1</v></c></row>
            <row r="4"><c r="A4" s="3"><v>3</v></c><c r="B4" t="inlineStr"><is><t>メモ</t></is></c></row>
            <row r="5"/>
        </sheetData></worksheet>""",
    )
    with zipfile.ZipFile(file, "a") as package:
        package.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
    assert text_of(file) == (
        "[シート「一月」]\n日付\t\t電気代\n2026-12-31\t\t0.3\n2026-12-31 12:00\t\tはい\n3\tメモ"
    )


def test_slides(tmp_path: Path) -> None:
    def slide(text: str) -> str:
        return f"<p {A}><a:p><a:r><a:t>{text}</a:t></a:r></a:p><a:p/></p>"

    file = packed(
        tmp_path / "発表.pptx",
        ppt__slides__slide10=slide("おわり"),
        ppt__slides__slide2=slide("つぎ"),
        ppt__slides__slide1=slide("はじめ"),
    )
    assert text_of(file) == "[スライド 1]\nはじめ\n\n[スライド 2]\nつぎ\n\n[スライド 10]\nおわり"


def pdf(text: str) -> bytes:
    """One page with one line."""
    line = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(line), line),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    whole, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(whole))
        whole += b"%d 0 obj%s endobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    end = b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(whole)
    return whole + b"xref\n0 6\n0000000000 65535 f \n" + table + end


def test_a_pdf(tmp_path: Path) -> None:
    file = tmp_path / "bill.pdf"
    file.write_bytes(pdf("Total: 4,980 yen"))
    assert text_of(file) == "Total: 4,980 yen"
    file.write_bytes(pdf(""))
    with pytest.raises(CannotDo, match="文字が入っていません"):
        text_of(file)
    file.write_bytes(b"%PDF-1.7 and nothing else")
    with pytest.raises(CannotDo, match="読めませんでした"):
        text_of(file)


def test_a_web_page(tmp_path: Path) -> None:
    file = tmp_path / "page.html"
    file.write_text(
        "<html><head><title>題</title><style>p{}</style></head><body><h1>見出し</h1>\n<p>一つ目の\n段落</p>"
        "<script>alert(1)</script><table><tr><td>A</td><td>B</td></tr></table></body></html>",
        encoding="utf-8",
    )
    assert text_of(file) == "見出し\n一つ目の 段落\nA\tB"


def test_what_does_not_work_is_explained(tmp_path: Path) -> None:
    old = tmp_path / "古い.xls"
    old.write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(CannotDo, match="古い形式"):
        text_of(old)
    broken = tmp_path / "壊れた.docx"
    broken.write_bytes(b"PK")
    with pytest.raises(CannotDo, match="読めませんでした"):
        text_of(broken)
    empty = packed(tmp_path / "空.docx", other="<a/>")
    with pytest.raises(CannotDo, match="読めませんでした"):
        text_of(empty)


def test_a_file_that_is_huge_once_it_is_unpacked(tmp_path: Path) -> None:
    file = tmp_path / "爆弾.docx"
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("word/document.xml", b" " * 80_000_001)
    assert file.stat().st_size < 100_000
    with pytest.raises(CannotDo, match="大きすぎて"):
        text_of(file)


def test_a_file_that_leads_elsewhere(tmp_path: Path) -> None:
    """XML can name other files to be put in. Nobody reads them."""
    (tmp_path / "secret.txt").write_text("secret")
    file = packed(
        tmp_path / "罠.docx",
        word__document=(
            f'<!DOCTYPE d [<!ENTITY x SYSTEM "file://{(tmp_path / "secret.txt").as_posix()}">]>'
            f"<w:document {W}><w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body></w:document>"
        ),
    )
    with pytest.raises(CannotDo):
        text_of(file)
