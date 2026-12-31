import Foundation

/// A piece of what an AI has written. They like to use **bold**, `code`, links, headings, lists and tables.
nonisolated enum Block: Equatable {
    case words(AttributedString)
    case heading(AttributedString)
    case item(mark: String, AttributedString)
    case table([[AttributedString]])
    case rule

    static func blocks(in text: String) -> [Block] {
        var blocks: [Block] = []
        var rows: [[AttributedString]] = []
        func endTable() {
            if !rows.isEmpty { blocks.append(.table(rows)) }
            rows = []
        }
        for line in text.split(separator: "\n") {
            let line = line.trimmingCharacters(in: .whitespaces)
            if let cells = line.wholeMatch(of: #/\|(.+)\|/#)?.1 {
                if cells.wholeMatch(of: #/[\s|:\-]+/#) == nil {
                    rows.append(cells.split(separator: "|", omittingEmptySubsequences: false).map(inline))
                }
                continue
            }
            endTable()
            if let heading = line.wholeMatch(of: #/#{1,6}\s+(.*)/#) {
                blocks.append(.heading(inline(heading.1)))
            } else if let item = line.wholeMatch(of: #/([-*+•・]|\d{1,3}[.)])\s+(.*)/#) {
                let mark = item.1.first?.isNumber == true ? String(item.1) : "•"
                blocks.append(.item(mark: mark, inline(item.2)))
            } else if line.wholeMatch(of: #/[-*_]{3,}/#) != nil {
                blocks.append(.rule)
            } else if !line.isEmpty {
                blocks.append(.words(inline(line)))
            }
        }
        endTable()
        return blocks
    }

    /// One line. Code is left alone; everything around it may be bold or a link.
    static func inline(_ text: some StringProtocol) -> AttributedString {
        var made = AttributedString()
        var rest = Substring(text)
        while let found = rest.firstMatch(of: #/`([^`]+)`/#) {
            made += bold(rest[..<found.range.lowerBound])
            var code = AttributedString(found.1)
            code.inlinePresentationIntent = .code
            made += code
            rest = rest[found.range.upperBound...]
        }
        return made + bold(rest)
    }

    private static func bold(_ text: Substring) -> AttributedString {
        var made = AttributedString()
        var rest = text
        while let found = rest.firstMatch(of: #/\*\*(\S|\S.*?\S)\*\*|__(\S|\S.*?\S)__/#) {
            made += linked(rest[..<found.range.lowerBound])
            var strong = linked(found.1 ?? found.2 ?? "")
            strong.inlinePresentationIntent = .stronglyEmphasized
            made += strong
            rest = rest[found.range.upperBound...]
        }
        return made + linked(rest)
    }

    private static func linked(_ text: Substring) -> AttributedString {
        var made = AttributedString()
        var rest = text
        let link = #/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>「」『』、。）]+)/#
        while let found = rest.firstMatch(of: link) {
            made += AttributedString(rest[..<found.range.lowerBound])
            var piece = AttributedString(found.1 ?? found.3 ?? "")
            piece.link = (found.2 ?? found.3).flatMap { URL(string: String($0)) }
            made += piece
            rest = rest[found.range.upperBound...]
        }
        return made + AttributedString(rest)
    }
}
