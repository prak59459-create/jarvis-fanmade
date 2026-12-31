import Foundation
import Testing

@testable import JARVIS

struct BlockTests {
    private func plain(_ text: String) -> [String] {
        Block.blocks(in: text).map { block in
            switch block {
            case .words(let words): String(words.characters)
            case .heading(let words): "# " + String(words.characters)
            case .item(let mark, let words): mark + " " + String(words.characters)
            case .table(let rows):
                rows.map { $0.map { String($0.characters) }.joined(separator: "|") }.joined(separator: "/")
            case .rule: "---"
            }
        }
    }

    @Test func whatTheAIsLikeToUse() {
        let text = """
            ## 結果
            次のとおりです。

            - 一つ目
            2. 二つ目
            ---
            | 名前 | 値 |
            |---|:-:|
            | a | **1** |
            以上です。
            """
        #expect(plain(text) == ["# 結果", "次のとおりです。", "• 一つ目", "2. 二つ目", "---", " 名前 | 値 / a | 1 ", "以上です。"])
    }

    @Test func boldAndCode() {
        let line = Block.inline("これは **大事** で、`a**b**` は __そのまま__ です。")
        #expect(String(line.characters) == "これは 大事 で、a**b** は そのまま です。")
        let strong = line.runs.filter { $0.inlinePresentationIntent == .stronglyEmphasized }
        #expect(strong.map { String(line[$0.range].characters) } == ["大事", "そのまま"])
        let code = line.runs.filter { $0.inlinePresentationIntent == .code }
        #expect(code.map { String(line[$0.range].characters) } == ["a**b**"])
    }

    @Test func links() {
        let line = Block.inline("[天気](https://example.com/a) と https://example.com/b。")
        #expect(String(line.characters) == "天気 と https://example.com/b。")
        #expect(
            line.runs.compactMap(\.link).map(\.absoluteString) == ["https://example.com/a", "https://example.com/b"])
        // Nothing else becomes a link.
        #expect(Block.inline("[x](jarvis-fanmade://pair?host=1) tel:1").runs.compactMap(\.link).isEmpty)
    }

    @Test func marksThatMeanNothing() {
        #expect(plain("3 * 4 * 5 は 60、2 ** 3 は 8") == ["3 * 4 * 5 は 60、2 ** 3 は 8"])
        #expect(plain("a `b") == ["a `b"])
    }
}
