import SwiftUI

// The same colours as in the window on the PC.
extension ShapeStyle where Self == Color {
    static var ground: Color { Color(rgb: 0x080D18) }
    static var panel: Color { Color(rgb: 0x0D1525) }
    static var raised: Color { Color(rgb: 0x17233B) }
    static var edge: Color { Color(rgb: 0x1C2A45) }
    static var line: Color { Color(rgb: 0x293A59) }
    static var bright: Color { Color(rgb: 0xE8F0FB) }
    static var dim: Color { Color(rgb: 0x9BACC8) }
    static var glow: Color { Color(rgb: 0x5AD1F5) }
    static var rest: Color { Color(rgb: 0x4A7FB5) }
    static var thought: Color { Color(rgb: 0xFFB84D) }
    static var search: Color { Color(rgb: 0x5FE0A0) }
    static var trouble: Color { Color(rgb: 0xFF8080) }
    /// Text on something that glows.
    static var ink: Color { Color(rgb: 0x04121C) }
    static var ownWords: Color { Color(rgb: 0x1D3F63) }
}

extension Color {
    init(rgb: UInt32) {
        func part(_ shift: UInt32) -> Double { Double(rgb >> shift & 0xFF) / 255 }
        self.init(red: part(16), green: part(8), blue: part(0))
    }
}

/// A part of the display, with its name on top.
struct Panel: GroupBoxStyle {
    func makeBody(configuration: Configuration) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            configuration.label
                .font(.caption.weight(.semibold))
                .foregroundStyle(.glow)
                .accessibilityAddTraits(.isHeader)
            configuration.content
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(14)
        .background(.panel, in: .rect(cornerRadius: 14))
        .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(.edge) }
        .accessibilityElement(children: .contain)
    }
}

extension GroupBoxStyle where Self == Panel {
    static var panel: Panel { Panel() }
}

/// What JARVIS is doing just now: in words, in a colour, and as a movement.
struct Mood: Equatable {
    var words: String
    var hint = ""
    var color: Color
    /// How fast the light turns. At 1 it takes about four seconds.
    var pace: Double
    var lively = true
}

extension Mood {
    init(_ jarvis: Jarvis) {
        let state = jarvis.board.state
        switch (jarvis.contact, jarvis.speech) {
        case (.searching, _):
            self.init(words: "パソコンを探しています", color: .rest, pace: 1.6)
        case (.lost, _):
            self.init(words: "つながっていません", color: .trouble, pace: 0.1, lively: false)
        case (.there, .starting):
            self.init(words: "マイクを準備しています", color: .glow, pace: 0.7)
        case (.there, .going):
            self.init(words: "聞いています", hint: "iPad に話してください。", color: .glow, pace: 0.35)
        case (.there, .none) where state.talking:
            self.init(words: "話しています", color: .glow, pace: 0.7)
        case (.there, .none):
            self = Mood(state.doing) ?? Mood(state.microphone)
        }
    }

    init?(_ work: Doing.Work) {
        switch work {
        case .idle, .listening: return nil
        case .thinking: self.init(words: "考えています", color: .thought, pace: 1.6)
        case .searching: self.init(words: "調べています", color: .search, pace: 1.6)
        case .executing: self.init(words: "操作しています", color: .rest, pace: 1.2)
        case .generating: self.init(words: "答えています", color: .glow, pace: 1.2)
        }
    }

    private init(_ microphone: Doing.Microphone?) {
        switch microphone {
        case .open:
            self.init(words: "聞いています", hint: "そのまま話しかけてください。", color: .glow, pace: 0.35)
        case .standby:
            self.init(words: "待機中", hint: "「ジャービス」と呼んでください。", color: .rest, pace: 0.15, lively: false)
        case .off:
            self.init(words: "パソコンのマイクはオフ", color: .rest, pace: 0.05, lively: false)
        case nil:
            self.init(words: "待機中", color: .rest, pace: 0.15, lively: false)
        }
    }
}
